"""Automated tests for BhashaLearn core modules, multi-user auth, and REST API."""

from __future__ import annotations

import io
import sys
from pathlib import Path
from typing import Any

# Ensure project root is importable even when running bare `pytest` on Linux CI
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import create_app
from backend.config import Config
from backend.database import Database
from backend.document_service import ExtractedDocument
from backend.language_detector import detect_language
from backend.tutor_engine import (
    TutorConfigError,
    build_context_messages,
    build_system_prompt,
    classify_question,
    clean_model_output,
    infer_topic_and_subject,
)


class FakeTutorClient:
    """Deterministic fake tutor so API tests run without spending API credits."""

    def __init__(self, fail_config: bool = False) -> None:
        self.fail_config = fail_config
        self.last_call: dict[str, Any] = {}

    def generate_tutor_reply(
        self,
        user_message: str,
        history: list[dict[str, Any]],
        lang_result: Any,
        question_type: str,
        attachments: list[dict[str, Any]] | None = None,
        student_profile: dict[str, Any] | None = None,
    ) -> str:
        if self.fail_config:
            raise TutorConfigError("Sarvam AI API key is missing.")
        self.last_call = {
            "user_message": user_message,
            "history": history,
            "lang_result": lang_result,
            "question_type": question_type,
            "attachments": attachments,
            "student_profile": student_profile,
        }
        return f"### Mock Tutor ({lang_result.response_language} / {question_type})\n\nAnswer to: **{user_message}**"

    def stream_tutor_reply(
        self,
        user_message: str,
        history: list[dict[str, Any]],
        lang_result: Any,
        question_type: str,
        attachments: list[dict[str, Any]] | None = None,
        student_profile: dict[str, Any] | None = None,
    ):
        if self.fail_config:
            raise TutorConfigError("Sarvam AI API key is missing.")
        self.last_call = {
            "user_message": user_message,
            "history": history,
            "lang_result": lang_result,
            "question_type": question_type,
            "attachments": attachments,
            "student_profile": student_profile,
        }
        yield f"### Mock ({lang_result.response_language}) "
        yield f"answer to **{user_message}**"

    def generate_study_guide(
        self,
        topic: str,
        history: list[dict[str, Any]],
        language: str = "en",
        attachments: list[dict[str, Any]] | None = None,
    ) -> str:
        return f"# Study Guide: {topic}\n\nClear overview and summary."

    def generate_quiz(
        self,
        topic: str,
        language: str = "en",
        difficulty: str = "medium",
        quiz_type: str = "mcq",
        num_questions: int = 5,
        session_context: list[dict[str, Any]] | None = None,
        attachments: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        return [
            {
                "id": 1,
                "type": "mcq",
                "question": f"What is a key fact about {topic}?",
                "options": ["Option A", "Option B", "Option C", "Option D"],
                "correct_index": 1,
                "explanation": "Option B is correct.",
            },
            {
                "id": 2,
                "type": "short",
                "question": f"Briefly explain {topic}.",
                "sample_answer": f"{topic} is an important concept.",
                "explanation": "Mention its core purpose.",
            },
        ]

    def evaluate_short_answer(
        self,
        question: str,
        sample_answer: str,
        student_answer: str,
        language: str = "en",
    ) -> dict[str, Any]:
        return {"score": 1.0, "feedback": "Well explained!"}

    def transcribe_audio(
        self,
        audio_bytes: bytes,
        filename: str = "recording.webm",
        content_type: str = "audio/webm",
        language_hint: str = "auto",
    ) -> dict[str, Any]:
        return {
            "transcript": "Python lo loops ante enti?",
            "language_code": "te-IN",
            "detected_language": "te",
        }

    def synthesize_speech(
        self,
        text: str,
        language: str = "en",
        speaker: str | None = None,
        pace: float = 1.0,
    ) -> dict[str, Any]:
        return {
            "audio_base64": "SUQzBAAAAAA=",
            "mime_type": "audio/mpeg",
            "language_code": f"{language}-IN" if language != "en" else "en-IN",
            "speaker": speaker or "priya",
            "pace": pace,
            "cached": False,
        }


def _make_test_app(
    tmp_path: Path,
    fake_tutor: FakeTutorClient | None = None,
    daily_chat_limit: int = 80,
    admin_emails: tuple[str, ...] = (),
    auth_required: bool = True,
):
    cfg = Config(
        base_dir=tmp_path,
        secret_key="test-secret-strong",
        debug=True,
        port=5000,
        database_path=tmp_path / "test_bhashalearn.db",
        sarvam_api_key="sk-test-key",
        sarvam_model="sarvam-105b",
        sarvam_fast_model="sarvam-105b-conversations",
        max_history_messages=10,
        max_history_chars=5000,
        daily_chat_limit=daily_chat_limit,
        daily_ocr_limit=20,
        daily_tts_limit=50,
        admin_emails=admin_emails,
        auth_required=auth_required,
    )
    return create_app(config=cfg, tutor_client=fake_tutor or FakeTutorClient())


def _register_and_login(client, name: str = "Test Student", email: str = "student@example.com"):
    res = client.post(
        "/api/auth/register",
        json={"name": name, "email": email, "password": "password123"},
    )
    assert res.status_code == 201
    return res.get_json()["user"]


class TestLanguageDetector:
    def test_pure_english(self):
        res = detect_language("What is Machine Learning and how does it work?")
        assert res.detected_language == "en"
        assert res.response_language == "en"
        assert res.is_romanized is False

    def test_telugu_unicode_and_mixed(self):
        res = detect_language("Python లో for loop అంటే ఏంటి?")
        assert res.detected_language == "te"
        assert res.response_language == "te"
        assert res.is_mixed is True

    def test_hindi_unicode_and_mixed(self):
        res = detect_language("Machine Learning क्या होता है?")
        assert res.detected_language == "hi"
        assert res.response_language == "hi"
        assert res.is_mixed is True

    def test_romanized_telugu_tenglish(self):
        res = detect_language("RAM and ROM madhya difference enti? Simple ga cheppu.")
        assert res.detected_language == "te"
        assert res.response_language == "te"
        assert res.is_romanized is True

    def test_romanized_hindi_hinglish(self):
        res = detect_language("Photosynthesis kya hota hai? Mujhe simple bhasha mein samjhao.")
        assert res.detected_language == "hi"
        assert res.response_language == "hi"
        assert res.is_romanized is True

    def test_explicit_override_beats_question_and_manual(self):
        res = detect_language("Explain recursion in Telugu", preferred_response_language="en")
        assert res.detected_language == "en"
        assert res.explicit_override == "te"
        assert res.response_language == "te"

    def test_telugu_question_ignores_english_manual_only_on_auto(self):
        res_auto = detect_language("విద్యుత్ అంటే ఏమిటి?", preferred_response_language="auto")
        assert res_auto.response_language == "te"
        res_manual = detect_language("విద్యుత్ అంటే ఏమిటి?", preferred_response_language="hi")
        assert res_manual.detected_language == "te"
        assert res_manual.response_language == "hi"

    def test_english_with_common_short_words_not_misclassified(self):
        res = detect_language("Explain the main parameter of a Python function to me.")
        assert res.detected_language == "en"
        assert res.is_romanized is False

    def test_extended_indian_languages(self):
        assert detect_language("பைதான் லூப் என்றால் என்ன?").detected_language == "ta"
        assert detect_language("ಪೈಥಾನ್ ಲೂಪ್ ಎಂದರೇನು?").detected_language == "kn"
        assert detect_language("പൈത്തൺ ലൂപ്പ് എന്താണ്?").detected_language == "ml"
        assert detect_language("পাইথন লুপ কী?").detected_language == "bn"
        assert detect_language("पायथन लूप म्हणजे काय आहे?").detected_language == "mr"
        assert detect_language("Explain recursion in Tamil").response_language == "ta"


class TestAdaptiveEngine:
    def test_question_classification(self):
        assert classify_question("What is Machine Learning?") == "conceptual"
        assert classify_question("i want to learn video editing from basics") == "roadmap"
        assert classify_question("Write a Python program for binary search") == "programming"
        assert classify_question("Solve 2x^2 - 5x + 3 = 0") == "mathematical"
        assert classify_question("Compare TCP vs UDP with examples") == "comparison"
        assert classify_question("Give 10 marks exam notes on Operating Systems") == "exam_prep"
        assert classify_question("How to install and setup Flask step by step") == "practical"
        assert classify_question("What are its types?", has_history=True) == "followup"

    def test_topic_and_subject_inference(self):
        topic, subject = infer_topic_and_subject("What is Machine Learning? Explain it simply.")
        assert topic == "Machine Learning"
        assert subject == "Computer Science"

    def test_system_prompt_is_adaptive_and_profile_aware(self):
        lang_te = detect_language("Python లో loops అంటే ఏంటి?")
        prompt_prog = build_system_prompt(
            lang_te, "programming", student_profile={"student_class": "B.Tech", "exam_board": "CSE"}
        )
        assert "Telugu" in prompt_prog
        assert "NATURAL DEPTH PROGRESSION" in prompt_prog
        assert "B.Tech · CSE" in prompt_prog

        lang_en = detect_language("What are its types?")
        prompt_fu = build_system_prompt(lang_en, "followup")
        assert "never restart the whole lesson" in prompt_fu
        assert "NATURAL DEPTH PROGRESSION" not in prompt_fu

    def test_context_truncation(self):
        history = [{"role": "user", "content": f"msg {i} " + ("x" * 100)} for i in range(10)]
        trimmed = build_context_messages(history, max_messages=4, max_chars=260)
        assert len(trimmed) <= 4
        assert sum(len(m["content"]) for m in trimmed) <= 260

    def test_clean_model_output_strips_think_tags(self):
        assert clean_model_output("<think>secret</think>\n\nHello **student**!") == "Hello **student**!"


class TestDatabaseAndProgress:
    def test_empty_progress_has_no_fabricated_numbers(self, tmp_path: Path):
        db = Database(tmp_path / "empty.db")
        progress = db.get_progress_summary()
        assert progress["total_sessions"] == 0
        assert progress["total_questions"] == 0
        assert progress["streak_days"] == 0
        assert progress["quiz_stats"]["average_percentage"] is None


class TestMultiUserRestAPI:
    def test_public_pages_and_auth_required(self, tmp_path: Path):
        app = _make_test_app(tmp_path)
        client = app.test_client()

        assert client.get("/").status_code == 200
        assert client.get("/privacy").status_code == 200
        assert client.get("/terms").status_code == 200
        assert client.get("/static/manifest.json").status_code == 200
        assert client.get("/api/health").get_json()["fast_model"] == "sarvam-105b-conversations"

        # Private endpoints reject unauthenticated access
        assert client.get("/api/sessions").status_code == 401
        assert client.post("/api/chat", json={"message": "Hi"}).status_code == 401

        # Cross-origin CSRF guard blocks mismatched Origin
        csrf = client.post(
            "/api/auth/login",
            json={"email": "a@b.com", "password": "secret"},
            headers={"Origin": "https://evil.example.com"},
        )
        assert csrf.status_code == 403

    def test_user_isolation_profile_and_account_deletion(self, tmp_path: Path):
        fake = FakeTutorClient()
        app = _make_test_app(tmp_path, fake)
        client_a = app.test_client()
        client_b = app.test_client()

        _register_and_login(client_a, "Alice", "alice@example.com")
        _register_and_login(client_b, "Bob", "bob@example.com")

        # Alice sets profile and starts a session
        client_a.patch("/api/auth/profile", json={"student_class": "10th", "exam_board": "SSC"})
        r1 = client_a.post("/api/chat", json={"message": "What is Machine Learning?"})
        assert r1.status_code == 200
        sid_a = r1.get_json()["session"]["id"]
        assert fake.last_call["student_profile"]["exam_board"] == "SSC"

        # Bob CANNOT view or delete Alice's session
        assert client_b.get(f"/api/sessions/{sid_a}").status_code == 404
        assert client_b.delete(f"/api/sessions/{sid_a}").status_code == 404
        assert client_b.get("/api/progress").get_json()["total_sessions"] == 0

        # Alice deletes her own account cleanly
        assert client_a.delete("/api/auth/account").status_code == 200
        assert client_a.get("/api/auth/me").get_json()["authenticated"] is False

    def test_daily_quota_enforced(self, tmp_path: Path):
        app = _make_test_app(tmp_path, daily_chat_limit=2)
        client = app.test_client()
        _register_and_login(client, "Quota User", "quota@example.com")

        assert client.post("/api/chat", json={"message": "Question 1"}).status_code == 200
        assert client.post("/api/chat", json={"message": "Question 2"}).status_code == 200
        blocked = client.post("/api/chat", json={"message": "Question 3"})
        assert blocked.status_code == 429

    def test_quiz_auto_flashcards_and_share_link(self, tmp_path: Path):
        app = _make_test_app(tmp_path)
        client = app.test_client()
        _register_and_login(client, "Quiz Student", "quiz@example.com")

        quiz = client.post(
            "/api/quizzes/generate",
            json={"topic": "Python Loops", "language": "en", "quiz_type": "mixed", "num_questions": 2},
        ).get_json()["quiz"]

        # Intentionally miss MCQ #1 (correct_index is 1, answer 0)
        submitted = client.post(
            f"/api/quizzes/{quiz['id']}/submit",
            json={"answers": {"1": "0", "2": "Repeats code"}},
        ).get_json()
        assert submitted["flashcards_created"] == 1

        cards = client.get("/api/flashcards").get_json()["flashcards"]
        assert len(cards) == 1
        assert client.patch(f"/api/flashcards/{cards[0]['id']}", json={"mastered": True}).get_json()["flashcard"]["mastered"] is True

        # Shareable read-only quiz link works publicly without auth
        shared = client.post("/api/share", json={"item_type": "quiz", "quiz_id": quiz["id"]})
        assert shared.status_code == 201
        token = shared.get_json()["token"]
        anon = app.test_client()
        assert anon.get(f"/shared/{token}").status_code == 200

    def test_streaming_voice_search_and_attachments(self, tmp_path: Path, monkeypatch):
        fake = FakeTutorClient()
        app = _make_test_app(tmp_path, fake)
        client = app.test_client()
        _register_and_login(client, "Feature Tester", "feat@example.com")

        # Streaming SSE
        sres = client.post("/api/chat/stream", json={"message": "Explain photosynthesis"})
        assert sres.status_code == 200
        assert "event: done" in sres.get_data(as_text=True)

        # Full-text search inside messages
        found = client.get("/api/sessions?q=photosynthesis").get_json()["sessions"]
        assert len(found) == 1
        sid = found[0]["id"]

        # Pop last turn for Regenerate
        assert client.post(f"/api/sessions/{sid}/pop-last").status_code == 200

        # Voice STT & TTS (with custom playback pace)
        stt = client.post(
            "/api/voice/stt",
            data={"audio": (io.BytesIO(b"fake"), "q.webm"), "language": "auto"},
            content_type="multipart/form-data",
        )
        assert stt.status_code == 200
        tts = client.post("/api/voice/tts", json={"text": "Hello!", "language": "ta", "pace": 0.85})
        assert tts.status_code == 200
        assert tts.get_json()["pace"] == 0.85

        # Edit & Resend truncates cleanly from target message
        c1 = client.post("/api/chat", json={"message": "First turn question"}).get_json()
        esid = c1["session"]["id"]
        c2 = client.post("/api/chat", json={"session_id": esid, "message": "Second turn question"}).get_json()
        trunc = client.post(
            f"/api/sessions/{esid}/truncate-from",
            json={"message_id": c2["user_message"]["id"]},
        )
        assert trunc.status_code == 200
        assert len(trunc.get_json()["messages"]) == 2

        # PDF attachment + grounding + study guide
        monkeypatch.setattr(
            "app.process_uploaded_file",
            lambda **kwargs: ExtractedDocument(
                filename="notes.pdf",
                file_type="pdf",
                page_count=3,
                extraction_method="pypdf",
                text="Neural networks have input, hidden, and output layers.",
            ),
        )
        up = client.post(
            "/api/attachments/upload",
            data={"file": (io.BytesIO(b"%PDF-1.4"), "notes.pdf"), "language": "en"},
            content_type="multipart/form-data",
        )
        assert up.status_code == 201
        att_id = up.get_json()["attachment"]["id"]
        chat = client.post("/api/chat", json={"message": "Summarize notes", "attachment_ids": [att_id]})
        assert chat.status_code == 200
        assert fake.last_call["attachments"][0]["filename"] == "notes.pdf"

        sg = client.post(f"/api/sessions/{chat.get_json()['session']['id']}/study-guide")
        assert sg.status_code == 200
        assert client.delete(f"/api/attachments/{att_id}").status_code == 200

    def test_no_signup_local_workspace_mode(self, tmp_path: Path):
        app = _make_test_app(tmp_path, auth_required=False)
        client = app.test_client()

        me = client.get("/api/auth/me").get_json()
        assert me["authenticated"] is True
        assert me["auth_required"] is False

        # Sign up endpoint is cleanly disabled while AUTH_REQUIRED=false
        reg = client.post(
            "/api/auth/register",
            json={"name": "Anyone", "email": "x@example.com", "password": "password123"},
        )
        assert reg.status_code == 403

        # Direct chat works with zero sign-in friction and admin routes are removed
        assert client.post("/api/chat", json={"message": "Hello!"}).status_code == 200
        assert client.get("/api/admin/overview").status_code == 404
