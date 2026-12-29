"""Hybrid multilingual language detector for English, Telugu, and Hindi.

Handles:
1. Explicit language override requests inside the prompt (e.g., "explain in Telugu",
   "hindi mein batao", "తెలుగులో వివరించు").
2. Native script detection via Unicode ranges (Telugu & Devanagari), including
   mixed-script technical questions like "Python లో loops అంటే ఏంటి?".
3. Romanized Telugu (Tenglish) and Romanized Hindi (Hinglish) detection via
   weighted lexical markers and phrase bigrams (avoiding Unicode-only blind spots).
4. Strict separation between UI language, detected question language, and
   final tutor response language.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

LANGUAGE_NAMES = {
    "en": "English",
    "te": "Telugu",
    "hi": "Hindi",
    "ta": "Tamil",
    "kn": "Kannada",
    "ml": "Malayalam",
    "bn": "Bengali",
    "mr": "Marathi",
}

LANGUAGE_NATIVE_NAMES = {
    "en": "English",
    "te": "తెలుగు",
    "hi": "हिन्दी",
    "ta": "தமிழ்",
    "kn": "ಕನ್ನಡ",
    "ml": "മലയാളം",
    "bn": "বাংলা",
    "mr": "मराठी",
}

# Explicit language override patterns (case-insensitive)
_OVERRIDE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "te",
        re.compile(
            r"(?:"
            r"\b(?:in|into|to)\s+telugu\b"
            r"|\b(?:explain|answer|reply|respond|teach|translate|write|speak|describe)\s+(?:it\s+|this\s+|me\s+)?(?:in\s+)?telugu\b"
            r"|\btelugu\s+(?:lo|loo|la|mein|me)\b"
            r"|తెలుగులో"
            r"|తెలుగు\s*లో"
            r"|తెలుగులోకి"
            r")",
            re.IGNORECASE,
        ),
    ),
    (
        "hi",
        re.compile(
            r"(?:"
            r"\b(?:in|into|to)\s+hindi\b"
            r"|\b(?:explain|answer|reply|respond|teach|translate|write|speak|describe)\s+(?:it\s+|this\s+|me\s+)?(?:in\s+)?hindi\b"
            r"|\bhindi\s+(?:mein|me|main|lo|loo)\b"
            r"|हिंदी\s*में"
            r"|हिन्दी\s*में"
            r"|हिंदी\s*मे"
            r"|हिन्दी\s*मे"
            r")",
            re.IGNORECASE,
        ),
    ),
    (
        "en",
        re.compile(
            r"(?:"
            r"\b(?:in|into|to)\s+english\b"
            r"|\b(?:explain|answer|reply|respond|teach|translate|write|speak|describe)\s+(?:it\s+|this\s+|me\s+)?(?:in\s+)?english\b"
            r"|\benglish\s+(?:lo|loo|mein|me|main)\b"
            r"|ఇంగ్లీష్\s*లో"
            r"|ఇంగ్లిష్\s*లో"
            r"|आंग्ल\s*में"
            r"|अंग्रेजी\s*में"
            r"|अंग्रेज़ी\s*में"
            r"|इंग्लिश\s*में"
            r")",
            re.IGNORECASE,
        ),
    ),
    ("ta", re.compile(r"(?:\b(?:in|into|to)\s+tamil\b|தமிழில்|தமிழ்\s*இல்)", re.IGNORECASE)),
    ("kn", re.compile(r"(?:\b(?:in|into|to)\s+kannada\b|ಕನ್ನಡದಲ್ಲಿ|ಕನ್ನಡ\s*ದಲ್ಲಿ)", re.IGNORECASE)),
    ("ml", re.compile(r"(?:\b(?:in|into|to)\s+malayalam\b|മലയാളത്തിൽ)", re.IGNORECASE)),
    ("bn", re.compile(r"(?:\b(?:in|into|to)\s+bengali\b|\b(?:in|into|to)\s+bangla\b|বাংলায়|বাংলাতে)", re.IGNORECASE)),
    ("mr", re.compile(r"(?:\b(?:in|into|to)\s+marathi\b|मराठीत|मराठी\s*मध्ये)", re.IGNORECASE)),
]

# Weighted Romanized Telugu (Tenglish) vocabulary
_TENGLISH_STRONG: dict[str, float] = {
    "enti": 3.0,
    "entidi": 3.0,
    "emiti": 3.0,
    "emito": 2.5,
    "ela": 2.5,
    "elaa": 2.5,
    "enduku": 3.0,
    "ekkada": 3.0,
    "eppudu": 3.0,
    "evaru": 3.0,
    "cheppu": 3.0,
    "cheppandi": 3.2,
    "chepandi": 3.0,
    "cheppagalava": 3.2,
    "cheppagalara": 3.2,
    "gurinchi": 3.0,
    "gurunchi": 3.0,
    "ante": 2.2,
    "antey": 2.5,
    "antaru": 2.5,
    "undi": 2.5,
    "undhi": 2.8,
    "unnai": 2.8,
    "unnayi": 2.8,
    "unna": 2.0,
    "untundi": 3.0,
    "untundhi": 3.0,
    "cheyali": 3.0,
    "cheyyali": 3.0,
    "cheyadam": 3.0,
    "chesaru": 3.0,
    "chestundi": 3.0,
    "chestundhi": 3.0,
    "chestu": 2.5,
    "chesedi": 2.8,
    "vivarinchu": 3.2,
    "vivarinchandi": 3.5,
    "teliyadu": 3.0,
    "telusu": 2.5,
    "telusukovali": 3.2,
    "nerchuko": 3.0,
    "nerchukovali": 3.2,
    "artham": 2.8,
    "ardham": 2.8,
    "kavali": 2.8,
    "kaavali": 2.8,
    "ledu": 2.5,
    "ledhu": 2.8,
    "rakalu": 2.8,
    "udaharana": 2.8,
    "udaharanalu": 3.0,
    "prashna": 2.5,
    "samadhanam": 2.8,
    "vyathyasam": 3.0,
    "theda": 2.5,
    "teng": 2.0,
    "tenglish": 3.0,
    "nenu": 2.4,
    "naku": 2.5,
    "naaku": 2.6,
    "meeru": 2.4,
    "manam": 2.2,
    "mana": 1.8,
    "idhi": 2.5,
    "adhi": 2.5,
    "deeni": 2.6,
    "dini": 2.2,
    "vaati": 2.6,
    "vaatiki": 2.8,
    "kosam": 2.4,
    "varaku": 2.4,
    "kuda": 2.2,
    "kooda": 2.5,
    "chala": 2.2,
    "chaala": 2.5,
    "avunu": 2.5,
    "kadha": 2.5,
    "kada": 2.0,
    "vundi": 2.6,
    "vundhi": 2.8,
    "ayite": 2.5,
    "aithe": 2.5,
    "ayithe": 2.6,
    "edaina": 2.8,
    "edhi": 2.5,
    "deniki": 2.6,
    "deeniki": 2.8,
    "elaago": 2.8,
    "oka": 2.2,
    "okati": 2.5,
    "rendu": 2.2,
    "moodu": 2.2,
    "modati": 2.6,
    "rendava": 2.6,
    "manchi": 2.0,
    "pedda": 2.0,
    "chinna": 2.0,
    "sulabhanga": 3.2,
    "telugulo": 3.5,
}

# Soft Telugu particles (only contribute when paired with other clues)
_TENGLISH_SOFT: dict[str, float] = {
    "lo": 1.0,
    "ni": 0.9,
    "ki": 0.8,
    "gaa": 1.1,
    "idi": 1.4,
    "adi": 1.4,
    "nuvvu": 2.0,
    "mee": 1.2,
    "naa": 1.2,
    "baaga": 2.0,
    "telugu": 1.2,
    "bhasha": 1.0,
}

# Weighted Romanized Hindi (Hinglish) vocabulary
_HINGLISH_STRONG: dict[str, float] = {
    "kya": 3.0,
    "kaise": 3.0,
    "kaisa": 2.8,
    "kaisi": 2.8,
    "kyu": 2.8,
    "kyun": 3.0,
    "kyon": 3.0,
    "kyunki": 3.0,
    "kahan": 2.8,
    "kaha": 2.2,
    "kab": 2.5,
    "kaun": 2.8,
    "kitna": 2.8,
    "kitne": 2.8,
    "kitni": 2.8,
    "kisko": 2.8,
    "kiska": 2.8,
    "kiske": 2.8,
    "batao": 3.2,
    "bataiye": 3.2,
    "bataye": 3.0,
    "batana": 2.8,
    "samjhao": 3.2,
    "samjhaiye": 3.2,
    "samjha": 2.5,
    "samjhana": 2.8,
    "samajh": 2.6,
    "sikhao": 3.0,
    "seekhna": 2.8,
    "sikhna": 2.8,
    "hota": 2.8,
    "hoti": 2.8,
    "hote": 2.8,
    "hai": 2.6,
    "hain": 2.8,
    "hoon": 2.8,
    "hun": 2.2,
    "nahi": 2.8,
    "nahin": 3.0,
    "karo": 2.6,
    "karein": 2.8,
    "karen": 2.5,
    "kare": 2.2,
    "karna": 2.6,
    "karni": 2.6,
    "krna": 2.6,
    "sakta": 2.6,
    "sakti": 2.6,
    "sakte": 2.6,
    "chahiye": 3.0,
    "udaharan": 2.8,
    "fark": 2.8,
    "farq": 2.8,
    "antar": 2.5,
    "prakar": 2.8,
    "paribhasha": 3.0,
    "sawal": 2.8,
    "jawab": 2.8,
    "mera": 2.2,
    "meri": 2.2,
    "mere": 2.0,
    "aap": 2.4,
    "aapka": 2.6,
    "aapki": 2.6,
    "tum": 2.2,
    "hum": 2.0,
    "yeh": 2.4,
    "ye": 1.6,
    "woh": 2.4,
    "wo": 1.6,
    "iska": 2.6,
    "iski": 2.6,
    "iske": 2.6,
    "uska": 2.6,
    "uski": 2.6,
    "uske": 2.6,
    "bahut": 2.5,
    "bohot": 2.6,
    "thoda": 2.4,
    "achha": 2.4,
    "accha": 2.4,
    "mein": 2.0,
    "aur": 2.2,
    "lekin": 2.6,
    "matlab": 2.8,
    "agar": 2.5,
    "baar": 1.8,
    "baare": 2.4,
    "bare": 1.2,
    "tarah": 2.4,
    "tarika": 2.6,
    "wala": 2.4,
    "wali": 2.4,
    "wale": 2.4,
    "pehla": 2.6,
    "pehli": 2.6,
    "dusra": 2.6,
    "doosra": 2.6,
    "aasan": 2.6,
    "asaan": 2.6,
    "hinglish": 3.0,
}

_HINGLISH_SOFT: dict[str, float] = {
    "ke": 0.9,
    "ka": 0.9,
    "ki": 0.8,
    "ko": 0.8,
    "pe": 0.8,
    "na": 0.8,
    "tha": 1.2,
    "thi": 1.2,
    "main": 0.7,  # ambiguous with English "main"
    "me": 0.5,    # ambiguous with English "me"
    "par": 0.5,   # ambiguous with English "par"
    "hindi": 1.2,
    "bhasha": 1.0,
}

# Phrase bigrams strongly indicative of Tenglish / Hinglish
_TENGLISH_PHRASES = (
    "ante enti",
    "ante emiti",
    "ela cheyali",
    "ela cheyyali",
    "ela pani",
    "gurinchi cheppu",
    "gurinchi cheppandi",
    "gurunchi cheppu",
    "telugu lo",
    "telugu loo",
    "naaku artham",
    "naku artham",
    "okka example",
    "oka udaharana",
    "kuda cheppu",
    "difference enti",
    "types enti",
    "use enti",
    "meaning enti",
    "example ivvu",
    "example cheppu",
    "step by step cheppu",
    "simple ga cheppu",
    "easy ga cheppu",
)

_HINGLISH_PHRASES = (
    "kya hai",
    "kya hota",
    "kya hoti",
    "kya hote",
    "kaise kaam",
    "kaise kare",
    "kaise karte",
    "kaise hota",
    "kaise banaye",
    "batao na",
    "samjhao na",
    "hindi mein",
    "hindi me",
    "ke baare mein",
    "ke bare mein",
    "ke baare me",
    "ke bare me",
    "ke prakar",
    "ke beech",
    "ka matlab",
    "ki paribhasha",
    "fark kya",
    "antar kya",
    "simple mein",
    "aasan bhasha",
    "ek example",
    "udaharan do",
    "udaharan ke saath",
    "mujhe samjhao",
    "mujhe batao",
)

_TOKEN_RE = re.compile(r"[a-zA-Z]+")


@dataclass(frozen=True)
class LanguageDetectionResult:
    """Detailed result of analyzing a student's question language."""

    detected_language: str       # "en" | "te" | "hi"
    response_language: str       # Final language the tutor must answer in
    script: str                  # "latin" | "telugu" | "devanagari" | "mixed"
    is_romanized: bool           # True for Tenglish / Hinglish written in Latin script
    is_mixed: bool               # True when two languages/scripts are meaningfully mixed
    explicit_override: str | None
    confidence: float
    reason: str

    def to_dict(self) -> dict[str, object]:
        return {
            "detected_language": self.detected_language,
            "detected_language_name": LANGUAGE_NAMES.get(self.detected_language, "English"),
            "response_language": self.response_language,
            "response_language_name": LANGUAGE_NAMES.get(self.response_language, "English"),
            "script": self.script,
            "is_romanized": self.is_romanized,
            "is_mixed": self.is_mixed,
            "explicit_override": self.explicit_override,
            "confidence": round(self.confidence, 2),
            "reason": self.reason,
        }


