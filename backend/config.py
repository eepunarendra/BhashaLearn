"""Application configuration loaded cleanly from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(value: str | None, default: int, minimum: int = 1) -> int:
    if value is None:
        return default
    try:
        parsed = int(value)
        return max(minimum, parsed)
    except ValueError:
        return default


@dataclass(frozen=True)
class Config:
    """Immutable configuration object for BhashaLearn."""

    base_dir: Path
    secret_key: str
    debug: bool
    port: int
    database_path: Path
    sarvam_api_key: str
    sarvam_model: str
    sarvam_fast_model: str
    max_history_messages: int
    max_history_chars: int
    daily_chat_limit: int = 80
    daily_ocr_limit: int = 20
    daily_tts_limit: int = 50
    admin_emails: tuple[str, ...] = ()
    auth_required: bool = False
    max_message_length: int = 4000
    request_timeout_seconds: int = 60

    @property
    def is_ai_configured(self) -> bool:
        """Return True if a non-placeholder Sarvam API key is configured."""
        key = self.sarvam_api_key.strip()
        return bool(key) and key != "your_sarvam_api_key_here"


def load_config() -> Config:
    """Build Config from the current environment."""
    raw_db = os.getenv("DATABASE_PATH", "data/bhashalearn.db").strip()
    db_path = Path(raw_db)
    if not db_path.is_absolute():
        db_path = BASE_DIR / db_path

    main_model = os.getenv("SARVAM_MODEL", "sarvam-105b").strip() or "sarvam-105b"
    fast_model = os.getenv("SARVAM_FAST_MODEL", main_model).strip() or main_model
    raw_admins = os.getenv("ADMIN_EMAILS", "")
    admin_emails = tuple(
        e.strip().lower() for e in raw_admins.split(",") if e.strip()
    )

    return Config(
        base_dir=BASE_DIR,
        secret_key=os.getenv("SECRET_KEY", "bhashalearn-dev-secret-change-in-prod"),
        debug=_parse_bool(os.getenv("FLASK_DEBUG"), default=True),
        port=_parse_int(os.getenv("PORT"), default=5000, minimum=1),
        database_path=db_path,
        sarvam_api_key=os.getenv("SARVAM_API_KEY", "").strip(),
        sarvam_model=main_model,
        sarvam_fast_model=fast_model,
        max_history_messages=_parse_int(os.getenv("MAX_HISTORY_MESSAGES"), default=14, minimum=2),
        max_history_chars=_parse_int(os.getenv("MAX_HISTORY_CHARS"), default=12000, minimum=1000),
        daily_chat_limit=_parse_int(os.getenv("DAILY_CHAT_LIMIT"), default=80, minimum=1),
        daily_ocr_limit=_parse_int(os.getenv("DAILY_OCR_LIMIT"), default=20, minimum=1),
        daily_tts_limit=_parse_int(os.getenv("DAILY_TTS_LIMIT"), default=50, minimum=1),
        admin_emails=admin_emails,
        auth_required=_parse_bool(os.getenv("AUTH_REQUIRED"), default=False),
    )
