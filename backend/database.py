"""SQLite database layer for BhashaLearn (multi-user production-ready schema).

Stores:
- users (with salted password hashes & optional class/board/exam profile)
- sessions, messages, attachments (strictly isolated per user_id)
- quizzes, quiz_attempts, flashcards (weak-topic spaced revision)
- shared_items (read-only shareable study guides & quizzes)
- daily_usage (persistent per-user API quota tracking across restarts/workers)

Includes automatic non-destructive schema migration for older single-user DBs.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from werkzeug.security import check_password_hash, generate_password_hash


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _today_iso() -> str:
    return datetime.now(timezone.utc).date().isoformat()


class Database:
    """Thread-safe SQLite wrapper using short-lived connections per operation."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 15000;")
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def _ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
        cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    student_class TEXT NOT NULL DEFAULT '',
                    exam_board TEXT NOT NULL DEFAULT '',
                    onboarding_done INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    user_id TEXT,
                    title TEXT NOT NULL,
                    topic TEXT NOT NULL DEFAULT '',
                    subject TEXT NOT NULL DEFAULT 'General',
                    response_language TEXT NOT NULL DEFAULT 'auto',
                    detected_language TEXT NOT NULL DEFAULT 'en',
                    level TEXT NOT NULL DEFAULT 'beginner',
                    is_completed INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                    content TEXT NOT NULL,
                    question_type TEXT NOT NULL DEFAULT 'general',
                    detected_language TEXT NOT NULL DEFAULT 'en',
                    response_language TEXT NOT NULL DEFAULT 'en',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_messages_session_time
                    ON messages (session_id, created_at);

                CREATE TABLE IF NOT EXISTS quizzes (
                    id TEXT PRIMARY KEY,
                    user_id TEXT,
                    session_id TEXT,
                    topic TEXT NOT NULL,
                    language TEXT NOT NULL DEFAULT 'en',
                    difficulty TEXT NOT NULL DEFAULT 'medium',
                    quiz_type TEXT NOT NULL DEFAULT 'mcq',
                    questions_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE SET NULL
                );

                CREATE TABLE IF NOT EXISTS quiz_attempts (
                    id TEXT PRIMARY KEY,
                    quiz_id TEXT NOT NULL,
                    answers_json TEXT NOT NULL,
                    score REAL NOT NULL,
                    total INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (quiz_id) REFERENCES quizzes(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS attachments (
                    id TEXT PRIMARY KEY,
                    user_id TEXT,
                    session_id TEXT,
                    filename TEXT NOT NULL,
                    file_type TEXT NOT NULL CHECK(file_type IN ('pdf', 'image')),
                    page_count INTEGER NOT NULL DEFAULT 1,
                    extraction_method TEXT NOT NULL DEFAULT 'pypdf',
                    extracted_text TEXT NOT NULL,
                    char_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_attachments_session
                    ON attachments (session_id, created_at);

                CREATE TABLE IF NOT EXISTS flashcards (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    quiz_id TEXT,
                    topic TEXT NOT NULL,
                    language TEXT NOT NULL DEFAULT 'en',
                    front TEXT NOT NULL,
                    back TEXT NOT NULL,
                    mastered INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                    FOREIGN KEY (quiz_id) REFERENCES quizzes(id) ON DELETE SET NULL
                );

                CREATE TABLE IF NOT EXISTS shared_items (
                    token TEXT PRIMARY KEY,
                    user_id TEXT,
                    item_type TEXT NOT NULL CHECK(item_type IN ('quiz', 'study_guide')),
                    title TEXT NOT NULL,
                    language TEXT NOT NULL DEFAULT 'en',
                    content_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
                );

                CREATE TABLE IF NOT EXISTS daily_usage (
                    user_id TEXT NOT NULL,
                    usage_date TEXT NOT NULL,
                    category TEXT NOT NULL,
                    count INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (user_id, usage_date, category),
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                );
                """
            )
            # Non-destructive migration for existing single-user SQLite DBs
            self._ensure_column(conn, "sessions", "user_id", "TEXT")
            self._ensure_column(conn, "quizzes", "user_id", "TEXT")
            self._ensure_column(conn, "attachments", "user_id", "TEXT")
            self._ensure_column(conn, "users", "is_admin", "INTEGER NOT NULL DEFAULT 0")
            self._ensure_column(conn, "users", "is_blocked", "INTEGER NOT NULL DEFAULT 0")

    # ------------------------------------------------------------------
    # Users & Authentication
    # ------------------------------------------------------------------
    def create_user(
        self, name: str, email: str, password: str, is_admin: bool = False
    ) -> dict[str, Any]:
        norm_email = email.strip().lower()
        clean_name = name.strip()[:80] or norm_email.split("@")[0]
        user_id = uuid.uuid4().hex
        now = _utc_now()
        pw_hash = generate_password_hash(password)
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO users (id, name, email, password_hash, is_admin, is_blocked, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (user_id, clean_name, norm_email, pw_hash, 1 if is_admin else 0, now, now),
            )
        return self.get_user(user_id)  # type: ignore[return-value]

    def authenticate_user(self, email: str, password: str) -> dict[str, Any] | None:
        norm_email = (email or "").strip().lower()
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (norm_email,)).fetchone()
        if not row or not check_password_hash(row["password_hash"], password):
            return None
        return self._row_to_user(row)

    def get_or_create_local_user(self) -> dict[str, Any]:
        """Return the default local workspace user (and claim legacy rows without user_id)."""
        local_email = "local@bhashalearn.app"
        existing = self.get_user_by_email(local_email)
        if existing:
            if not existing.get("is_admin"):
                existing = self.set_user_admin_flags(existing["id"], is_admin=True) or existing
            return existing
        user = self.create_user(
            name="Local Student",
            email=local_email,
            password=secrets.token_urlsafe(24),
            is_admin=True,
        )
        # Attach any pre-auth local sessions/quizzes/attachments seamlessly
        with self.connect() as conn:
            conn.execute("UPDATE sessions SET user_id = ? WHERE user_id IS NULL", (user["id"],))
            conn.execute("UPDATE quizzes SET user_id = ? WHERE user_id IS NULL", (user["id"],))
            conn.execute("UPDATE attachments SET user_id = ? WHERE user_id IS NULL", (user["id"],))
        return user

    def get_user(self, user_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        return self._row_to_user(row) if row else None

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE email = ?", ((email or "").strip().lower(),)
            ).fetchone()
        return self._row_to_user(row) if row else None

    def update_user_profile(
        self,
        user_id: str,
        name: str | None = None,
        student_class: str | None = None,
        exam_board: str | None = None,
        onboarding_done: bool | None = None,
    ) -> dict[str, Any] | None:
        updates: list[str] = []
        values: list[Any] = []
        if name is not None and name.strip():
            updates.append("name = ?")
            values.append(name.strip()[:80])
        if student_class is not None:
            updates.append("student_class = ?")
            values.append(student_class.strip()[:60])
        if exam_board is not None:
            updates.append("exam_board = ?")
            values.append(exam_board.strip()[:60])
        if onboarding_done is not None:
            updates.append("onboarding_done = ?")
            values.append(1 if onboarding_done else 0)
        if not updates:
            return self.get_user(user_id)
        updates.append("updated_at = ?")
        values.append(_utc_now())
        values.append(user_id)
        with self.connect() as conn:
            conn.execute(f"UPDATE users SET {', '.join(updates)} WHERE id = ?", values)
        return self.get_user(user_id)

    def delete_user(self, user_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
            return cur.rowcount > 0

    @staticmethod
    def _row_to_user(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "email": row["email"],
            "student_class": row["student_class"],
            "exam_board": row["exam_board"],
            "onboarding_done": bool(row["onboarding_done"]),
            "is_admin": bool(row["is_admin"]) if "is_admin" in row.keys() else False,
            "is_blocked": bool(row["is_blocked"]) if "is_blocked" in row.keys() else False,
            "created_at": row["created_at"],
        }

    # ------------------------------------------------------------------
    # Admin Analytics & User Management
    # ------------------------------------------------------------------
    def set_user_admin_flags(
        self,
        user_id: str,
        is_admin: bool | None = None,
        is_blocked: bool | None = None,
    ) -> dict[str, Any] | None:
        updates: list[str] = []
        values: list[Any] = []
        if is_admin is not None:
            updates.append("is_admin = ?")
            values.append(1 if is_admin else 0)
        if is_blocked is not None:
            updates.append("is_blocked = ?")
            values.append(1 if is_blocked else 0)
        if not updates:
            return self.get_user(user_id)
        updates.append("updated_at = ?")
        values.append(_utc_now())
        values.append(user_id)
        with self.connect() as conn:
            cur = conn.execute(f"UPDATE users SET {', '.join(updates)} WHERE id = ?", values)
            if cur.rowcount == 0:
                return None
        return self.get_user(user_id)

    def sync_admin_emails(self, admin_emails: tuple[str, ...]) -> None:
        if not admin_emails:
            return
        with self.connect() as conn:
            for email in admin_emails:
                conn.execute("UPDATE users SET is_admin = 1 WHERE lower(email) = ?", (email.lower(),))

    def reset_user_today_quota(self, user_id: str) -> None:
        with self.connect() as conn:
            conn.execute(
                "DELETE FROM daily_usage WHERE user_id = ? AND usage_date = ?",
                (user_id, _today_iso()),
            )

    def list_all_users_admin(self, query: str = "", limit: int = 200) -> list[dict[str, Any]]:
        today = _today_iso()
        cleaned = (query or "").strip()
        params: list[Any] = [today, today, today]
        where_sql = ""
        if cleaned:
            pattern = f"%{cleaned}%"
            where_sql = "WHERE u.name LIKE ? OR u.email LIKE ? OR u.exam_board LIKE ?"
            params.extend([pattern, pattern, pattern])
        params.append(limit)

        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT u.*,
                       (SELECT COUNT(*) FROM sessions s WHERE s.user_id = u.id) AS session_count,
                       (SELECT COUNT(*) FROM messages m JOIN sessions s ON s.id = m.session_id
                        WHERE s.user_id = u.id AND m.role = 'user') AS question_count,
                       (SELECT COUNT(*) FROM quizzes q WHERE q.user_id = u.id) AS quiz_count,
                       COALESCE((SELECT count FROM daily_usage d WHERE d.user_id = u.id AND d.usage_date = ? AND d.category = 'chat'), 0) AS chat_today,
                       COALESCE((SELECT count FROM daily_usage d WHERE d.user_id = u.id AND d.usage_date = ? AND d.category = 'ocr'), 0) AS ocr_today,
                       COALESCE((SELECT count FROM daily_usage d WHERE d.user_id = u.id AND d.usage_date = ? AND d.category = 'tts'), 0) AS tts_today
                FROM users u
                {where_sql}
                ORDER BY u.created_at DESC
                LIMIT ?
                """,
                params,
            ).fetchall()

        return [
            {
                **self._row_to_user(r),
                "session_count": int(r["session_count"]),
                "question_count": int(r["question_count"]),
                "quiz_count": int(r["quiz_count"]),
                "usage_today": {
                    "chat": int(r["chat_today"]),
                    "ocr": int(r["ocr_today"]),
                    "tts": int(r["tts_today"]),
                },
            }
            for r in rows
        ]

    def get_admin_overview(self) -> dict[str, Any]:
        today = datetime.now(timezone.utc).date()
        today_iso = today.isoformat()
        start_day = today - timedelta(days=6)

        with self.connect() as conn:
            total_users = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            blocked_users = conn.execute("SELECT COUNT(*) FROM users WHERE is_blocked = 1").fetchone()[0]
            active_today = conn.execute(
                "SELECT COUNT(DISTINCT user_id) FROM daily_usage WHERE usage_date = ?", (today_iso,)
            ).fetchone()[0]
            total_sessions = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
            total_questions = conn.execute("SELECT COUNT(*) FROM messages WHERE role = 'user'").fetchone()[0]
            total_quizzes = conn.execute("SELECT COUNT(*) FROM quizzes").fetchone()[0]
            total_attempts = conn.execute("SELECT COUNT(*) FROM quiz_attempts").fetchone()[0]
            total_attachments = conn.execute("SELECT COUNT(*) FROM attachments").fetchone()[0]
            total_flashcards = conn.execute("SELECT COUNT(*) FROM flashcards").fetchone()[0]
            total_shared = conn.execute("SELECT COUNT(*) FROM shared_items").fetchone()[0]

            usage_rows = conn.execute(
                "SELECT category, SUM(count) AS total FROM daily_usage WHERE usage_date = ? GROUP BY category",
                (today_iso,),
            ).fetchall()
            lang_rows = conn.execute(
                "SELECT response_language, COUNT(*) AS cnt FROM messages WHERE role = 'assistant' GROUP BY response_language"
            ).fetchall()
            subject_rows = conn.execute(
                """
                SELECT subject, COUNT(*) AS cnt FROM sessions
                GROUP BY subject ORDER BY cnt DESC LIMIT 6
                """
            ).fetchall()
            activity_rows = conn.execute(
                """
                SELECT substr(created_at, 1, 10) AS day, COUNT(*) AS cnt
                FROM messages WHERE role = 'user' AND substr(created_at, 1, 10) >= ?
                GROUP BY day
                """,
                (start_day.isoformat(),),
            ).fetchall()

        activity_map = {r["day"]: int(r["cnt"]) for r in activity_rows}
        daily_activity = [
            {
                "date": (start_day + timedelta(days=i)).isoformat(),
                "label": (start_day + timedelta(days=i)).strftime("%a"),
                "questions": activity_map.get((start_day + timedelta(days=i)).isoformat(), 0),
            }
            for i in range(7)
        ]
        today_usage = {r["category"]: int(r["total"] or 0) for r in usage_rows}

        return {
            "total_users": int(total_users),
            "blocked_users": int(blocked_users),
            "active_today": int(active_today),
            "total_sessions": int(total_sessions),
            "total_questions": int(total_questions),
            "total_quizzes": int(total_quizzes),
            "total_attempts": int(total_attempts),
            "total_attachments": int(total_attachments),
            "total_flashcards": int(total_flashcards),
            "total_shared": int(total_shared),
            "today_usage": {
                "chat": today_usage.get("chat", 0),
                "ocr": today_usage.get("ocr", 0),
                "tts": today_usage.get("tts", 0),
                "total": sum(today_usage.values()),
            },
            "language_breakdown": {r["response_language"]: int(r["cnt"]) for r in lang_rows},
            "top_subjects": [{"subject": r["subject"], "count": int(r["cnt"])} for r in subject_rows],
            "daily_activity": daily_activity,
        }

    # ------------------------------------------------------------------
    # Persistent Daily Per-User API Quotas
    # ------------------------------------------------------------------
    def check_and_increment_quota(self, user_id: str, category: str, limit: int) -> tuple[bool, int]:
        """Atomically increment daily usage if within limit. Returns (allowed, current_count)."""
        today = _today_iso()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT count FROM daily_usage WHERE user_id = ? AND usage_date = ? AND category = ?",
                (user_id, today, category),
            ).fetchone()
            current = int(row["count"]) if row else 0
            if current >= limit:
                return False, current
            if row:
                conn.execute(
                    "UPDATE daily_usage SET count = count + 1 WHERE user_id = ? AND usage_date = ? AND category = ?",
                    (user_id, today, category),
                )
            else:
                conn.execute(
                    "INSERT INTO daily_usage (user_id, usage_date, category, count) VALUES (?, ?, ?, 1)",
                    (user_id, today, category),
                )
            return True, current + 1

    def get_today_usage(self, user_id: str) -> dict[str, int]:
        today = _today_iso()
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT category, count FROM daily_usage WHERE user_id = ? AND usage_date = ?",
                (user_id, today),
            ).fetchall()
        return {r["category"]: int(r["count"]) for r in rows}

    # ------------------------------------------------------------------
    # Sessions (scoped by user_id)
    # ------------------------------------------------------------------
    def create_session(
        self,
        title: str = "New Study Session",
        topic: str = "",
        subject: str = "General",
        response_language: str = "auto",
        detected_language: str = "en",
        level: str = "beginner",
        user_id: str | None = None,
    ) -> dict[str, Any]:
        now = _utc_now()
        session_id = uuid.uuid4().hex
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO sessions (
                    id, user_id, title, topic, subject, response_language,
                    detected_language, level, is_completed, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (
                    session_id,
                    user_id,
                    title.strip()[:120] or "New Study Session",
                    topic.strip()[:120],
                    subject.strip()[:60] or "General",
                    response_language,
                    detected_language,
                    level,
                    now,
                    now,
                ),
            )
        return self.get_session(session_id, user_id=user_id)  # type: ignore[return-value]

    def get_session(self, session_id: str, user_id: str | None = None) -> dict[str, Any] | None:
        with self.connect() as conn:
            if user_id is not None:
                row = conn.execute(
                    """
                    SELECT s.*,
                           (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS message_count,
                           (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id AND m.role = 'user') AS question_count
                    FROM sessions s
                    WHERE s.id = ? AND s.user_id = ?
                    """,
                    (session_id, user_id),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT s.*,
                           (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS message_count,
                           (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id AND m.role = 'user') AS question_count
                    FROM sessions s
                    WHERE s.id = ?
                    """,
                    (session_id,),
                ).fetchone()
        return self._row_to_session(row) if row else None

    def list_sessions(
        self, limit: int = 50, query: str = "", user_id: str | None = None
    ) -> list[dict[str, Any]]:
        cleaned_query = (query or "").strip()
        params: list[Any] = []
        where_clauses: list[str] = []

        if user_id is not None:
            where_clauses.append("s.user_id = ?")
            params.append(user_id)
        if cleaned_query:
            pattern = f"%{cleaned_query}%"
            where_clauses.append(
                "(s.title LIKE ? OR s.topic LIKE ? OR s.subject LIKE ? "
                "OR EXISTS (SELECT 1 FROM messages m WHERE m.session_id = s.id AND m.content LIKE ?))"
            )
            params.extend([pattern, pattern, pattern, pattern])

        where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        params.append(limit)

        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT s.*,
                       (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS message_count,
                       (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id AND m.role = 'user') AS question_count
                FROM sessions s
                {where_sql}
                ORDER BY s.updated_at DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        return [self._row_to_session(r) for r in rows]

    def update_session(
        self, session_id: str, user_id: str | None = None, **fields: Any
    ) -> dict[str, Any] | None:
        allowed = {
            "title",
            "topic",
            "subject",
            "response_language",
            "detected_language",
            "level",
            "is_completed",
        }
        updates: list[str] = []
        values: list[Any] = []
        for key, value in fields.items():
            if key not in allowed or value is None:
                continue
            if key == "is_completed":
                value = 1 if value else 0
            elif key in {"title", "topic"}:
                value = str(value).strip()[:120]
            elif key == "subject":
                value = str(value).strip()[:60] or "General"
            updates.append(f"{key} = ?")
            values.append(value)

        if not updates:
            return self.get_session(session_id, user_id=user_id)

        updates.append("updated_at = ?")
        values.append(_utc_now())
        values.append(session_id)

        where_sql = "id = ?"
        if user_id is not None:
            where_sql += " AND user_id = ?"
            values.append(user_id)

        with self.connect() as conn:
            cur = conn.execute(
                f"UPDATE sessions SET {', '.join(updates)} WHERE {where_sql}",
                values,
            )
            if cur.rowcount == 0:
                return None
        return self.get_session(session_id, user_id=user_id)

    def delete_session(self, session_id: str, user_id: str | None = None) -> bool:
        with self.connect() as conn:
            if user_id is not None:
                cur = conn.execute(
                    "DELETE FROM sessions WHERE id = ? AND user_id = ?", (session_id, user_id)
                )
            else:
                cur = conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
            return cur.rowcount > 0

    def pop_last_turn(self, session_id: str, user_id: str | None = None) -> dict[str, Any] | None:
        if user_id is not None and not self.get_session(session_id, user_id=user_id):
            return None
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, role, content FROM messages
                WHERE session_id = ?
                ORDER BY created_at DESC, rowid DESC
                LIMIT 2
                """,
                (session_id,),
            ).fetchall()
            if not rows:
                return None

            last_user = next((r for r in rows if r["role"] == "user"), None)
            if not last_user:
                return None

            ids_to_delete = [
                r["id"] for r in rows if r["role"] == "assistant" or r["id"] == last_user["id"]
            ]
            for mid in ids_to_delete:
                conn.execute("DELETE FROM messages WHERE id = ?", (mid,))
            conn.execute(
                "UPDATE sessions SET updated_at = ? WHERE id = ?",
                (_utc_now(), session_id),
            )
            return {"id": last_user["id"], "content": last_user["content"]}

    def truncate_from_message(
        self, session_id: str, message_id: str, user_id: str | None = None
    ) -> bool:
        """Delete a message and all subsequent messages in a session (for Edit & Resend)."""
        if user_id is not None and not self.get_session(session_id, user_id=user_id):
            return False
        with self.connect() as conn:
            target = conn.execute(
                "SELECT rowid AS _rowid, created_at FROM messages WHERE id = ? AND session_id = ?",
                (message_id, session_id),
            ).fetchone()
            if not target:
                return False
            conn.execute(
                "DELETE FROM messages WHERE session_id = ? AND rowid >= ?",
                (session_id, target["_rowid"]),
            )
            conn.execute(
                "UPDATE sessions SET updated_at = ? WHERE id = ?",
                (_utc_now(), session_id),
            )
            return True

    @staticmethod
    def _row_to_session(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "title": row["title"],
            "topic": row["topic"],
            "subject": row["subject"],
            "response_language": row["response_language"],
            "detected_language": row["detected_language"],
            "level": row["level"],
            "is_completed": bool(row["is_completed"]),
            "message_count": int(row["message_count"]),
            "question_count": int(row["question_count"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    # ------------------------------------------------------------------
    # Messages
    # ------------------------------------------------------------------
    def add_message(
        self,
        session_id: str,
        role: str,
        content: str,
        question_type: str = "general",
        detected_language: str = "en",
        response_language: str = "en",
    ) -> dict[str, Any]:
        now = _utc_now()
        msg_id = uuid.uuid4().hex
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO messages (
                    id, session_id, role, content, question_type,
                    detected_language, response_language, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    msg_id,
                    session_id,
                    role,
                    content,
                    question_type,
                    detected_language,
                    response_language,
                    now,
                ),
            )
            conn.execute(
                "UPDATE sessions SET updated_at = ? WHERE id = ?",
                (now, session_id),
            )
        return {
            "id": msg_id,
            "session_id": session_id,
            "role": role,
            "content": content,
            "question_type": question_type,
            "detected_language": detected_language,
            "response_language": response_language,
            "created_at": now,
        }

    def get_messages(self, session_id: str, limit: int | None = None) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if limit is not None:
                rows = conn.execute(
                    """
                    SELECT * FROM (
                        SELECT rowid AS _rowid, * FROM messages
                        WHERE session_id = ?
                        ORDER BY created_at DESC, rowid DESC
                        LIMIT ?
                    ) sub
                    ORDER BY created_at ASC, _rowid ASC
                    """,
                    (session_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM messages
                    WHERE session_id = ?
                    ORDER BY created_at ASC, rowid ASC
                    """,
                    (session_id,),
                ).fetchall()

        return [
            {
                "id": r["id"],
                "session_id": r["session_id"],
                "role": r["role"],
                "content": r["content"],
                "question_type": r["question_type"],
                "detected_language": r["detected_language"],
                "response_language": r["response_language"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Quizzes (scoped by user_id)
    # ------------------------------------------------------------------
    def create_quiz(
        self,
        topic: str,
        language: str,
        difficulty: str,
        quiz_type: str,
        questions: list[dict[str, Any]],
        session_id: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        quiz_id = uuid.uuid4().hex
        now = _utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO quizzes (
                    id, user_id, session_id, topic, language, difficulty, quiz_type, questions_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    quiz_id,
                    user_id,
                    session_id,
                    topic.strip()[:120],
                    language,
                    difficulty,
                    quiz_type,
                    json.dumps(questions, ensure_ascii=False),
                    now,
                ),
            )
        return self.get_quiz(quiz_id, user_id=user_id)  # type: ignore[return-value]

    def get_quiz(self, quiz_id: str, user_id: str | None = None) -> dict[str, Any] | None:
        with self.connect() as conn:
            if user_id is not None:
                row = conn.execute(
                    "SELECT * FROM quizzes WHERE id = ? AND user_id = ?", (quiz_id, user_id)
                ).fetchone()
            else:
                row = conn.execute("SELECT * FROM quizzes WHERE id = ?", (quiz_id,)).fetchone()
            if not row:
                return None
            attempts = conn.execute(
                """
                SELECT id, answers_json, score, total, created_at
                FROM quiz_attempts
                WHERE quiz_id = ?
                ORDER BY created_at DESC
                """,
                (quiz_id,),
            ).fetchall()

        return {
            "id": row["id"],
            "session_id": row["session_id"],
            "topic": row["topic"],
            "language": row["language"],
            "difficulty": row["difficulty"],
            "quiz_type": row["quiz_type"],
            "questions": json.loads(row["questions_json"]),
            "created_at": row["created_at"],
            "attempts": [
                {
                    "id": a["id"],
                    "answers": json.loads(a["answers_json"]),
                    "score": float(a["score"]),
                    "total": int(a["total"]),
                    "percentage": round((float(a["score"]) / a["total"]) * 100, 1)
                    if a["total"]
                    else 0.0,
                    "created_at": a["created_at"],
                }
                for a in attempts
            ],
        }

    def list_quizzes(self, limit: int = 30, user_id: str | None = None) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if user_id is not None:
                rows = conn.execute(
                    """
                    SELECT q.id, q.session_id, q.topic, q.language, q.difficulty,
                           q.quiz_type, q.questions_json, q.created_at,
                           (SELECT COUNT(*) FROM quiz_attempts a WHERE a.quiz_id = q.id) AS attempt_count,
                           (SELECT MAX(CAST(a.score AS REAL) / NULLIF(a.total, 0) * 100.0)
                            FROM quiz_attempts a WHERE a.quiz_id = q.id) AS best_percentage
                    FROM quizzes q
                    WHERE q.user_id = ?
                    ORDER BY q.created_at DESC
                    LIMIT ?
                    """,
                    (user_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT q.id, q.session_id, q.topic, q.language, q.difficulty,
                           q.quiz_type, q.questions_json, q.created_at,
                           (SELECT COUNT(*) FROM quiz_attempts a WHERE a.quiz_id = q.id) AS attempt_count,
                           (SELECT MAX(CAST(a.score AS REAL) / NULLIF(a.total, 0) * 100.0)
                            FROM quiz_attempts a WHERE a.quiz_id = q.id) AS best_percentage
                    FROM quizzes q
                    ORDER BY q.created_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()

        return [
            {
                "id": r["id"],
                "session_id": r["session_id"],
                "topic": r["topic"],
                "language": r["language"],
                "difficulty": r["difficulty"],
                "quiz_type": r["quiz_type"],
                "question_count": len(json.loads(r["questions_json"])),
                "attempt_count": int(r["attempt_count"]),
                "best_percentage": round(float(r["best_percentage"]), 1)
                if r["best_percentage"] is not None
                else None,
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def record_quiz_attempt(
        self,
        quiz_id: str,
        answers: dict[str, Any],
        score: float,
        total: int,
    ) -> dict[str, Any]:
        attempt_id = uuid.uuid4().hex
        now = _utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO quiz_attempts (id, quiz_id, answers_json, score, total, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    attempt_id,
                    quiz_id,
                    json.dumps(answers, ensure_ascii=False),
                    float(score),
                    int(total),
                    now,
                ),
            )
        return {
            "id": attempt_id,
            "quiz_id": quiz_id,
            "answers": answers,
            "score": float(score),
            "total": int(total),
            "percentage": round((float(score) / total) * 100, 1) if total else 0.0,
            "created_at": now,
        }

    # ------------------------------------------------------------------
    # Flashcards (weak-topic spaced revision)
    # ------------------------------------------------------------------
    def add_flashcard(
        self,
        user_id: str,
        topic: str,
        front: str,
        back: str,
        language: str = "en",
        quiz_id: str | None = None,
    ) -> dict[str, Any]:
        # Avoid exact duplicate unmastered cards for the same question
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT id FROM flashcards WHERE user_id = ? AND front = ? AND mastered = 0",
                (user_id, front.strip()),
            ).fetchone()
            if existing:
                row = conn.execute("SELECT * FROM flashcards WHERE id = ?", (existing["id"],)).fetchone()
                return self._row_to_flashcard(row)
            fc_id = uuid.uuid4().hex
            now = _utc_now()
            conn.execute(
                """
                INSERT INTO flashcards (id, user_id, quiz_id, topic, language, front, back, mastered, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (fc_id, user_id, quiz_id, topic.strip()[:120], language, front.strip(), back.strip(), now),
            )
            row = conn.execute("SELECT * FROM flashcards WHERE id = ?", (fc_id,)).fetchone()
        return self._row_to_flashcard(row)

    def list_flashcards(self, user_id: str, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM flashcards
                WHERE user_id = ?
                ORDER BY mastered ASC, created_at DESC
                LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
        return [self._row_to_flashcard(r) for r in rows]

    def update_flashcard(self, flashcard_id: str, user_id: str, mastered: bool) -> dict[str, Any] | None:
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE flashcards SET mastered = ? WHERE id = ? AND user_id = ?",
                (1 if mastered else 0, flashcard_id, user_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM flashcards WHERE id = ?", (flashcard_id,)).fetchone()
        return self._row_to_flashcard(row)

    def delete_flashcard(self, flashcard_id: str, user_id: str) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM flashcards WHERE id = ? AND user_id = ?", (flashcard_id, user_id)
            )
            return cur.rowcount > 0

    @staticmethod
    def _row_to_flashcard(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "quiz_id": row["quiz_id"],
            "topic": row["topic"],
            "language": row["language"],
            "front": row["front"],
            "back": row["back"],
            "mastered": bool(row["mastered"]),
            "created_at": row["created_at"],
        }

    # ------------------------------------------------------------------
    # Shareable Read-Only Links
    # ------------------------------------------------------------------
    def create_shared_item(
        self,
        item_type: str,
        title: str,
        language: str,
        content: dict[str, Any],
        user_id: str | None = None,
    ) -> dict[str, Any]:
        token = secrets.token_urlsafe(9)
        now = _utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO shared_items (token, user_id, item_type, title, language, content_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    token,
                    user_id,
                    item_type,
                    title.strip()[:140],
                    language,
                    json.dumps(content, ensure_ascii=False),
                    now,
                ),
            )
        return {"token": token, "item_type": item_type, "title": title, "created_at": now}

    def get_shared_item(self, token: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM shared_items WHERE token = ?", (token,)).fetchone()
        if not row:
            return None
        return {
            "token": row["token"],
            "item_type": row["item_type"],
            "title": row["title"],
            "language": row["language"],
            "content": json.loads(row["content_json"]),
            "created_at": row["created_at"],
        }

    # ------------------------------------------------------------------
    # PDF & Image Attachments (scoped by user_id)
    # ------------------------------------------------------------------
    def create_attachment(
        self,
        filename: str,
        file_type: str,
        page_count: int,
        extraction_method: str,
        extracted_text: str,
        session_id: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        att_id = uuid.uuid4().hex
        now = _utc_now()
        char_count = len(extracted_text or "")
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO attachments (
                    id, user_id, session_id, filename, file_type, page_count,
                    extraction_method, extracted_text, char_count, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    att_id,
                    user_id,
                    session_id,
                    filename.strip()[:160],
                    file_type,
                    max(1, int(page_count)),
                    extraction_method,
                    extracted_text,
                    char_count,
                    now,
                ),
            )
        return self.get_attachment(att_id, user_id=user_id)  # type: ignore[return-value]

    def get_attachment(
        self, attachment_id: str, include_text: bool = False, user_id: str | None = None
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            if user_id is not None:
                row = conn.execute(
                    "SELECT * FROM attachments WHERE id = ? AND user_id = ?",
                    (attachment_id, user_id),
                ).fetchone()
            else:
                row = conn.execute("SELECT * FROM attachments WHERE id = ?", (attachment_id,)).fetchone()
        return self._row_to_attachment(row, include_text=include_text) if row else None

    def get_attachments_by_ids(
        self, attachment_ids: list[str], include_text: bool = True, user_id: str | None = None
    ) -> list[dict[str, Any]]:
        if not attachment_ids:
            return []
        placeholders = ",".join("?" for _ in attachment_ids)
        params: list[Any] = list(attachment_ids)
        sql = f"SELECT * FROM attachments WHERE id IN ({placeholders})"
        if user_id is not None:
            sql += " AND user_id = ?"
            params.append(user_id)
        sql += " ORDER BY created_at ASC"
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_attachment(r, include_text=include_text) for r in rows]

    def get_session_attachments(
        self, session_id: str, include_text: bool = False, user_id: str | None = None
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if user_id is not None:
                rows = conn.execute(
                    "SELECT * FROM attachments WHERE session_id = ? AND user_id = ? ORDER BY created_at ASC",
                    (session_id, user_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM attachments WHERE session_id = ? ORDER BY created_at ASC",
                    (session_id,),
                ).fetchall()
        return [self._row_to_attachment(r, include_text=include_text) for r in rows]

    def link_attachments_to_session(
        self, attachment_ids: list[str], session_id: str, user_id: str | None = None
    ) -> None:
        if not attachment_ids:
            return
        placeholders = ",".join("?" for _ in attachment_ids)
        params: list[Any] = [session_id, *attachment_ids, session_id]
        sql = (
            f"UPDATE attachments SET session_id = ? "
            f"WHERE id IN ({placeholders}) AND (session_id IS NULL OR session_id = ?)"
        )
        if user_id is not None:
            sql += " AND user_id = ?"
            params.append(user_id)
        with self.connect() as conn:
            conn.execute(sql, params)

    def delete_attachment(self, attachment_id: str, user_id: str | None = None) -> bool:
        with self.connect() as conn:
            if user_id is not None:
                cur = conn.execute(
                    "DELETE FROM attachments WHERE id = ? AND user_id = ?",
                    (attachment_id, user_id),
                )
            else:
                cur = conn.execute("DELETE FROM attachments WHERE id = ?", (attachment_id,))
            return cur.rowcount > 0

    @staticmethod
    def _row_to_attachment(row: sqlite3.Row, include_text: bool = False) -> dict[str, Any]:
        item: dict[str, Any] = {
            "id": row["id"],
            "session_id": row["session_id"],
            "filename": row["filename"],
            "file_type": row["file_type"],
            "page_count": int(row["page_count"]),
            "extraction_method": row["extraction_method"],
            "char_count": int(row["char_count"]),
            "created_at": row["created_at"],
        }
        if include_text:
            item["extracted_text"] = row["extracted_text"]
        return item

    # ------------------------------------------------------------------
    # Real Learning Progress Analytics (scoped per user, NO fake data)
    # ------------------------------------------------------------------
    def get_progress_summary(self, user_id: str | None = None) -> dict[str, Any]:
        user_filter_s = "WHERE user_id = ?" if user_id is not None else ""
        user_params: tuple[Any, ...] = (user_id,) if user_id is not None else ()

        with self.connect() as conn:
            total_sessions = conn.execute(
                f"SELECT COUNT(*) FROM sessions {user_filter_s}", user_params
            ).fetchone()[0]
            completed_lessons = conn.execute(
                f"SELECT COUNT(*) FROM sessions {'WHERE user_id = ? AND is_completed = 1' if user_id is not None else 'WHERE is_completed = 1'}",
                user_params,
            ).fetchone()[0]
            total_questions = conn.execute(
                f"""
                SELECT COUNT(*) FROM messages m
                JOIN sessions s ON s.id = m.session_id
                WHERE m.role = 'user' {'AND s.user_id = ?' if user_id is not None else ''}
                """,
                user_params,
            ).fetchone()[0]
            topics_rows = conn.execute(
                f"""
                SELECT DISTINCT topic FROM sessions
                WHERE TRIM(topic) != '' {'AND user_id = ?' if user_id is not None else ''}
                ORDER BY updated_at DESC
                """,
                user_params,
            ).fetchall()

            recent_subjects_rows = conn.execute(
                f"""
                SELECT subject,
                       COUNT(*) AS session_count,
                       SUM(CASE WHEN is_completed = 1 THEN 1 ELSE 0 END) AS completed_count,
                       MAX(updated_at) AS last_studied
                FROM sessions
                WHERE EXISTS (SELECT 1 FROM messages m WHERE m.session_id = sessions.id)
                {'AND user_id = ?' if user_id is not None else ''}
                GROUP BY subject
                ORDER BY last_studied DESC
                LIMIT 8
                """,
                user_params,
            ).fetchall()

            language_rows = conn.execute(
                f"""
                SELECT m.response_language, COUNT(*) AS cnt
                FROM messages m
                JOIN sessions s ON s.id = m.session_id
                WHERE m.role = 'assistant' {'AND s.user_id = ?' if user_id is not None else ''}
                GROUP BY m.response_language
                """,
                user_params,
            ).fetchall()

            qtype_rows = conn.execute(
                f"""
                SELECT m.question_type, COUNT(*) AS cnt
                FROM messages m
                JOIN sessions s ON s.id = m.session_id
                WHERE m.role = 'user' {'AND s.user_id = ?' if user_id is not None else ''}
                GROUP BY m.question_type
                ORDER BY cnt DESC
                """,
                user_params,
            ).fetchall()

            today = datetime.now(timezone.utc).date()
            start_day = today - timedelta(days=6)
            activity_rows = conn.execute(
                f"""
                SELECT substr(m.created_at, 1, 10) AS day, COUNT(*) AS cnt
                FROM messages m
                JOIN sessions s ON s.id = m.session_id
                WHERE m.role = 'user' AND substr(m.created_at, 1, 10) >= ?
                {'AND s.user_id = ?' if user_id is not None else ''}
                GROUP BY day
                """,
                (start_day.isoformat(), user_id) if user_id is not None else (start_day.isoformat(),),
            ).fetchall()

            quiz_count = conn.execute(
                f"SELECT COUNT(*) FROM quizzes {user_filter_s}", user_params
            ).fetchone()[0]
            attempt_rows = conn.execute(
                f"""
                SELECT a.id, a.quiz_id, a.score, a.total, a.created_at,
                       q.topic, q.language, q.difficulty
                FROM quiz_attempts a
                JOIN quizzes q ON q.id = a.quiz_id
                {'WHERE q.user_id = ?' if user_id is not None else ''}
                ORDER BY a.created_at DESC
                LIMIT 10
                """,
                user_params,
            ).fetchall()
            avg_row = conn.execute(
                f"""
                SELECT COUNT(*) AS attempts,
                       SUM(a.score) AS sum_score,
                       SUM(a.total) AS sum_total
                FROM quiz_attempts a
                JOIN quizzes q ON q.id = a.quiz_id
                {'WHERE q.user_id = ?' if user_id is not None else ''}
                """,
                user_params,
            ).fetchone()

            flashcards_due = (
                conn.execute(
                    "SELECT COUNT(*) FROM flashcards WHERE user_id = ? AND mastered = 0",
                    (user_id,),
                ).fetchone()[0]
                if user_id is not None
                else 0
            )

        activity_map = {r["day"]: int(r["cnt"]) for r in activity_rows}
        daily_activity = []
        for offset in range(7):
            day = start_day + timedelta(days=offset)
            iso = day.isoformat()
            daily_activity.append(
                {
                    "date": iso,
                    "label": day.strftime("%a"),
                    "questions": activity_map.get(iso, 0),
                }
            )

        total_attempts = int(avg_row["attempts"] or 0)
        sum_score = float(avg_row["sum_score"] or 0.0)
        sum_total = int(avg_row["sum_total"] or 0)
        avg_quiz_pct = round((sum_score / sum_total) * 100, 1) if sum_total > 0 else None

        # Compute real consecutive learning streak (days with >=1 question ending today or yesterday)
        streak_days = 0
        if activity_map:
            cursor = today if activity_map.get(today.isoformat(), 0) > 0 else today - timedelta(days=1)
            while activity_map.get(cursor.isoformat(), 0) > 0:
                streak_days += 1
                cursor -= timedelta(days=1)

        return {
            "total_sessions": int(total_sessions),
            "completed_lessons": int(completed_lessons),
            "total_questions": int(total_questions),
            "topics_studied_count": len(topics_rows),
            "topics_studied": [r["topic"] for r in topics_rows[:20]],
            "streak_days": streak_days,
            "flashcards_due": int(flashcards_due),
            "recent_subjects": [
                {
                    "subject": r["subject"],
                    "session_count": int(r["session_count"]),
                    "completed_count": int(r["completed_count"] or 0),
                    "last_studied": r["last_studied"],
                }
                for r in recent_subjects_rows
            ],
            "language_breakdown": {r["response_language"]: int(r["cnt"]) for r in language_rows},
            "question_type_breakdown": {r["question_type"]: int(r["cnt"]) for r in qtype_rows},
            "daily_activity": daily_activity,
            "quiz_stats": {
                "quizzes_created": int(quiz_count),
                "total_attempts": total_attempts,
                "average_percentage": avg_quiz_pct,
                "recent_attempts": [
                    {
                        "id": a["id"],
                        "quiz_id": a["quiz_id"],
                        "topic": a["topic"],
                        "language": a["language"],
                        "difficulty": a["difficulty"],
                        "score": float(a["score"]),
                        "total": int(a["total"]),
                        "percentage": round((float(a["score"]) / a["total"]) * 100, 1)
                        if a["total"]
                        else 0.0,
                        "created_at": a["created_at"],
                    }
                    for a in attempt_rows
                ],
            },
        }
