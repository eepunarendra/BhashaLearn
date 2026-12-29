"""Flask REST API and web server for BhashaLearn – Your Personal Multilingual AI Tutor.

Production features:
- Multi-user authentication (hashed passwords, HttpOnly session cookie, strict per-user isolation)
- Persistent daily per-user API quotas stored in SQLite (survives restarts & multiple workers)
- Same-origin CSRF guard, security headers, 10 MB upload cap, and sliding-window burst limiter
- Hybrid EN/TE/HI/Tenglish/Hinglish detection, adaptive SSE streaming, Voice STT/TTS, PDF/Image OCR
- Auto-generated weak-topic flashcards, shareable read-only links, Privacy Policy & Terms pages
"""

from __future__ import annotations

from collections import defaultdict, deque
from functools import wraps
import json
import logging
import re
import threading
import time
from typing import Any, Callable, Iterator
from urllib.parse import urlparse

from flask import (
    Flask,
    Response,
    abort,
    g,
    jsonify,
    render_template,
    request,
    session as flask_session,
    stream_with_context,
)

from backend.config import Config, load_config
from backend.database import Database
from backend.document_service import DocumentError, process_uploaded_file
from backend.language_detector import LANGUAGE_NAMES, detect_language
from backend.tutor_engine import (
    QUESTION_TYPE_LABELS,
    SarvamTutorClient,
    TutorAPIError,
    TutorConfigError,
    TutorError,
    classify_question,
    infer_topic_and_subject,
)
from backend.validators import (
    clean_text,
    normalize_difficulty,
    normalize_language,
    normalize_quiz_type,
)

logger = logging.getLogger(__name__)
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class _SimpleRateLimiter:
    """Lightweight thread-safe sliding-window burst rate limiter per client IP."""

    def __init__(self, max_requests: int = 40, window_seconds: int = 60) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._hits[key]
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                return False
            bucket.append(now)
            return True