def _find_explicit_override(text: str) -> str | None:
    """Detect if the student explicitly asked for a specific reply language."""
    for lang_code, pattern in _OVERRIDE_PATTERNS:
        if pattern.search(text):
            return lang_code
    return None


def _count_scripts(text: str) -> dict[str, int]:
    """Return character counts across supported Indian & Latin Unicode scripts."""
    counts = {"te": 0, "hi": 0, "ta": 0, "kn": 0, "ml": 0, "bn": 0, "en": 0}
    for ch in text:
        code = ord(ch)
        if 0x0C00 <= code <= 0x0C7F:
            counts["te"] += 1
        elif 0x0900 <= code <= 0x097F:
            counts["hi"] += 1
        elif 0x0B80 <= code <= 0x0BFF:
            counts["ta"] += 1
        elif 0x0C80 <= code <= 0x0CFF:
            counts["kn"] += 1
        elif 0x0D00 <= code <= 0x0D7F:
            counts["ml"] += 1
        elif 0x0980 <= code <= 0x09FF:
            counts["bn"] += 1
        elif ("a" <= ch <= "z") or ("A" <= ch <= "Z"):
            counts["en"] += 1
    return counts


_MARATHI_MARKERS = re.compile(r"(?:आहे|नाही|काय|कसे|सांगा|मराठी|माझ्या|तुम्ही|आणि|साठी|मध्ये|किंवा|ळ)")
_SUPPORTED_CODES = {"auto", "en", "te", "hi", "ta", "kn", "ml", "bn", "mr"}


