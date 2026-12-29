"""Validation helpers for REST API payloads."""

from __future__ import annotations

ALLOWED_LANGUAGES = {"auto", "en", "te", "hi", "ta", "kn", "ml", "bn", "mr"}
ALLOWED_CONCRETE_LANGUAGES = {"en", "te", "hi", "ta", "kn", "ml", "bn", "mr"}
ALLOWED_LEVELS = {"beginner", "intermediate", "advanced"}
ALLOWED_QUIZ_TYPES = {"mcq", "short", "mixed"}
ALLOWED_DIFFICULTIES = {"easy", "medium", "hard"}


def clean_text(value: object, max_length: int = 4000) -> str:
    """Convert value to a stripped string bounded by max_length."""
    if not isinstance(value, str):
        return ""
    return value.strip()[:max_length]


def normalize_language(value: object, allow_auto: bool = True) -> str:
    """Normalize a language code to one of our supported codes."""
    if not isinstance(value, str):
        return "auto" if allow_auto else "en"
    code = value.strip().lower()
    allowed = ALLOWED_LANGUAGES if allow_auto else ALLOWED_CONCRETE_LANGUAGES
    if code in allowed:
        return code
    return "auto" if allow_auto else "en"


def normalize_level(value: object) -> str:
    """Normalize student knowledge level."""
    if not isinstance(value, str):
        return "beginner"
    level = value.strip().lower()
    return level if level in ALLOWED_LEVELS else "beginner"


def normalize_quiz_type(value: object) -> str:
    if not isinstance(value, str):
        return "mcq"
    qt = value.strip().lower()
    return qt if qt in ALLOWED_QUIZ_TYPES else "mcq"


def normalize_difficulty(value: object) -> str:
    if not isinstance(value, str):
        return "medium"
    diff = value.strip().lower()
    return diff if diff in ALLOWED_DIFFICULTIES else "medium"