def create_app(config: Config | None = None, tutor_client: SarvamTutorClient | None = None) -> Flask:
    """Application factory so both production runs and tests work cleanly."""
    cfg = config or load_config()
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.config["SECRET_KEY"] = cfg.secret_key
    app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024  # 10 MB upload cap
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["SESSION_COOKIE_SECURE"] = not cfg.debug
    app.json.ensure_ascii = False  # Preserve Telugu/Hindi Unicode cleanly in JSON

    if not cfg.debug and cfg.secret_key == "bhashalearn-dev-secret-change-in-prod":
        logger.warning(
            "Using default SECRET_KEY in production mode! Set a strong SECRET_KEY environment variable."
        )

    db = Database(cfg.database_path)
    db.sync_admin_emails(cfg.admin_emails)
    tutor = tutor_client or SarvamTutorClient(cfg)
    rate_limiter = _SimpleRateLimiter(max_requests=40, window_seconds=60)

    app.extensions["bhashalearn_config"] = cfg
    app.extensions["bhashalearn_db"] = db
    app.extensions["bhashalearn_tutor"] = tutor

    # ------------------------------------------------------------------
    # Request Hooks: Auth loading, CSRF Origin check, Rate Limit & Headers
    # ------------------------------------------------------------------
    @app.before_request
    def before_request_guards() -> Any:
        g.current_user = None
        if not cfg.auth_required:
            g.current_user = db.get_or_create_local_user()
        else:
            uid = flask_session.get("user_id")
            if uid:
                g.current_user = db.get_user(uid)
                if not g.current_user or g.current_user.get("is_blocked"):
                    flask_session.pop("user_id", None)
                    g.current_user = None

        # Lightweight same-origin CSRF check on state-changing API requests
        if request.path.startswith("/api/") and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("Origin")
            if origin:
                origin_host = urlparse(origin).netloc.lower()
                expected_host = request.host.lower()
                if origin_host and origin_host != expected_host:
                    return jsonify({"error": "Cross-origin request blocked."}), 403

        if request.method == "POST" and request.path in {
            "/api/auth/login",
            "/api/auth/register",
            "/api/chat",
            "/api/chat/stream",
            "/api/voice/stt",
            "/api/voice/tts",
            "/api/quizzes/generate",
            "/api/attachments/upload",
        }:
            client_ip = (
                request.headers.get("X-Forwarded-For", request.remote_addr or "local")
            ).split(",")[0].strip()
            if not rate_limiter.allow(client_ip):
                return (
                    jsonify(
                        {
                            "error": "Too many requests in a short time. Please wait a few seconds and try again.",
                            "error_type": "rate_limit",
                        }
                    ),
                    429,
                )
        return None

    @app.after_request
    def add_security_headers(response: Response) -> Response:
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response

    def require_auth(fn: Callable[..., Any]) -> Callable[..., Any]:
        @wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            if not g.current_user:
                return jsonify({"error": "Please sign in to continue.", "error_type": "auth_required"}), 401
            return fn(*args, **kwargs)

        return wrapper

    def check_quota(user_id: str, category: str) -> tuple[bool, int, int]:
        limits = {
            "chat": cfg.daily_chat_limit,
            "ocr": cfg.daily_ocr_limit,
            "tts": cfg.daily_tts_limit,
        }
        limit = limits.get(category, cfg.daily_chat_limit)
        allowed, current = db.check_and_increment_quota(user_id, category, limit)
        return allowed, current, limit

    def user_profile_dict(user: dict[str, Any] | None) -> dict[str, Any] | None:
        if not user:
            return None
        return {
            "student_class": user.get("student_class", ""),
            "exam_board": user.get("exam_board", ""),
        }

    # ------------------------------------------------------------------
    # Public Pages (App, Privacy Policy, Terms, Shared Links)
    # ------------------------------------------------------------------
    @app.get("/")
    def index() -> str:
        return render_template("index.html")

    @app.get("/privacy")
    def privacy_page() -> str:
        return render_template("privacy.html")

    @app.get("/terms")
    def terms_page() -> str:
        return render_template("terms.html")

    @app.get("/shared/<token>")
    def shared_page(token: str) -> Any:
        item = db.get_shared_item(token)
        if not item:
            abort(404)
        return render_template("shared.html", item=item)

    # ------------------------------------------------------------------
    # Health / Status
    # ------------------------------------------------------------------
    @app.get("/api/health")
    def health() -> Any:
        return jsonify(
            {
                "status": "ok",
                "app": "BhashaLearn",
                "ai_configured": cfg.is_ai_configured,
                "model": cfg.sarvam_model,
                "fast_model": cfg.sarvam_fast_model,
                "supported_languages": [
                    {"code": "en", "name": "English", "native": "English"},
                    {"code": "te", "name": "Telugu", "native": "తెలుగు"},
                    {"code": "hi", "name": "Hindi", "native": "हिन्दी"},
                    {"code": "ta", "name": "Tamil", "native": "தமிழ்"},
                    {"code": "kn", "name": "Kannada", "native": "ಕನ್ನಡ"},
                    {"code": "ml", "name": "Malayalam", "native": "മലയാളം"},
                    {"code": "bn", "name": "Bengali", "native": "বাংলা"},
                    {"code": "mr", "name": "Marathi", "native": "मराठी"},
                ],
            }
        )

    # ------------------------------------------------------------------
    # Authentication & Profile Endpoints
    # ------------------------------------------------------------------
    @app.get("/api/auth/me")
    def auth_me() -> Any:
        if not g.current_user:
            return jsonify({"authenticated": False, "auth_required": cfg.auth_required, "user": None})
        return jsonify(
            {
                "authenticated": True,
                "auth_required": cfg.auth_required,
                "user": g.current_user,
                "usage_today": db.get_today_usage(g.current_user["id"]),
                "limits": {
                    "chat": cfg.daily_chat_limit,
                    "ocr": cfg.daily_ocr_limit,
                    "tts": cfg.daily_tts_limit,
                },
            }
        )

    @app.post("/api/auth/register")
    def auth_register() -> Any:
        if not cfg.auth_required:
            return jsonify({"error": "Sign up is currently disabled."}), 403
        payload = request.get_json(silent=True) or {}
        name = clean_text(payload.get("name"), max_length=80)
        email = clean_text(payload.get("email"), max_length=160).lower()
        password = payload.get("password") if isinstance(payload.get("password"), str) else ""

        if not name:
            return jsonify({"error": "Please enter your name."}), 400
        if not _EMAIL_RE.match(email):
            return jsonify({"error": "Please enter a valid email address."}), 400
        if len(password) < 6:
            return jsonify({"error": "Password must be at least 6 characters long."}), 400
        if db.get_user_by_email(email):
            return jsonify({"error": "An account with this email already exists. Please sign in."}), 409

        is_admin = email in cfg.admin_emails
        user = db.create_user(name=name, email=email, password=password, is_admin=is_admin)
        flask_session["user_id"] = user["id"]
        flask_session.permanent = True
        return jsonify({"user": user}), 201

    @app.post("/api/auth/login")
    def auth_login() -> Any:
        payload = request.get_json(silent=True) or {}
        email = clean_text(payload.get("email"), max_length=160).lower()
        password = payload.get("password") if isinstance(payload.get("password"), str) else ""
        if not email or not password:
            return jsonify({"error": "Please enter both email and password."}), 400

        user = db.authenticate_user(email=email, password=password)
        if not user:
            return jsonify({"error": "Invalid email or password."}), 401
        if user.get("is_blocked"):
            return jsonify({"error": "This account has been suspended by an administrator."}), 403
        if email in cfg.admin_emails and not user.get("is_admin"):
            user = db.set_user_admin_flags(user["id"], is_admin=True) or user

        flask_session["user_id"] = user["id"]
        flask_session.permanent = True
        return jsonify({"user": user})

    @app.post("/api/auth/logout")
    def auth_logout() -> Any:
        flask_session.pop("user_id", None)
        return jsonify({"logged_out": True})

    @app.patch("/api/auth/profile")
    @require_auth
    def auth_update_profile() -> Any:
        payload = request.get_json(silent=True) or {}
        name = clean_text(payload.get("name"), max_length=80) if "name" in payload else None
        student_class = (
            clean_text(payload.get("student_class"), max_length=60)
            if "student_class" in payload
            else None
        )
        exam_board = (
            clean_text(payload.get("exam_board"), max_length=60)
            if "exam_board" in payload
            else None
        )
        onboarding_done = bool(payload["onboarding_done"]) if "onboarding_done" in payload else None

        user = db.update_user_profile(
            g.current_user["id"],
            name=name,
            student_class=student_class,
            exam_board=exam_board,
            onboarding_done=onboarding_done,
        )
        return jsonify({"user": user})

    @app.delete("/api/auth/account")
    @require_auth
    def auth_delete_account() -> Any:
        uid = g.current_user["id"]
        db.delete_user(uid)
        flask_session.pop("user_id", None)
        return jsonify({"deleted": True})

    # ------------------------------------------------------------------
    # Language Detection Preview (independent of UI language)
    # ------------------------------------------------------------------
    @app.post("/api/detect-language")
    def detect_language_endpoint() -> Any:
        payload = request.get_json(silent=True) or {}
        text = clean_text(payload.get("text"), max_length=cfg.max_message_length)
        preferred = normalize_language(payload.get("response_language"), allow_auto=True)
        result = detect_language(text, preferred_response_language=preferred)
        return jsonify(result.to_dict())

    # ------------------------------------------------------------------
    # Sessions CRUD (strictly isolated per user)
    # ------------------------------------------------------------------
    @app.get("/api/sessions")
    @require_auth
    def list_sessions() -> Any:
        query = clean_text(request.args.get("q"), max_length=120)
        sessions = db.list_sessions(limit=100, query=query, user_id=g.current_user["id"])
        return jsonify({"sessions": sessions})

    @app.post("/api/sessions")
    @require_auth
    def create_session() -> Any:
        payload = request.get_json(silent=True) or {}
        title = clean_text(payload.get("title"), max_length=120) or "New Study Session"
        topic = clean_text(payload.get("topic"), max_length=120)
        subject = clean_text(payload.get("subject"), max_length=60) or "General"
        response_language = normalize_language(payload.get("response_language"), allow_auto=True)

        session = db.create_session(
            title=title,
            topic=topic,
            subject=subject,
            response_language=response_language,
            user_id=g.current_user["id"],
        )
        return jsonify({"session": session}), 201

    @app.get("/api/sessions/<session_id>")
    @require_auth
    def get_session(session_id: str) -> Any:
        uid = g.current_user["id"]
        session = db.get_session(session_id, user_id=uid)
        if not session:
            return jsonify({"error": "Study session not found."}), 404
        messages = db.get_messages(session_id)
        attachments = db.get_session_attachments(session_id, include_text=False, user_id=uid)
        return jsonify({"session": session, "messages": messages, "attachments": attachments})

    @app.patch("/api/sessions/<session_id>")
    @require_auth
    def update_session(session_id: str) -> Any:
        payload = request.get_json(silent=True) or {}
        updates: dict[str, Any] = {}
        if "title" in payload:
            title = clean_text(payload.get("title"), max_length=120)
            if title:
                updates["title"] = title
        if "topic" in payload:
            updates["topic"] = clean_text(payload.get("topic"), max_length=120)
        if "subject" in payload:
            updates["subject"] = clean_text(payload.get("subject"), max_length=60) or "General"
        if "response_language" in payload:
            updates["response_language"] = normalize_language(
                payload.get("response_language"), allow_auto=True
            )
        if "is_completed" in payload:
            updates["is_completed"] = bool(payload.get("is_completed"))

        session = db.update_session(session_id, user_id=g.current_user["id"], **updates)
        if not session:
            return jsonify({"error": "Study session not found."}), 404
        return jsonify({"session": session})

    @app.delete("/api/sessions/<session_id>")
    @require_auth
    def delete_session(session_id: str) -> Any:
        if not db.delete_session(session_id, user_id=g.current_user["id"]):
            return jsonify({"error": "Study session not found."}), 404
        return jsonify({"deleted": True, "session_id": session_id})

    @app.post("/api/sessions/<session_id>/pop-last")
    @require_auth
    def pop_last_turn(session_id: str) -> Any:
        uid = g.current_user["id"]
        if not db.get_session(session_id, user_id=uid):
            return jsonify({"error": "Study session not found."}), 404
        removed = db.pop_last_turn(session_id, user_id=uid)
        if not removed:
            return jsonify({"error": "No previous question found to regenerate."}), 400
        return jsonify({"removed_user_message": removed})

    @app.post("/api/sessions/<session_id>/truncate-from")
    @require_auth
    def truncate_from(session_id: str) -> Any:
        uid = g.current_user["id"]
        payload = request.get_json(silent=True) or {}
        message_id = clean_text(payload.get("message_id"), max_length=80)
        if not message_id:
            return jsonify({"error": "Message ID is required."}), 400
        if not db.truncate_from_message(session_id, message_id, user_id=uid):
            return jsonify({"error": "Message not found."}), 404
        return jsonify(
            {
                "truncated": True,
                "messages": db.get_messages(session_id),
            }
        )

    @app.post("/api/sessions/<session_id>/study-guide")
    @require_auth
    def session_study_guide(session_id: str) -> Any:
        uid = g.current_user["id"]
        session = db.get_session(session_id, user_id=uid)
        if not session:
            return jsonify({"error": "Study session not found."}), 404
        allowed, _, limit = check_quota(uid, "chat")
        if not allowed:
            return jsonify({"error": f"Daily limit ({limit}) reached. Try again tomorrow."}), 429

        messages = db.get_messages(session_id, limit=12)
        attachments = db.get_session_attachments(session_id, include_text=True, user_id=uid)
        lang = (
            session["response_language"]
            if session["response_language"] in LANGUAGE_NAMES
            else session["detected_language"]
        )
        try:
            markdown = tutor.generate_study_guide(
                topic=session["title"] or session["topic"] or "Study Notes",
                history=messages,
                language=lang,
                attachments=attachments,
            )
            return jsonify(
                {
                    "title": session["title"] or "Study Guide",
                    "subject": session["subject"] or "General",
                    "language": lang,
                    "markdown": markdown,
                }
            )
        except TutorConfigError as exc:
            return jsonify({"error": str(exc), "error_type": "config_error"}), 503
        except TutorAPIError as exc:
            return jsonify({"error": str(exc), "error_type": "api_error"}), 502

    # ------------------------------------------------------------------
    # PDF & Image Upload (pypdf + Sarvam Vision OCR)
    # ------------------------------------------------------------------
    @app.post("/api/attachments/upload")
    @require_auth
    def upload_attachment() -> Any:
        uid = g.current_user["id"]
        allowed, _, limit = check_quota(uid, "ocr")
        if not allowed:
            return jsonify({"error": f"Daily file upload limit ({limit}) reached. Try again tomorrow."}), 429

        upload = request.files.get("file")
        if not upload or not upload.filename:
            return jsonify({"error": "Please choose a PDF or image file to upload."}), 400

        file_bytes = upload.read()
        if len(file_bytes) > 10 * 1024 * 1024:
            return jsonify({"error": "File is too large (max 10 MB)."}), 400

        session_id = clean_text(request.form.get("session_id"), max_length=80) or None
        if session_id and not db.get_session(session_id, user_id=uid):
            return jsonify({"error": "Study session not found."}), 404
        lang_hint = normalize_language(request.form.get("language"), allow_auto=False)

        raw_client = None
        if cfg.is_ai_configured and hasattr(tutor, "get_raw_client"):
            try:
                raw_client = tutor.get_raw_client()
            except Exception:
                raw_client = None

        try:
            extracted = process_uploaded_file(
                file_bytes=file_bytes,
                filename=upload.filename,
                mime_type=upload.mimetype,
                language_hint=lang_hint,
                sarvam_client=raw_client,
            )
        except DocumentError as exc:
            return jsonify({"error": str(exc)}), 400

        att = db.create_attachment(
            filename=extracted.filename,
            file_type=extracted.file_type,
            page_count=extracted.page_count,
            extraction_method=extracted.extraction_method,
            extracted_text=extracted.text,
            session_id=session_id,
            user_id=uid,
        )
        preview = extracted.text[:220].replace("\n", " ").strip()
        if len(extracted.text) > 220:
            preview += "…"
        return jsonify({"attachment": att, "preview": preview, "truncated": extracted.truncated}), 201

    @app.delete("/api/attachments/<attachment_id>")
    @require_auth
    def remove_attachment(attachment_id: str) -> Any:
        if not db.delete_attachment(attachment_id, user_id=g.current_user["id"]):
            return jsonify({"error": "Attachment not found."}), 404
        return jsonify({"deleted": True, "attachment_id": attachment_id})

    # ------------------------------------------------------------------
    # Chat / AI Personal Tutor (non-streaming + SSE streaming)
    # ------------------------------------------------------------------
    def _gather_attachments(uid: str, existing_session: dict[str, Any] | None, pending_ids: list[str]) -> list[dict[str, Any]]:
        session_atts = (
            db.get_session_attachments(existing_session["id"], include_text=True, user_id=uid)
            if existing_session
            else []
        )
        seen_ids = {a["id"] for a in session_atts}
        extra_ids = [aid for aid in pending_ids if aid not in seen_ids]
        return session_atts + db.get_attachments_by_ids(extra_ids, include_text=True, user_id=uid)

    @app.post("/api/chat")
    @require_auth
    def chat() -> Any:
        uid = g.current_user["id"]
        payload = request.get_json(silent=True) or {}
        message = clean_text(payload.get("message"), max_length=cfg.max_message_length)
        if not message:
            return jsonify({"error": "Please enter a question before sending."}), 400

        allowed, _, limit = check_quota(uid, "chat")
        if not allowed:
            return jsonify({"error": f"Daily question limit ({limit}) reached. Try again tomorrow."}), 429

        session_id = clean_text(payload.get("session_id"), max_length=80) or None
        preferred_lang = normalize_language(payload.get("response_language"), allow_auto=True)
        raw_att_ids = payload.get("attachment_ids")
        pending_att_ids = (
            [clean_text(aid, 80) for aid in raw_att_ids if clean_text(aid, 80)]
            if isinstance(raw_att_ids, list)
            else []
        )

        existing_session = db.get_session(session_id, user_id=uid) if session_id else None
        if session_id and not existing_session:
            return jsonify({"error": "That study session could not be found."}), 404

        history = (
            db.get_messages(existing_session["id"], limit=cfg.max_history_messages)
            if existing_session
            else []
        )
        all_attachments = _gather_attachments(uid, existing_session, pending_att_ids)
        lang_result = detect_language(message, preferred_response_language=preferred_lang)
        question_type = classify_question(message, has_history=len(history) > 0)

        try:
            reply_text = tutor.generate_tutor_reply(
                user_message=message,
                history=history,
                lang_result=lang_result,
                question_type=question_type,
                attachments=all_attachments or None,
                student_profile=user_profile_dict(g.current_user),
            )
        except TutorConfigError as exc:
            return jsonify({"error": str(exc), "error_type": "config_error"}), 503
        except TutorAPIError as exc:
            return jsonify({"error": str(exc), "error_type": "api_error"}), 502

        if existing_session is None:
            topic, subject = infer_topic_and_subject(message)
            session = db.create_session(
                title=topic,
                topic=topic,
                subject=subject,
                response_language=preferred_lang,
                detected_language=lang_result.detected_language,
                user_id=uid,
            )
            session_id = session["id"]
        else:
            session_id = existing_session["id"]
            updates: dict[str, Any] = {
                "response_language": preferred_lang,
                "detected_language": lang_result.detected_language,
            }
            if not existing_session["topic"] or existing_session["title"] == "New Study Session":
                topic, subject = infer_topic_and_subject(message)
                updates["title"] = topic
                updates["topic"] = topic
                if existing_session["subject"] == "General":
                    updates["subject"] = subject
            db.update_session(session_id, user_id=uid, **updates)

        user_msg = db.add_message(
            session_id=session_id,
            role="user",
            content=message,
            question_type=question_type,
            detected_language=lang_result.detected_language,
            response_language=lang_result.response_language,
        )
        assistant_msg = db.add_message(
            session_id=session_id,
            role="assistant",
            content=reply_text,
            question_type=question_type,
            detected_language=lang_result.detected_language,
            response_language=lang_result.response_language,
        )
        if pending_att_ids:
            db.link_attachments_to_session(pending_att_ids, session_id, user_id=uid)
        updated_session = db.get_session(session_id, user_id=uid)

        return jsonify(
            {
                "session": updated_session,
                "user_message": user_msg,
                "assistant_message": assistant_msg,
                "language_detection": lang_result.to_dict(),
                "question_type": question_type,
                "question_type_label": QUESTION_TYPE_LABELS.get(question_type, "General"),
            }
        )

    @app.post("/api/chat/stream")
    @require_auth
    def chat_stream() -> Any:
        uid = g.current_user["id"]
        profile = user_profile_dict(g.current_user)
        payload = request.get_json(silent=True) or {}
        message = clean_text(payload.get("message"), max_length=cfg.max_message_length)
        if not message:
            return jsonify({"error": "Please enter a question before sending."}), 400

        allowed, _, limit = check_quota(uid, "chat")
        if not allowed:
            return jsonify({"error": f"Daily question limit ({limit}) reached. Try again tomorrow."}), 429

        session_id = clean_text(payload.get("session_id"), max_length=80) or None
        preferred_lang = normalize_language(payload.get("response_language"), allow_auto=True)
        raw_att_ids = payload.get("attachment_ids")
        pending_att_ids = (
            [clean_text(aid, 80) for aid in raw_att_ids if clean_text(aid, 80)]
            if isinstance(raw_att_ids, list)
            else []
        )

        existing_session = db.get_session(session_id, user_id=uid) if session_id else None
        if session_id and not existing_session:
            return jsonify({"error": "That study session could not be found."}), 404

        history = (
            db.get_messages(existing_session["id"], limit=cfg.max_history_messages)
            if existing_session
            else []
        )
        all_attachments = _gather_attachments(uid, existing_session, pending_att_ids)
        lang_result = detect_language(message, preferred_response_language=preferred_lang)
        question_type = classify_question(message, has_history=len(history) > 0)

        def sse(event_name: str, data: dict[str, Any]) -> str:
            return f"event: {event_name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

        def event_generator() -> Iterator[str]:
            yield sse(
                "meta",
                {
                    "language_detection": lang_result.to_dict(),
                    "question_type": question_type,
                    "question_type_label": QUESTION_TYPE_LABELS.get(question_type, "General"),
                },
            )

            parts: list[str] = []
            try:
                for chunk in tutor.stream_tutor_reply(
                    user_message=message,
                    history=history,
                    lang_result=lang_result,
                    question_type=question_type,
                    attachments=all_attachments or None,
                    student_profile=profile,
                ):
                    parts.append(chunk)
                    yield sse("delta", {"content": chunk})
            except TutorConfigError as exc:
                yield sse("error", {"error": str(exc), "error_type": "config_error"})
                return
            except TutorAPIError as exc:
                yield sse("error", {"error": str(exc), "error_type": "api_error"})
                return

            full_reply = "".join(parts).strip()
            if not full_reply:
                yield sse(
                    "error",
                    {"error": "Sarvam AI returned an empty response. Please try again.", "error_type": "api_error"},
                )
                return

            if existing_session is None:
                topic, subject = infer_topic_and_subject(message)
                session = db.create_session(
                    title=topic,
                    topic=topic,
                    subject=subject,
                    response_language=preferred_lang,
                    detected_language=lang_result.detected_language,
                    user_id=uid,
                )
                saved_session_id = session["id"]
            else:
                saved_session_id = existing_session["id"]
                updates: dict[str, Any] = {
                    "response_language": preferred_lang,
                    "detected_language": lang_result.detected_language,
                }
                if not existing_session["topic"] or existing_session["title"] == "New Study Session":
                    topic, subject = infer_topic_and_subject(message)
                    updates["title"] = topic
                    updates["topic"] = topic
                    if existing_session["subject"] == "General":
                        updates["subject"] = subject
                db.update_session(saved_session_id, user_id=uid, **updates)

            user_msg = db.add_message(
                session_id=saved_session_id,
                role="user",
                content=message,
                question_type=question_type,
                detected_language=lang_result.detected_language,
                response_language=lang_result.response_language,
            )
            assistant_msg = db.add_message(
                session_id=saved_session_id,
                role="assistant",
                content=full_reply,
                question_type=question_type,
                detected_language=lang_result.detected_language,
                response_language=lang_result.response_language,
            )
            if pending_att_ids:
                db.link_attachments_to_session(pending_att_ids, saved_session_id, user_id=uid)
            updated_session = db.get_session(saved_session_id, user_id=uid)
            saved_attachments = db.get_session_attachments(saved_session_id, include_text=False, user_id=uid)

            yield sse(
                "done",
                {
                    "session": updated_session,
                    "user_message": user_msg,
                    "assistant_message": assistant_msg,
                    "attachments": saved_attachments,
                    "language_detection": lang_result.to_dict(),
                    "question_type": question_type,
                    "question_type_label": QUESTION_TYPE_LABELS.get(question_type, "General"),
                },
            )

        return Response(
            stream_with_context(event_generator()),
            mimetype="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
                "Connection": "keep-alive",
            },
        )

    # ------------------------------------------------------------------
    # Voice Tutor: STT & TTS
    # ------------------------------------------------------------------
    @app.post("/api/voice/stt")
    @require_auth
    def voice_stt() -> Any:
        uid = g.current_user["id"]
        allowed, _, limit = check_quota(uid, "tts")
        if not allowed:
            return jsonify({"error": f"Daily voice limit ({limit}) reached. Try again tomorrow."}), 429

        audio_file = request.files.get("audio")
        if not audio_file:
            return jsonify({"error": "No audio file provided."}), 400
        audio_bytes = audio_file.read()
        if len(audio_bytes) > 10 * 1024 * 1024:
            return jsonify({"error": "Recording is too large (max 10 MB)."}), 400

        language_hint = normalize_language(request.form.get("language"), allow_auto=True)
        filename = clean_text(audio_file.filename, max_length=80) or "recording.webm"
        mime_type = audio_file.mimetype or "audio/webm"

        try:
            return jsonify(
                tutor.transcribe_audio(
                    audio_bytes=audio_bytes,
                    filename=filename,
                    content_type=mime_type,
                    language_hint=language_hint,
                )
            )
        except TutorConfigError as exc:
            return jsonify({"error": str(exc), "error_type": "config_error"}), 503
        except TutorAPIError as exc:
            return jsonify({"error": str(exc), "error_type": "api_error"}), 502

    @app.post("/api/voice/tts")
    @require_auth
    def voice_tts() -> Any:
        uid = g.current_user["id"]
        allowed, _, limit = check_quota(uid, "tts")
        if not allowed:
            return jsonify({"error": f"Daily voice limit ({limit}) reached. Try again tomorrow."}), 429

        payload = request.get_json(silent=True) or {}
        text = clean_text(payload.get("text"), max_length=cfg.max_message_length * 2)
        if not text:
            return jsonify({"error": "No text provided for speech."}), 400
        language = normalize_language(payload.get("language"), allow_auto=False)
        try:
            pace = float(payload.get("pace", 1.0))
        except (TypeError, ValueError):
            pace = 1.0

        try:
            return jsonify(tutor.synthesize_speech(text=text, language=language, pace=pace))
        except TutorConfigError as exc:
            return jsonify({"error": str(exc), "error_type": "config_error"}), 503
        except TutorAPIError as exc:
            return jsonify({"error": str(exc), "error_type": "api_error"}), 502

    # ------------------------------------------------------------------
    # Progress Analytics & Flashcards (strictly real per-user data)
    # ------------------------------------------------------------------
    @app.get("/api/progress")
    @require_auth
    def progress() -> Any:
        return jsonify(db.get_progress_summary(user_id=g.current_user["id"]))

    @app.get("/api/flashcards")
    @require_auth
    def list_flashcards() -> Any:
        return jsonify({"flashcards": db.list_flashcards(user_id=g.current_user["id"])})

    @app.patch("/api/flashcards/<flashcard_id>")
    @require_auth
    def update_flashcard(flashcard_id: str) -> Any:
        payload = request.get_json(silent=True) or {}
        card = db.update_flashcard(
            flashcard_id, user_id=g.current_user["id"], mastered=bool(payload.get("mastered"))
        )
        if not card:
            return jsonify({"error": "Flashcard not found."}), 404
        return jsonify({"flashcard": card})

    @app.delete("/api/flashcards/<flashcard_id>")
    @require_auth
    def delete_flashcard(flashcard_id: str) -> Any:
        if not db.delete_flashcard(flashcard_id, user_id=g.current_user["id"]):
            return jsonify({"error": "Flashcard not found."}), 404
        return jsonify({"deleted": True})

    # ------------------------------------------------------------------
    # Shareable Read-Only Links
    # ------------------------------------------------------------------
    @app.post("/api/share")
    @require_auth
    def create_share() -> Any:
        uid = g.current_user["id"]
        payload = request.get_json(silent=True) or {}
        item_type = clean_text(payload.get("item_type"), 30)
        if item_type == "quiz":
            quiz_id = clean_text(payload.get("quiz_id"), 80)
            quiz = db.get_quiz(quiz_id, user_id=uid)
            if not quiz:
                return jsonify({"error": "Quiz not found."}), 404
            shared = db.create_shared_item(
                item_type="quiz",
                title=quiz["topic"],
                language=quiz["language"],
                content={"questions": quiz["questions"], "difficulty": quiz["difficulty"]},
                user_id=uid,
            )
        elif item_type == "study_guide":
            title = clean_text(payload.get("title"), 140) or "Study Guide"
            language = normalize_language(payload.get("language"), allow_auto=False)
            markdown = clean_text(payload.get("markdown"), 40000)
            if not markdown:
                return jsonify({"error": "No content to share."}), 400
            shared = db.create_shared_item(
                item_type="study_guide",
                title=title,
                language=language,
                content={"markdown": markdown},
                user_id=uid,
            )
        else:
            return jsonify({"error": "Invalid share type."}), 400

        share_url = f"{request.host_url.rstrip('/')}/shared/{shared['token']}"
        return jsonify({"token": shared["token"], "url": share_url}), 201

    # ------------------------------------------------------------------
    # Quiz & Practice Mode (auto-creates flashcards for wrong answers!)
    # ------------------------------------------------------------------
    @app.get("/api/quizzes")
    @require_auth
    def list_quizzes() -> Any:
        return jsonify({"quizzes": db.list_quizzes(user_id=g.current_user["id"])})

    @app.get("/api/quizzes/<quiz_id>")
    @require_auth
    def get_quiz(quiz_id: str) -> Any:
        quiz = db.get_quiz(quiz_id, user_id=g.current_user["id"])
        if not quiz:
            return jsonify({"error": "Quiz not found."}), 404
        return jsonify({"quiz": quiz})

    @app.post("/api/quizzes/generate")
    @require_auth
    def generate_quiz() -> Any:
        uid = g.current_user["id"]
        allowed, _, limit = check_quota(uid, "chat")
        if not allowed:
            return jsonify({"error": f"Daily generation limit ({limit}) reached. Try again tomorrow."}), 429

        payload = request.get_json(silent=True) or {}
        topic = clean_text(payload.get("topic"), max_length=160)
        session_id = clean_text(payload.get("session_id"), max_length=80) or None
        raw_lang = normalize_language(payload.get("language"), allow_auto=True)
        difficulty = normalize_difficulty(payload.get("difficulty"))
        quiz_type = normalize_quiz_type(payload.get("quiz_type"))

        try:
            num_questions = max(2, min(10, int(payload.get("num_questions", 5))))
        except (TypeError, ValueError):
            num_questions = 5

        session_context: list[dict[str, Any]] | None = None
        session_attachments: list[dict[str, Any]] | None = None
        if session_id:
            session = db.get_session(session_id, user_id=uid)
            if not session:
                return jsonify({"error": "Selected session not found."}), 404
            session_context = db.get_messages(session_id, limit=10)
            session_attachments = db.get_session_attachments(session_id, include_text=True, user_id=uid)
            if not topic:
                topic = session["topic"] or session["title"]
            if raw_lang == "auto":
                raw_lang = (
                    session["response_language"]
                    if session["response_language"] in LANGUAGE_NAMES
                    else session["detected_language"]
                )

        if not topic:
            return jsonify({"error": "Please enter a topic for the quiz."}), 400
        if raw_lang == "auto":
            raw_lang = detect_language(topic).detected_language

        try:
            questions = tutor.generate_quiz(
                topic=topic,
                language=raw_lang,
                difficulty=difficulty,
                quiz_type=quiz_type,
                num_questions=num_questions,
                session_context=session_context,
                attachments=session_attachments or None,
            )
        except TutorConfigError as exc:
            return jsonify({"error": str(exc), "error_type": "config_error"}), 503
        except TutorAPIError as exc:
            return jsonify({"error": str(exc), "error_type": "api_error"}), 502

        quiz = db.create_quiz(
            topic=topic,
            language=raw_lang,
            difficulty=difficulty,
            quiz_type=quiz_type,
            questions=questions,
            session_id=session_id,
            user_id=uid,
        )
        return jsonify({"quiz": quiz, "language_name": LANGUAGE_NAMES.get(raw_lang, "English")}), 201

    @app.post("/api/quizzes/<quiz_id>/submit")
    @require_auth
    def submit_quiz(quiz_id: str) -> Any:
        uid = g.current_user["id"]
        quiz = db.get_quiz(quiz_id, user_id=uid)
        if not quiz:
            return jsonify({"error": "Quiz not found."}), 404

        payload = request.get_json(silent=True) or {}
        answers = payload.get("answers")
        if not isinstance(answers, dict):
            return jsonify({"error": "Invalid answers payload."}), 400

        use_ai_grading = bool(payload.get("use_ai_grading", True)) and cfg.is_ai_configured
        questions = quiz["questions"]
        results: list[dict[str, Any]] = []
        total_score = 0.0
        flashcards_created = 0

        for q in questions:
            qid = str(q["id"])
            user_ans = answers.get(qid)

            if q["type"] == "mcq":
                selected_idx: int | None = None
                if user_ans is not None and str(user_ans) != "":
                    try:
                        selected_idx = int(user_ans)
                    except (TypeError, ValueError):
                        selected_idx = None
                is_correct = selected_idx == q["correct_index"]
                score = 1.0 if is_correct else 0.0
                total_score += score
                if not is_correct:
                    correct_opt = q["options"][q["correct_index"]]
                    back = f"{correct_opt}" + (f"\n\n{q['explanation']}" if q.get("explanation") else "")
                    db.add_flashcard(
                        user_id=uid,
                        topic=quiz["topic"],
                        front=q["question"],
                        back=back,
                        language=quiz["language"],
                        quiz_id=quiz_id,
                    )
                    flashcards_created += 1
                results.append(
                    {
                        "id": q["id"],
                        "type": "mcq",
                        "selected_index": selected_idx,
                        "correct_index": q["correct_index"],
                        "is_correct": is_correct,
                        "score": score,
                        "explanation": q.get("explanation", ""),
                    }
                )
            else:
                text_ans = clean_text(user_ans, max_length=1500)
                score = 0.0
                feedback = ""
                if text_ans and use_ai_grading:
                    try:
                        graded = tutor.evaluate_short_answer(
                            question=q["question"],
                            sample_answer=q.get("sample_answer", ""),
                            student_answer=text_ans,
                            language=quiz["language"],
                        )
                        score = graded["score"]
                        feedback = graded["feedback"]
                    except TutorError:
                        feedback = "Compare your response with the model answer below."
                elif text_ans:
                    feedback = "Compare your response with the model answer below."
                else:
                    feedback = "No answer entered."

                total_score += score
                if score < 0.7:
                    back = q.get("sample_answer", "") + (f"\n\n{q['explanation']}" if q.get("explanation") else "")
                    if back.strip():
                        db.add_flashcard(
                            user_id=uid,
                            topic=quiz["topic"],
                            front=q["question"],
                            back=back,
                            language=quiz["language"],
                            quiz_id=quiz_id,
                        )
                        flashcards_created += 1
                results.append(
                    {
                        "id": q["id"],
                        "type": "short",
                        "user_answer": text_ans,
                        "sample_answer": q.get("sample_answer", ""),
                        "score": score,
                        "is_correct": score >= 0.7,
                        "feedback": feedback,
                        "explanation": q.get("explanation", ""),
                    }
                )

        attempt = db.record_quiz_attempt(
            quiz_id=quiz_id,
            answers=answers,
            score=round(total_score, 2),
            total=len(questions),
        )
        return jsonify(
            {
                "attempt": attempt,
                "results": results,
                "flashcards_created": flashcards_created,
            }
        )

    # ------------------------------------------------------------------
    # JSON Error Handlers
    # ------------------------------------------------------------------
    @app.errorhandler(413)
    def handle_413(err: Any) -> Any:
        return jsonify({"error": "Uploaded file is too large (max 10 MB)."}), 413

    @app.errorhandler(404)
    def handle_404(err: Any) -> Any:
        if request.path.startswith("/api/"):
            return jsonify({"error": "API endpoint not found."}), 404
        return render_template("index.html"), 404

    @app.errorhandler(500)
    def handle_500(err: Any) -> Any:
        if request.path.startswith("/api/"):
            return jsonify({"error": "An unexpected server error occurred."}), 500
        return "Internal Server Error", 500

    return app


app = create_app()


if __name__ == "__main__":
    cfg = app.extensions["bhashalearn_config"]
    app.run(host="127.0.0.1", port=cfg.port, debug=cfg.debug)