def _score_romanized(text_lower: str, tokens: list[str]) -> tuple[float, float, int, int]:
    """Score Romanized Telugu (Tenglish) and Hindi (Hinglish).

    Returns (te_score, hi_score, te_strong_hits, hi_strong_hits).
    """
    te_score = 0.0
    hi_score = 0.0
    te_strong_hits = 0
    hi_strong_hits = 0

    for tok in tokens:
        if tok in _TENGLISH_STRONG:
            te_score += _TENGLISH_STRONG[tok]
            te_strong_hits += 1
        elif tok in _TENGLISH_SOFT:
            te_score += _TENGLISH_SOFT[tok]

        if tok in _HINGLISH_STRONG:
            hi_score += _HINGLISH_STRONG[tok]
            hi_strong_hits += 1
        elif tok in _HINGLISH_SOFT:
            hi_score += _HINGLISH_SOFT[tok]

    for phrase in _TENGLISH_PHRASES:
        if phrase in text_lower:
            te_score += 4.5
            te_strong_hits += 1

    for phrase in _HINGLISH_PHRASES:
        if phrase in text_lower:
            hi_score += 4.5
            hi_strong_hits += 1

    return te_score, hi_score, te_strong_hits, hi_strong_hits


def detect_language(
    text: str,
    preferred_response_language: str = "auto",
) -> LanguageDetectionResult:
    """Detect the student's question language and resolve the tutor's reply language.

    Priority for `response_language`:
    1. Explicit instruction inside the student's message (e.g., "in Telugu", "hindi mein batao")
    2. Manual `preferred_response_language` selector (if user selected `en`, `te`, or `hi` explicitly)
    3. Automatically detected question language (`detected_language`)

    Note: UI interface language is NEVER passed here so it can never confuse detection.
    """
    cleaned = (text or "").strip()
    pref = (preferred_response_language or "auto").strip().lower()
    if pref not in _SUPPORTED_CODES:
        pref = "auto"

    if not cleaned:
        fallback = pref if pref != "auto" else "en"
        return LanguageDetectionResult(
            detected_language=fallback,
            response_language=fallback,
            script="latin",
            is_romanized=False,
            is_mixed=False,
            explicit_override=None,
            confidence=0.0,
            reason="Empty message",
        )

    explicit_override = _find_explicit_override(cleaned)
    counts = _count_scripts(cleaned)
    te_chars = counts["te"]
    hi_chars = counts["hi"]
    en_chars = counts["en"]
    total_alpha = sum(counts.values())

    detected = "en"
    script = "latin"
    is_romanized = False
    is_mixed = False
    confidence = 0.75
    reason = "Defaulted to English (Latin script)"

    # 1. Native Unicode script detection (handles mixed-script technical queries!)
    indic_scores = {k: counts[k] for k in ("te", "hi", "ta", "kn", "ml", "bn")}
    top_indic, top_count = max(indic_scores.items(), key=lambda kv: kv[1])
    if total_alpha > 0 and top_count > 0:
        top_ratio = top_count / total_alpha
        en_ratio = en_chars / total_alpha
        if top_count >= 2 or top_ratio >= 0.12:
            if top_indic == "hi" and _MARATHI_MARKERS.search(cleaned):
                detected = "mr"
                script_name = "devanagari"
                label = "Marathi (Devanagari)"
            else:
                detected = top_indic
                script_name = {
                    "te": "telugu",
                    "hi": "devanagari",
                    "ta": "tamil",
                    "kn": "kannada",
                    "ml": "malayalam",
                    "bn": "bengali",
                }[top_indic]
                label = LANGUAGE_NAMES[detected]
            is_mixed = en_ratio >= 0.15
            script = "mixed" if is_mixed else script_name
            confidence = min(0.99, 0.78 + top_ratio * 0.22)
            reason = (
                f"Mixed {label} script + English technical terms"
                if is_mixed
                else f"{label} Unicode script detected"
            )

    # 2. Romanized Telugu (Tenglish) & Hindi (Hinglish) detection
    if script == "latin" or (te_chars < 2 and hi_chars < 2):
        text_lower = cleaned.lower()
        tokens = _TOKEN_RE.findall(text_lower)
        te_score, hi_score, te_hits, hi_hits = _score_romanized(text_lower, tokens)

        # Thresholds prevent single ambiguous English words from flipping detection.
        # One strong marker + score >= 2.8 (e.g., "recursion enti", "ML kya hai") or >= 2 strong hits
        te_qualifies = te_score >= 2.8 and te_hits >= 1
        hi_qualifies = hi_score >= 2.8 and hi_hits >= 1

        if te_qualifies or hi_qualifies:
            if te_score > hi_score:
                detected = "te"
                is_romanized = True
                token_count = max(1, len(tokens))
                is_mixed = token_count > te_hits
                script = "mixed" if is_mixed else "latin"
                confidence = min(0.95, 0.60 + (te_score / (te_score + 6.0)) * 0.35)
                reason = "Romanized Telugu (Tenglish) detected"
            elif hi_score > te_score:
                detected = "hi"
                is_romanized = True
                token_count = max(1, len(tokens))
                is_mixed = token_count > hi_hits
                script = "mixed" if is_mixed else "latin"
                confidence = min(0.95, 0.60 + (hi_score / (hi_score + 6.0)) * 0.35)
                reason = "Romanized Hindi (Hinglish) detected"
            else:
                # Rare tie — prefer explicit override or manual selection
                if explicit_override in {"te", "hi"}:
                    detected = explicit_override
                    is_romanized = True
                    reason = "Ambiguous Romanized query resolved by explicit language request"
                elif pref in {"te", "hi"}:
                    detected = pref
                    is_romanized = True
                    reason = "Ambiguous Romanized query resolved by selected reply language"
        else:
            # Pure English (or too short to be sure)
            if len(tokens) >= 2:
                confidence = 0.88
                reason = "English text detected"
            else:
                confidence = 0.55
                reason = "Short Latin query (treated as English)"

    # 3. Resolve final reply language (strict priority order)
    if explicit_override is not None:
        response_language = explicit_override
    elif pref != "auto":
        response_language = pref
    else:
        response_language = detected

    return LanguageDetectionResult(
        detected_language=detected,
        response_language=response_language,
        script=script,
        is_romanized=is_romanized,
        is_mixed=is_mixed,
        explicit_override=explicit_override,
        confidence=confidence,
        reason=reason,
    )
