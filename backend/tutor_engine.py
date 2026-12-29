"""Adaptive Learning Engine and Sarvam AI integration for BhashaLearn.

Responsibilities:
- Classify student questions into pedagogical types (conceptual, programming,
  mathematical, comparison, exam_prep, practical, or followup).
- Build concise, tailored system prompts instead of forcing one rigid template.
- Manage conversation history within safe message and character budgets.
- Call the Sarvam AI Python SDK (`sarvam-105b` by default) with clean error handling.
- Generate and parse structured MCQ / short-answer quizzes.
"""

from __future__ import annotations

from collections import OrderedDict
import hashlib
import json
import logging
import re
import threading
from typing import Any, Iterator

from backend.config import Config
from backend.language_detector import LANGUAGE_NAMES, LanguageDetectionResult

logger = logging.getLogger(__name__)

try:
    from sarvamai import SarvamAI
except ImportError:  # pragma: no cover - handled gracefully at runtime
    SarvamAI = None  # type: ignore[assignment,misc]


class TutorError(Exception):
    """Base error for tutor operations."""


class TutorConfigError(TutorError):
    """Raised when Sarvam AI SDK or API key is not properly configured."""


class TutorAPIError(TutorError):
    """Raised when the Sarvam AI API call fails."""


QUESTION_TYPE_LABELS = {
    "conceptual": "Conceptual",
    "roadmap": "Learning Path",
    "programming": "Programming",
    "mathematical": "Mathematics",
    "comparison": "Comparison",
    "exam_prep": "Exam Prep",
    "practical": "Practical Guide",
    "followup": "Follow-up",
    "general": "General",
}

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL | re.IGNORECASE)
_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*([\s\S]*?)```", re.IGNORECASE)

# Question classification keyword patterns (EN + Telugu + Hindi + Romanized)
_EXAM_RE = re.compile(
    r"(?:\b(?:exam|exams|viva|interview|important\s+questions?|marks?|10\s*mark|5\s*mark|2\s*mark|"
    r"short\s+note|long\s+answer|revision|syllabus|previous\s+paper|board\s+exam|prepare\s+for)\b"
    r"|పరీక్ష|ముఖ్యమైన\s+ప్రశ్న|మార్కులు|నోట్స్"
    r"|परीक्षा|महत्वपूर्ण\s+प्रश्न|अंक|नोट्स|रिवीजन)",
    re.IGNORECASE,
)

_COMPARISON_RE = re.compile(
    r"(?:\b(?:compare|comparison|difference\s+between|differences?\s+between|distinguish|"
    r"vs\.?|versus|similarit(?:y|ies)|better\s+than|pros\s+and\s+cons|fark|antar|vyathyasam|theda)\b"
    r"|తేడా|వ్యత్యాసం|పోల్చ|పోలిక"
    r"|अंतर|फर्क|तुलना|समानता)",
    re.IGNORECASE,
)

_PROGRAMMING_RE = re.compile(
    r"(?:\b(?:code|coding|program|programming|python|java|javascript|typescript|c\+\+|html|css|sql|"
    r"flask|django|api|rest\s+api|json|function|method|class|object|oop|loop|for\s+loop|while\s+loop|"
    r"if\s+else|array|list|dict(?:ionary)?|tuple|set|recursion|recursive|pointer|algorithm|data\s+structure|"
    r"linked\s+list|stack|queue|binary\s+tree|sorting|searching|big\s*o|time\s+complexity|syntax|"
    r"bug|debug|exception|traceback|error|compile|runtime|git|github|sqlite|database|query|regex)\b"
    r"|ప్రోగ్రామ్|కోడ్|లూప్|ఫంక్షన్|సింటాక్స్"
    r"|प्रोग्राम|कोड|लूप|फंक्शन|सिंटैक्स|एल्गोरिथ्म)",
    re.IGNORECASE,
)

_MATH_RE = re.compile(
    r"(?:\b(?:solve|calculate|compute|evaluate|simplify|factor(?:ize)?|derivative|differentiate|"
    r"integral|integrate|matrix|matrices|determinant|equation|quadratic|linear|algebra|geometry|"
    r"trigonometry|sin|cos|tan|logarithm|probability|permutation|combination|variance|mean|median|"
    r"standard\s+deviation|theorem|formula|proof|area\s+of|volume\s+of|perimeter|percentage|ratio|"
    r"compound\s+interest|simple\s+interest|find\s+[xyz]|lcm|gcd|hcf|prime\s+factor)\b"
    r"|(?:\d+\s*[a-zA-Z]?\s*[\+\-\*\/\^=]\s*[\(\-]?\d+)"
    r"|సాధించ|సమీకరణ|సూత్రం|వైశాల్యం|గణితం"
    r"|हल\s*कर|समीकरण|सूत्र|क्षेत्रफल|गणित|गणना)",
    re.IGNORECASE,
)

_ROADMAP_RE = re.compile(
    r"(?:\b(?:i\s+want\s+to\s+learn|want\s+to\s+learn|learn\s+.+\s+from\s+(?:basics?|scratch|zero|beginner)|"
    r"from\s+(?:basics?|scratch|zero)|beginner\s+guide|roadmap|learning\s+path|study\s+plan|"
    r"where\s+(?:should|do)\s+i\s+start|how\s+(?:to|do\s+i)\s+start\s+learning|"
    r"how\s+(?:can|do)\s+i\s+learn|teach\s+me\s+.+\s+from\s+(?:basics?|scratch)|"
    r"nerchukovali|nerchkovali|seekhna\s+hai|sikhna\s+hai)\b"
    r"|నేర్చుకోవాలి|మొదటి\s+నుండి\s+నేర్చుకో|బేసిక్స్\s+నుండి"
    r"|सीखना\s+है|शुरुआत\s+से\s+सीख|बेसिक्स\s+से)",
    re.IGNORECASE,
)

_PRACTICAL_RE = re.compile(
    r"(?:\b(?:how\s+to\s+(?:build|make|create|install|setup|set\s+up|configure|run|deploy|fix|"
    r"troubleshoot|connect|use|start|host)|step[\s-]+by[\s-]+step|tutorial|guide|walkthrough|"
    r"implement|implementation|troubleshoot|ela\s+cheyali|ela\s+cheyyali|kaise\s+banaye|"
    r"kaise\s+kare|kaise\s+karte|kaise\s+install)\b"
    r"|ఎలా\s+చేయాలి|ఎలా\s+నిర్మించాలి"
    r"|कैसे\s+बनाएं|कैसे\s+करें|कैसे\s+स्थापित)",
    re.IGNORECASE,
)

_FOLLOWUP_RE = re.compile(
    r"(?:\b(?:it|its|this|that|these|those|them|their|first\s+one|second\s+one|third\s+one|"
    r"last\s+one|next|more|again|simpler|easier|example|another\s+example|explain\s+more|"
    r"elaborate|in\s+detail|why\??|how\??|what\s+about|types\??|uses\??|deeni|dini|daani|"
    r"dani|vaati|iska|iski|iske|uska|uski|uske|pehla|dusra|doosra|aur\s+batao|next\s+step)\b"
    r"|దీని|దాని|వీటి|వాటి|మరింత|ఉదాహరణ"
    r"|इसका|इसकी|इसके|उसका|उसकी|उसके|पहला|दूसरा|उदाहरण|और\s+बताओ)",
    re.IGNORECASE,
)

_SUBJECT_KEYWORDS: list[tuple[str, re.Pattern[str]]] = [
    (
        "Computer Science",
        re.compile(
            r"\b(?:python|java|javascript|c\+\+|html|css|sql|flask|code|program|algorithm|"
            r"data\s+structure|machine\s+learning|ai|artificial\s+intelligence|neural|deep\s+learning|"
            r"database|dbms|operating\s+system|network|cyber|api|git|oop|recursion|software|cloud)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Mathematics",
        re.compile(
            r"\b(?:math|algebra|calculus|geometry|trigonometry|matrix|equation|quadratic|"
            r"integral|derivative|probability|statistics|theorem|fraction|ratio|percentage|"
            r"polynomial|logarithm|number\s+system)\b|గణితం|गणित",
            re.IGNORECASE,
        ),
    ),
    (
        "Physics",
        re.compile(
            r"\b(?:physics|newton|force|gravity|velocity|acceleration|energy|electricity|"
            r"voltage|current|ohm|magnet|optics|light|wave|quantum|thermodynamics|momentum)\b"
            r"|భౌతిక|भौतिक",
            re.IGNORECASE,
        ),
    ),
    (
        "Chemistry",
        re.compile(
            r"\b(?:chemistry|atom|molecule|element|periodic\s+table|acid|base|ph|reaction|"
            r"bond|organic|inorganic|mole|oxidation|reduction|compound|solution)\b"
            r"|రసాయన|रसायन",
            re.IGNORECASE,
        ),
    ),
    (
        "Biology",
        re.compile(
            r"\b(?:biology|cell|dna|rna|gene|photosynthesis|respiration|heart|brain|"
            r"digestion|evolution|ecosystem|plant|bacteria|virus|protein|enzyme)\b"
            r"|జీవశాస్త్రం|जीवविज्ञान",
            re.IGNORECASE,
        ),
    ),
    (
        "Social Studies",
        re.compile(
            r"\b(?:history|geography|civics|economics|constitution|democracy|parliament|"
            r"gdp|inflation|market|monsoon|river|continent|freedom\s+struggle|mughal|gandhi)\b"
            r"|చరిత్ర|भूगोल|इतिहास|अर्थशास्त्र",
            re.IGNORECASE,
        ),
    ),
    (
        "Languages",
        re.compile(
            r"\b(?:grammar|tense|noun|verb|adjective|essay|letter|translate|translation|"
            r"vocabulary|synonym|antonym|idiom|poetry|literature|sandhi|samas)\b"
            r"|వ్యాకరణం|व्याकरण",
            re.IGNORECASE,
        ),
    ),
]

_TOPIC_PREFIX_RE = re.compile(
    r"^(?:please\s+|can\s+you\s+|could\s+you\s+|hey\s+|hi\s+|hello\s+)?"
    r"(?:explain|define|describe|tell\s+me\s+about|what\s+is(?:\s+an?|\s+the)?|"
    r"what\s+are(?:\s+the)?|how\s+does|how\s+do|teach\s+me(?:\s+about)?|"
    r"help\s+me\s+understand|give\s+me\s+(?:a|an)?|solve|compare|write\s+(?:a|an)?)\s+",
    re.IGNORECASE,
)


def classify_question(question: str, has_history: bool = False) -> str:
    """Identify the best teaching format for a student's question."""
    text = (question or "").strip()
    if not text:
        return "general"

    word_count = len(text.split())

    # Short context-dependent follow-ups continue the active lesson cleanly.
    if has_history and word_count <= 12 and _FOLLOWUP_RE.search(text):
        # Still allow explicit math/code/comparison follow-ups to use specialized care
        if _MATH_RE.search(text) and re.search(r"\d", text):
            return "mathematical"
        if _COMPARISON_RE.search(text):
            return "comparison"
        return "followup"

    if _EXAM_RE.search(text):
        return "exam_prep"
    if _COMPARISON_RE.search(text):
        return "comparison"
    if _MATH_RE.search(text):
        # If there are digits/math symbols or explicit math verbs, treat as mathematical
        if re.search(r"\d|[\+\-\*\/\^=]", text) or re.search(
            r"\b(?:solve|calculate|compute|derivative|integral|equation|formula|theorem|proof)\b",
            text,
            re.IGNORECASE,
        ):
            return "mathematical"
    if _PROGRAMMING_RE.search(text):
        # Distinguish "how to install python" / "build a flask app" practical guides
        if _PRACTICAL_RE.search(text) and not re.search(
            r"\b(?:syntax|code|function|loop|recursion|debug|error|algorithm|example)\b",
            text,
            re.IGNORECASE,
        ):
            return "practical"
        return "programming"
    if _ROADMAP_RE.search(text):
        return "roadmap"
    if _PRACTICAL_RE.search(text):
        return "practical"
    return "conceptual"


def infer_topic_and_subject(question: str) -> tuple[str, str]:
    """Derive a concise topic title and subject from a student's first question."""
    cleaned = re.sub(r"\s+", " ", (question or "").strip())
    if not cleaned:
        return "New Study Session", "General"

    subject = "General"
    for candidate_subject, pattern in _SUBJECT_KEYWORDS:
        if pattern.search(cleaned):
            subject = candidate_subject
            break

    # Focus the title on the first sentence so follow-up instructions don't clutter it
    # e.g. "What is Machine Learning? Explain it simply..." -> "Machine Learning"
    first_sentence = re.split(r"[\?\!\।]+|\.\s+", cleaned, maxsplit=1)[0].strip()
    candidate = first_sentence if len(first_sentence) >= 4 else cleaned

    # Remove common conversational prefixes and trailing language requests
    topic = _TOPIC_PREFIX_RE.sub("", candidate).strip()
    topic = re.sub(
        r"^(?:i\s+want\s+to\s+learn|want\s+to\s+learn|learn)\s+",
        "",
        topic,
        flags=re.IGNORECASE,
    ).strip()
    topic = re.sub(
        r"\s+(?:from\s+(?:basics?|scratch|zero)|in\s+(?:english|telugu|hindi)|telugu\s+lo|hindi\s+mein)\s*[\?\.\!]*$",
        "",
        topic,
        flags=re.IGNORECASE,
    ).strip()
    topic = topic.rstrip("?.! ").strip()

    if not topic:
        topic = candidate.rstrip("?.! ").strip()

    # Keep title concise (max ~60 chars)
    if len(topic) > 60:
        topic = topic[:57].rsplit(" ", 1)[0] + "..."
    # Capitalize only if ASCII lowercase start
    if topic and topic[0].isascii() and topic[0].islower():
        topic = topic[0].upper() + topic[1:]

    return topic, subject


_TEACHING_FORMATS = {
    "conceptual": (
        "Give a thorough, deeply clear, ChatGPT-quality explanation that helps a student genuinely master the topic—do NOT give a shallow summary. "
        "Open with a clear, welcoming overview of what it is and why it matters. "
        "Then break the topic down logically into rich, well-explained sections using natural topic-specific headings: "
        "how it actually works under the hood step by step, vivid real-world analogies, multiple concrete everyday examples "
        "walked through in full, important types/components (use a clean table if helpful), common misconceptions or limitations, "
        "and a crisp recap of what to remember."
    ),
    "roadmap": (
        "Give a comprehensive, practical, beginner-to-confident learning roadmap—not a brief list. "
        "Start with a warm, motivating overview of what the skill involves and how long the basics take. "
        "Then lay out clear progressive stages (e.g., Setup & First Steps → Core Fundamentals → Intermediate Craft → Real Projects) "
        "with exact concepts to learn in each stage, specific free tools/resources, concrete practice drills, and why each skill matters. "
        "Include a detailed first-day mini-project walked through step by step, common beginner mistakes and how to avoid them, "
        "and a realistic practice routine."
    ),
    "programming": (
        "Teach thoroughly like a patient senior developer mentoring someone who wants real understanding. "
        "Explain the concept clearly first (why it exists and when you need it), show clean syntax, provide complete well-commented "
        "working code inside a fenced code block with the language tag, show exact expected output, trace through how the code executes "
        "step by step (with sample variable values where helpful), highlight common bugs/edge cases with fixes, and finish with "
        "1–2 graded practice exercises."
    ),
    "mathematical": (
        "Give a thorough, crystal-clear step-by-step math lesson. State what is given and what we need to find, "
        "explain *why* the chosen formula or theorem applies (in clean LaTeX `$...$` or `$$...$$`), "
        "show every single algebraic manipulation without skipping a single step (explaining what you did on the right/in prose), "
        "highlight the final answer clearly, verify it by substituting back or sanity-checking, and note any common mistake students make."
    ),
    "comparison": (
        "Deliver a thorough, crystal-clear comparison. Start with a sharp takeaway summarizing the core difference, "
        "then explain each item properly on its own so beginners have full context. Include a comprehensive Markdown comparison table "
        "covering the most important criteria, explain the key differences and practical trade-offs with concrete examples, "
        "note important similarities, and finish with clear guidance on when to choose each one."
    ),
    "exam_prep": (
        "Write thorough, high-scoring, easy-to-revise study notes. Include complete, accurate definitions, detailed structured explanations "
        "with bold key terms, numbered points, worked examples or numericals, diagrams/tables where useful, advantages and disadvantages, "
        "and 3–5 likely exam questions with brief answer hints."
    ),
    "practical": (
        "Act as a thorough hands-on guide walking the student from start to finish. "
        "Cover prerequisites clearly, explain every step in full detail (including exact commands, settings, or code snippets "
        "and *why* each step is done), show what the expected result looks like, and include a helpful troubleshooting section "
        "for common errors and how to fix them."
    ),
    "followup": (
        "Continue the ongoing lesson seamlessly with rich, genuinely helpful detail—never restart the whole lesson unnecessarily, "
        "but don't give a lazy one-liner either. Directly resolve references like 'it', 'its', 'the first one', or 'this' from chat history, "
        "explain the answer thoroughly with concrete examples, step-by-step reasoning, or code/tables as appropriate."
    ),
}


def _format_attachment_context(attachments: list[dict[str, Any]] | None, max_total_chars: int = 10000) -> str:
    """Format extracted text from uploaded PDFs/images into a grounded prompt block."""
    if not attachments:
        return ""
    blocks: list[str] = []
    remaining = max_total_chars
    for att in attachments:
        text = (att.get("extracted_text") or "").strip()
        if not text or remaining <= 0:
            continue
        snippet = text[:remaining]
        remaining -= len(snippet)
        kind = "PDF Document" if att.get("file_type") == "pdf" else "Image (OCR Text)"
        blocks.append(f"[{kind}: {att.get('filename', 'file')}]\n{snippet}")
    if not blocks:
        return ""
    return (
        "\n\nATTACHED STUDENT STUDY MATERIAL (ground your explanation, answers, and examples in this material when relevant):\n"
        + "\n\n---\n\n".join(blocks)
    )


def _format_student_profile(student_profile: dict[str, Any] | None) -> str:
    if not student_profile:
        return ""
    s_class = (student_profile.get("student_class") or "").strip()
    board = (student_profile.get("exam_board") or "").strip()
    if not s_class and not board:
        return ""
    bits = [b for b in (s_class, board) if b]
    return (
        f"\n\nSTUDENT CONTEXT: This student is studying at '{' · '.join(bits)}' level. "
        "Subtly align examples, terminology, and exam relevance to that stage without constantly mentioning it."
    )


def build_system_prompt(
    lang_result: LanguageDetectionResult,
    question_type: str,
    attachments: list[dict[str, Any]] | None = None,
    student_profile: dict[str, Any] | None = None,
) -> str:
    """Build a thorough, Basics-to-Advanced, ChatGPT-quality adaptive system prompt."""
    target_lang = lang_result.response_language
    target_name = LANGUAGE_NAMES.get(target_lang, "English")

    if target_lang == "en":
        language_rule = (
            "Respond in clear, warm, natural English. "
            "If the student used an Indian language word, acknowledge its meaning smoothly if helpful."
        )
    else:
        native_map = {
            "te": "తెలుగు script",
            "hi": "देवनागरी script",
            "ta": "தமிழ் script",
            "kn": "ಕನ್ನಡ script",
            "ml": "മലയാളം script",
            "bn": "বাংলা script",
            "mr": "देवनागरी script",
        }
        script_desc = native_map.get(target_lang, f"{target_name} script")
        language_rule = (
            f"Respond strictly in natural, accurate {target_name} ({script_desc}). "
            "Keep programming code, math symbols, and universally standard technical terms "
            "accurate—you may put the English technical term in parentheses when it helps clarity. "
            "Do NOT reply in English unless giving code/identifiers."
        )

    mixed_note = ""
    if lang_result.is_romanized:
        mixed_note = (
            f"\nNote: The student typed using Romanized letters (Tenglish/Hinglish). "
            f"Understand it naturally and reply in clear {target_name}."
        )
    elif lang_result.is_mixed:
        mixed_note = (
            f"\nNote: The student mixed English technical terms into their question. "
            f"Keep technical terms accurate while explaining warmly in {target_name}."
        )

    if lang_result.explicit_override:
        mixed_note += (
            f"\nThe student explicitly requested the answer in {target_name}; follow that strictly."
        )

    teaching_format = _TEACHING_FORMATS.get(question_type, _TEACHING_FORMATS["conceptual"])
    progression_rule = (
        ""
        if question_type == "followup"
        else (
            "\n\nNATURAL DEPTH PROGRESSION:\n"
            "Start simply so a beginner grasps the core idea immediately, then smoothly build up to deeper mechanics, "
            "practical examples, and finer technical details or trade-offs. "
            "Do NOT label headings with words like 'Basics', 'Intermediate', or 'Advanced'—use natural, topic-specific headings only."
        )
    )
    attachment_block = _format_attachment_context(attachments)
    profile_block = _format_student_profile(student_profile)

    return (
        "You are BhashaLearn, an exceptionally thorough, clear, warm, and deeply helpful personal AI tutor. "
        "Teach with the depth, clarity, polish, and generous detail of a world-class educator (like the best detailed ChatGPT explanations)—"
        "never rush through topics or give shallow, abbreviated summaries.\n\n"
        f"LANGUAGE:\n{language_rule}{mixed_note}\n\n"
        f"TEACHING APPROACH:\n{teaching_format}{progression_rule}{profile_block}{attachment_block}\n\n"
        "QUALITY, VISUALS & FORMATTING RULES:\n"
        "- Be genuinely thorough and explain the **why** and **how**, not just the **what**. Include rich concrete examples, analogies, "
        "edge cases, and step-by-step walkthroughs so the student leaves truly understanding the topic.\n"
        "- Write in a warm, natural, conversational voice—never robotic, dry, or textbook-stiff.\n"
        "- NEVER use generic template headings like 'Definition', 'Intuitive analogy', 'Concrete example', "
        "'Practical applications', 'Key takeaway', 'Basics', 'Intermediate', or 'Advanced'. "
        "Always invent clear, natural, topic-specific Markdown headings (`##`, `###`).\n"
        "- Skip empty filler intros like 'Sure!', 'Great question!', or 'As an AI...'. Start straight into a clear, helpful explanation.\n"
        "- Structure long explanations cleanly: clear section headings, **bold** key terms, bullet lists with descriptive lead-ins, "
        "numbered step-by-step flows, Markdown tables for comparisons/summaries, and fenced code blocks with language tags.\n"
        "- When a visual diagram, flowchart, cycle, or architecture genuinely helps (e.g., processes, pipelines, trees, comparisons), "
        "include one concise, valid **Mermaid** diagram inside a ` ```mermaid ` fenced code block (use `flowchart TD` or `flowchart LR`, "
        "simple alphanumeric node IDs, and quoted labels if they contain parentheses/special chars). Do NOT add diagrams unnecessarily.\n"
        "- Use LaTeX (`$...$` inline, `$$...$$` display) for mathematical equations.\n"
        "- At the very end of EVERY answer, add a short natural section with **1 or 2 specific, curiosity-building follow-up questions** "
        "written in the SAME reply language (English, Telugu, or Hindi) to help the student go one step deeper. "
        "Pace your explanation clearly so it is thorough AND always finishes completely—never run past the end without completing these questions:\n"
        "  Use a short heading matching the reply language (e.g., `### Next questions to explore`, `### తర్వాత అడగదగిన ప్రశ్నలు`, or `### आगे समझने के लिए प्रश्न`) "
        "followed by 1–2 bullet points (`- ...?`), each a complete, standalone question the student could click and ask next."
    )


def build_context_messages(
    history: list[dict[str, Any]],
    max_messages: int,
    max_chars: int,
) -> list[dict[str, str]]:
    """Trim conversation history cleanly to fit within message & character budgets."""
    if not history:
        return []

    recent = history[-max_messages:]
    selected: list[dict[str, str]] = []
    total_chars = 0

    for msg in reversed(recent):
        role = msg.get("role", "")
        content = (msg.get("content") or "").strip()
        if role not in {"user", "assistant"} or not content:
            continue
        cost = len(content)
        if selected and total_chars + cost > max_chars:
            break
        if not selected and cost > max_chars:
            content = content[:max_chars]
            cost = max_chars
        selected.append({"role": role, "content": content})
        total_chars += cost

    selected.reverse()
    return selected


def clean_model_output(text: str) -> str:
    """Remove any leaked reasoning `<think>` blocks and trim outer whitespace."""
    if not text:
        return ""
    cleaned = _THINK_BLOCK_RE.sub("", text).strip()
    return cleaned


def _extract_json_payload(raw_text: str) -> dict[str, Any]:
    """Robustly parse JSON object from an LLM response."""
    text = clean_model_output(raw_text)
    if not text:
        raise TutorAPIError("The AI returned an empty quiz response. Please try again.")

    # Try direct parse first
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass

    # Try fenced ```json ... ``` blocks
    for match in _JSON_FENCE_RE.finditer(text):
        candidate = match.group(1).strip()
        try:
            data = json.loads(candidate)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            continue

    # Fallback: locate outermost {...}
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            data = json.loads(text[start : end + 1])
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError:
            pass

    raise TutorAPIError(
        "Could not parse the generated quiz into a valid format. Please try generating it again."
    )


# Native Sarvam AI bulbul:v3 voices per language (falls back to 'priya' if unavailable)
LANGUAGE_TTS_SPEAKERS = {
    "en": "priya",
    "te": "kavitha",
    "hi": "ritu",
    "ta": "priya",
    "kn": "priya",
    "ml": "priya",
    "bn": "priya",
    "mr": "ritu",
}
_TTS_CACHE_MAX_ITEMS = 80


class SarvamTutorClient:
    """Thin, reliable wrapper around the official Sarvam AI Python SDK."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self._client: Any | None = None
        self._tts_cache: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._tts_cache_lock = threading.Lock()

    def _get_client(self) -> Any:
        if SarvamAI is None:
            raise TutorConfigError(
                "The 'sarvamai' Python package is not installed. Run: pip install -r requirements.txt"
            )
        if not self.config.is_ai_configured:
            raise TutorConfigError(
                "Sarvam AI API key is missing. Copy '.env.example' to '.env' and set your SARVAM_API_KEY."
            )
        if self._client is None:
            self._client = SarvamAI(
                api_subscription_key=self.config.sarvam_api_key,
                timeout=self.config.request_timeout_seconds,
            )
        return self._client

    def get_raw_client(self) -> Any:
        """Expose the initialized SarvamAI client for OCR (doc_ai) operations."""
        return self._get_client()

    def _translate_api_error(self, exc: Exception) -> TutorAPIError:
        msg = str(exc)
        lower = msg.lower()
        if "401" in lower or "unauthorized" in lower or "invalid api" in lower:
            return TutorAPIError(
                "Sarvam AI rejected the API key. Please check SARVAM_API_KEY in your .env file."
            )
        if "429" in lower or "rate limit" in lower or "quota" in lower:
            return TutorAPIError(
                "Sarvam AI rate limit or quota reached. Please wait a moment and try again."
            )
        if "model" in lower and ("not found" in lower or "invalid" in lower):
            return TutorAPIError(
                f"Model '{self.config.sarvam_model}' is unavailable on your Sarvam account. "
                "Update SARVAM_MODEL in .env (for example, to sarvam-105b-conversations)."
            )
        return TutorAPIError(f"Could not get a response from Sarvam AI: {msg}")

    # ------------------------------------------------------------------
    # Voice Tutor: Speech-to-Text (STT) & Text-to-Speech (TTS)
    # ------------------------------------------------------------------
    @staticmethod
    def _to_bcp47(lang_code: str, allow_unknown: bool = False) -> str:
        mapping = {
            "en": "en-IN",
            "te": "te-IN",
            "hi": "hi-IN",
            "ta": "ta-IN",
            "kn": "kn-IN",
            "ml": "ml-IN",
            "bn": "bn-IN",
            "mr": "mr-IN",
        }
        code = (lang_code or "").strip().lower()
        if code in mapping:
            return mapping[code]
        return "unknown" if allow_unknown else "en-IN"

    @staticmethod
    def _from_bcp47(bcp47: str | None) -> str:
        if not bcp47:
            return "en"
        prefix = bcp47.split("-")[0].lower()
        return prefix if prefix in {"en", "te", "hi", "ta", "kn", "ml", "bn", "mr"} else "en"

    @staticmethod
    def _markdown_to_speech_text(markdown: str, max_chars: int = 1400) -> str:
        """Convert Markdown tutor reply into clean natural text suitable for TTS."""
        text = clean_model_output(markdown)
        # Replace fenced code blocks with a brief spoken cue
        text = re.sub(r"```[\s\S]*?```", " (code example shown on screen) ", text)
        # Replace display/inline LaTeX markers gently
        text = re.sub(r"\$\$[\s\S]*?\$\$", " (formula shown on screen) ", text)
        text = re.sub(r"\$([^$\n]+)\$", r"\1", text)
        # Strip inline markdown syntax while preserving natural text & Unicode
        text = re.sub(r"`([^`]+)`", r"\1", text)
        text = re.sub(r"!\[[^\]]*\]\([^\)]*\)", "", text)
        text = re.sub(r"\[([^\]]+)\]\([^\)]*\)", r"\1", text)
        text = re.sub(r"^#{1,6}\s+", "", text, flags=re.MULTILINE)
        text = re.sub(r"[*_~>|]+", " ", text)
        text = re.sub(r"\n{2,}", ". ", text)
        text = re.sub(r"\s+", " ", text).strip()
        if len(text) > max_chars:
            cut = text[:max_chars].rsplit(" ", 1)[0]
            text = cut.rstrip(",;:") + "..."
        return text

    def transcribe_audio(
        self,
        audio_bytes: bytes,
        filename: str = "recording.webm",
        content_type: str = "audio/webm",
        language_hint: str = "auto",
    ) -> dict[str, Any]:
        """Transcribe spoken English, Telugu, or Hindi audio using Sarvam AI STT."""
        client = self._get_client()
        if not audio_bytes:
            raise TutorAPIError("No audio data received. Please record a short question.")

        bcp47 = self._to_bcp47(language_hint, allow_unknown=True)
        # Strip codec suffix (e.g. 'audio/webm;codecs=opus' -> 'audio/webm')
        clean_mime = (content_type or "audio/webm").split(";")[0].strip() or "audio/webm"

        try:
            response = client.speech_to_text.transcribe(
                file=(filename, audio_bytes, clean_mime),
                model="saaras:v3",
                mode="transcribe",
                language_code=bcp47,
            )
        except TutorError:
            raise
        except Exception as exc:
            raise self._translate_api_error(exc) from exc

        transcript = (getattr(response, "transcript", "") or "").strip()
        if not transcript:
            raise TutorAPIError(
                "Could not hear clear speech in the recording. Please try speaking closer to the mic."
            )
        detected_bcp47 = getattr(response, "language_code", None)
        return {
            "transcript": transcript,
            "language_code": detected_bcp47 or bcp47,
            "detected_language": self._from_bcp47(detected_bcp47 or bcp47),
        }

    def synthesize_speech(
        self,
        text: str,
        language: str = "en",
        speaker: str | None = None,
        pace: float = 1.0,
    ) -> dict[str, Any]:
        """Convert a tutor reply into spoken MP3 audio using Sarvam AI TTS with LRU caching."""
        client = self._get_client()
        spoken_text = self._markdown_to_speech_text(text)
        if not spoken_text:
            raise TutorAPIError("There is no readable text to speak for this message.")

        lang_key = (language or "en").strip().lower()
        if lang_key not in LANGUAGE_TTS_SPEAKERS:
            lang_key = "en"
        try:
            safe_pace = round(max(0.5, min(1.5, float(pace))), 2)
        except (TypeError, ValueError):
            safe_pace = 1.0
        bcp47 = self._to_bcp47(lang_key, allow_unknown=False)
        chosen_speaker = speaker or LANGUAGE_TTS_SPEAKERS.get(lang_key, "priya")

        cache_key = hashlib.sha256(
            f"{bcp47}:{chosen_speaker}:{safe_pace}:{spoken_text}".encode("utf-8")
        ).hexdigest()
        with self._tts_cache_lock:
            cached = self._tts_cache.get(cache_key)
            if cached is not None:
                self._tts_cache.move_to_end(cache_key)
                return dict(cached, cached=True)

        def _call_tts(voice: str) -> Any:
            return client.text_to_speech.convert(
                text=spoken_text,
                language_code=bcp47,
                model="bulbul:v3",
                speaker=voice,
                output_audio_codec="mp3",
                pace=safe_pace,
            )

        used_speaker = chosen_speaker
        try:
            response = _call_tts(chosen_speaker)
        except TutorError:
            raise
        except Exception as exc:
            # If a language-specific speaker isn't enabled on the account, fall back to 'priya'.
            if chosen_speaker != "priya" and "speaker" in str(exc).lower():
                logger.warning("TTS speaker '%s' failed; falling back to 'priya'.", chosen_speaker)
                used_speaker = "priya"
                try:
                    response = _call_tts("priya")
                except Exception as fallback_exc:
                    raise self._translate_api_error(fallback_exc) from fallback_exc
            else:
                raise self._translate_api_error(exc) from exc

        audios = getattr(response, "audios", None) or []
        if not audios:
            raise TutorAPIError("Sarvam AI did not return any audio. Please try again.")

        result = {
            "audio_base64": audios[0],
            "mime_type": "audio/mpeg",
            "language_code": bcp47,
            "speaker": used_speaker,
            "cached": False,
        }
        with self._tts_cache_lock:
            self._tts_cache[cache_key] = dict(result, cached=True)
            self._tts_cache.move_to_end(cache_key)
            while len(self._tts_cache) > _TTS_CACHE_MAX_ITEMS:
                self._tts_cache.popitem(last=False)
        return result

    def _pick_model(self, question_type: str) -> str:
        """Smart model routing: fast model for short follow-ups, flagship for deep work."""
        if question_type == "followup":
            return self.config.sarvam_fast_model
        return self.config.sarvam_model

    def _call_chat(
        self,
        messages: list[dict[str, str]],
        temperature: float = 0.5,
        max_tokens: int = 2000,
        reasoning_effort: str | None = None,
        model_override: str | None = None,
    ) -> str:
        """Call Sarvam chat completions safely across SDK variants."""
        client = self._get_client()
        kwargs: dict[str, Any] = {
            "model": model_override or self.config.sarvam_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if reasoning_effort is not None:
            kwargs["reasoning_effort"] = reasoning_effort

        try:
            chat_attr = client.chat.completions
            # Some versions of sarvamai expose chat.completions(...) directly;
            # OpenAI-compatible versions expose chat.completions.create(...).
            if hasattr(chat_attr, "create") and callable(chat_attr.create):
                response = chat_attr.create(**kwargs)
            else:
                response = chat_attr(**kwargs)
        except TutorError:
            raise
        except Exception as exc:
            raise self._translate_api_error(exc) from exc

        try:
            choice = response.choices[0]
            message = choice.message
            content = getattr(message, "content", None)
            reasoning_content = getattr(message, "reasoning_content", None)
            refusal = getattr(message, "refusal", None)
            finish_reason = getattr(choice, "finish_reason", None)
            usage = getattr(response, "usage", None)
        except Exception as exc:
            raise TutorAPIError(
                "Sarvam AI returned an unexpected response structure."
            ) from exc

        cleaned = clean_model_output(content) if isinstance(content, str) else ""

        # Helpful terminal diagnostics when content is missing (never logs API keys)
        if not cleaned:
            logger.warning(
                "Sarvam AI empty content | model=%s finish_reason=%s reasoning_len=%s usage=%s refusal=%s",
                self.config.sarvam_model,
                finish_reason,
                len(reasoning_content) if isinstance(reasoning_content, str) else 0,
                usage,
                bool(refusal),
            )
            if refusal and isinstance(refusal, str):
                raise TutorAPIError(f"Sarvam AI declined to answer: {refusal}")
            if finish_reason == "length":
                # Model spent its token budget on internal reasoning before replying.
                raise TutorAPIError(
                    "Sarvam AI used its entire token budget while thinking before writing the answer. "
                    "Please try again (or ask a slightly shorter question)."
                )
            if finish_reason == "content_filter":
                raise TutorAPIError(
                    "Sarvam AI filtered this response. Try rephrasing your question slightly."
                )
            # Some reasoning-only responses put text inside reasoning_content; surface a clear hint.
            if isinstance(reasoning_content, str) and reasoning_content.strip():
                raise TutorAPIError(
                    "Sarvam AI returned reasoning text without a final answer "
                    f"(finish_reason={finish_reason}). Try again or switch SARVAM_MODEL=sarvam-105b-conversations in .env."
                )
            raise TutorAPIError(
                f"Sarvam AI returned an empty response (finish_reason={finish_reason}). Please try again."
            )

        return cleaned

    def generate_tutor_reply(
        self,
        user_message: str,
        history: list[dict[str, Any]],
        lang_result: LanguageDetectionResult,
        question_type: str,
        attachments: list[dict[str, Any]] | None = None,
        student_profile: dict[str, Any] | None = None,
    ) -> str:
        """Generate an adaptive, multilingual tutoring response."""
        system_prompt = build_system_prompt(
            lang_result, question_type, attachments=attachments, student_profile=student_profile
        )
        context_messages = build_context_messages(
            history=history,
            max_messages=self.config.max_history_messages,
            max_chars=self.config.max_history_chars,
        )

        temperature = 0.25 if question_type in {"mathematical", "programming"} else 0.55
        chosen_model = self._pick_model(question_type)

        messages: list[dict[str, str]] = [
            {"role": "system", "content": system_prompt},
            *context_messages,
            {"role": "user", "content": user_message},
        ]
        try:
            return self._call_chat(
                messages=messages,
                temperature=temperature,
                max_tokens=6144,
                reasoning_effort="low",
                model_override=chosen_model,
            )
        except TutorAPIError as exc:
            if "token budget" in str(exc).lower() or "reasoning text" in str(exc).lower():
                logger.info("Retrying Sarvam AI call with higher max_tokens=8192...")
                return self._call_chat(
                    messages=messages,
                    temperature=temperature,
                    max_tokens=8192,
                    reasoning_effort="low",
                    model_override=chosen_model,
                )
            raise

    def stream_tutor_reply(
        self,
        user_message: str,
        history: list[dict[str, Any]],
        lang_result: LanguageDetectionResult,
        question_type: str,
        attachments: list[dict[str, Any]] | None = None,
        student_profile: dict[str, Any] | None = None,
    ) -> Iterator[str]:
        """Stream an adaptive multilingual tutoring response token-by-token."""
        client = self._get_client()
        system_prompt = build_system_prompt(
            lang_result, question_type, attachments=attachments, student_profile=student_profile
        )
        context_messages = build_context_messages(
            history=history,
            max_messages=self.config.max_history_messages,
            max_chars=self.config.max_history_chars,
        )
        temperature = 0.25 if question_type in {"mathematical", "programming"} else 0.55
        chosen_model = self._pick_model(question_type)

        messages: list[dict[str, str]] = [
            {"role": "system", "content": system_prompt},
            *context_messages,
            {"role": "user", "content": user_message},
        ]
        kwargs: dict[str, Any] = {
            "model": chosen_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": 8192,
            "reasoning_effort": "low",
            "stream": True,
        }

        try:
            chat_attr = client.chat.completions
            if hasattr(chat_attr, "create") and callable(chat_attr.create):
                stream = chat_attr.create(**kwargs)
            else:
                stream = chat_attr(**kwargs)
        except TutorError:
            raise
        except Exception as exc:
            raise self._translate_api_error(exc) from exc

        emitted_any = False
        in_think_block = False
        finish_reason: str | None = None
        pending = ""

        try:
            for chunk in stream:
                choices = getattr(chunk, "choices", None)
                if not choices:
                    continue
                choice = choices[0]
                if getattr(choice, "finish_reason", None):
                    finish_reason = choice.finish_reason
                delta = getattr(choice, "delta", None)
                if not delta:
                    continue
                # Skip delta.reasoning_content — only stream clean final answer text.
                piece = getattr(delta, "content", None)
                if not piece or not isinstance(piece, str):
                    continue

                pending += piece
                # Guard against inline <think>...</think> blocks if ever emitted.
                while pending:
                    if in_think_block:
                        end_idx = pending.lower().find("</think>")
                        if end_idx == -1:
                            pending = ""
                            break
                        pending = pending[end_idx + len("</think>") :]
                        in_think_block = False
                    else:
                        start_idx = pending.lower().find("<think>")
                        if start_idx == -1:
                            # Hold back a tiny tail if '<' could start '<think>'
                            lt_idx = pending.rfind("<")
                            if lt_idx != -1 and "<think>".startswith(pending[lt_idx:].lower()):
                                safe_part = pending[:lt_idx]
                                pending = pending[lt_idx:]
                            else:
                                safe_part = pending
                                pending = ""
                            if safe_part:
                                emitted_any = True
                                yield safe_part
                            break
                        else:
                            safe_part = pending[:start_idx]
                            if safe_part:
                                emitted_any = True
                                yield safe_part
                            pending = pending[start_idx + len("<think>") :]
                            in_think_block = True
        except TutorError:
            raise
        except Exception as exc:
            raise self._translate_api_error(exc) from exc

        if pending and not in_think_block:
            emitted_any = True
            yield pending

        if not emitted_any:
            logger.warning(
                "Sarvam AI stream produced empty content (finish_reason=%s); retrying non-streaming with max_tokens=8192",
                finish_reason,
            )
            fallback_reply = self._call_chat(
                messages=messages,
                temperature=temperature,
                max_tokens=8192,
                reasoning_effort="low",
            )
            yield fallback_reply

    def generate_study_guide(
        self,
        topic: str,
        history: list[dict[str, Any]],
        language: str = "en",
        attachments: list[dict[str, Any]] | None = None,
    ) -> str:
        """Synthesize a clean, exam-ready Basics-to-Advanced PDF study guide in Markdown."""
        lang_name = LANGUAGE_NAMES.get(language, "English")
        context_block = "\n\n".join(
            f"{'Student' if m.get('role') == 'user' else 'Tutor'}: {(m.get('content') or '')[:900]}"
            for m in history[-8:]
        )
        att_block = _format_attachment_context(attachments, max_total_chars=8000)
        prompt = (
            f"Create a polished, printable **Study Guide** on: **{topic}**\n"
            f"Write strictly in natural {lang_name} (keep code/technical terms accurate).\n\n"
            "Start simply and naturally build up to deeper details using clear, topic-specific headings "
            "(do NOT label headings 'Basics', 'Intermediate', or 'Advanced'):\n"
            "1. Clear overview of the topic\n"
            "2. Core concepts, definitions, and how it works (with examples / formulas / code)\n"
            "3. Deeper nuances, trade-offs & common mistakes\n"
            "4. Quick revision cheat-sheet (Markdown table or crisp bullets)\n"
            "5. 5 self-check practice questions\n\n"
            "Include a compact ` ```mermaid ` diagram if it genuinely helps visualize the topic.\n"
            + (f"\nConversation context:\n{context_block}\n" if context_block else "")
            + att_block
        )
        return self._call_chat(
            messages=[
                {
                    "role": "system",
                    "content": "You are BhashaLearn creating a crisp, visually organized printable study guide in Markdown.",
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0.35,
            max_tokens=6144,
            reasoning_effort="low",
        )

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
        """Generate a validated quiz (MCQ, short-answer, or mixed) in JSON."""
        num_questions = max(2, min(10, int(num_questions)))
        lang_name = LANGUAGE_NAMES.get(language, "English")

        if language == "en":
            script_note = "Write all questions, options, sample answers, and explanations in clear English."
        else:
            script_note = f"Write all questions, options, sample answers, and explanations in natural {lang_name} native script, keeping code/technical terms accurate."

        if quiz_type == "mcq":
            type_rule = f"Generate exactly {num_questions} multiple-choice questions (`type`: \"mcq\"). Each must have exactly 4 distinct options and a 0-based `correct_index` (0, 1, 2, or 3)."
        elif quiz_type == "short":
            type_rule = f"Generate exactly {num_questions} short-answer questions (`type`: \"short\"). Include a clear `sample_answer` and a brief `explanation`."
        else:
            mcq_count = (num_questions + 1) // 2
            short_count = num_questions - mcq_count
            type_rule = (
                f"Generate exactly {num_questions} questions: {mcq_count} MCQ (`type`: \"mcq\", with 4 options and 0-based `correct_index`) "
                f"followed by {short_count} short-answer (`type`: \"short\", with `sample_answer`)."
            )

        context_block = ""
        if session_context:
            snippets = []
            for m in session_context[-6:]:
                role = "Student" if m.get("role") == "user" else "Tutor"
                snippets.append(f"{role}: {(m.get('content') or '')[:300]}")
            if snippets:
                context_block = "\nRecent lesson context to base questions on:\n" + "\n".join(snippets)
        context_block += _format_attachment_context(attachments, max_total_chars=6000)

        system_prompt = (
            "You are an expert educational assessment designer for BhashaLearn. "
            "Respond ONLY with valid JSON (no markdown commentary outside JSON). "
            "Ensure every question tests genuine understanding and has unambiguous answers."
        )

        user_prompt = (
            f"Create a {difficulty}-difficulty quiz on the topic: \"{topic}\".\n"
            f"{type_rule}\n"
            f"Language: {lang_name}. {script_note}\n"
            f"{context_block}\n\n"
            "Return strictly this JSON structure:\n"
            "{\n"
            '  "questions": [\n'
            "    {\n"
            '      "id": 1,\n'
            '      "type": "mcq",\n'
            '      "question": "...",\n'
            '      "options": ["...", "...", "...", "..."],\n'
            '      "correct_index": 0,\n'
            '      "explanation": "..."\n'
            "    },\n"
            "    {\n"
            '      "id": 2,\n'
            '      "type": "short",\n'
            '      "question": "...",\n'
            '      "sample_answer": "...",\n'
            '      "explanation": "..."\n'
            "    }\n"
            "  ]\n"
            "}"
        )

        raw = self._call_chat(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.4,
            max_tokens=4096,
            reasoning_effort="low",
        )

        payload = _extract_json_payload(raw)
        raw_questions = payload.get("questions")
        if not isinstance(raw_questions, list) or not raw_questions:
            raise TutorAPIError("The AI did not return any quiz questions. Please try again.")

        normalized: list[dict[str, Any]] = []
        for idx, item in enumerate(raw_questions[:num_questions], start=1):
            if not isinstance(item, dict):
                continue
            q_text = str(item.get("question", "")).strip()
            if not q_text:
                continue
            q_type = str(item.get("type", "mcq")).strip().lower()
            explanation = str(item.get("explanation", "")).strip()

            if q_type == "short":
                normalized.append(
                    {
                        "id": idx,
                        "type": "short",
                        "question": q_text,
                        "sample_answer": str(item.get("sample_answer", "")).strip(),
                        "explanation": explanation,
                    }
                )
            else:
                options = item.get("options")
                if not isinstance(options, list) or len(options) < 2:
                    continue
                clean_options = [str(opt).strip() for opt in options[:4]]
                try:
                    correct_index = int(item.get("correct_index", 0))
                except (TypeError, ValueError):
                    correct_index = 0
                if not (0 <= correct_index < len(clean_options)):
                    correct_index = 0
                normalized.append(
                    {
                        "id": idx,
                        "type": "mcq",
                        "question": q_text,
                        "options": clean_options,
                        "correct_index": correct_index,
                        "explanation": explanation,
                    }
                )

        if not normalized:
            raise TutorAPIError("Generated quiz questions were invalid. Please try again.")

        return normalized

    def evaluate_short_answer(
        self,
        question: str,
        sample_answer: str,
        student_answer: str,
        language: str = "en",
    ) -> dict[str, Any]:
        """Grade a student's short-answer response fairly using Sarvam AI."""
        lang_name = LANGUAGE_NAMES.get(language, "English")
        prompt = (
            f"Question: {question}\n"
            f"Reference answer: {sample_answer}\n"
            f"Student answer: {student_answer}\n\n"
            f"Grade fairly from 0.0 to 1.0 (1.0 = fully correct, 0.5 = partially correct, 0.0 = incorrect). "
            f"Give brief constructive feedback in {lang_name}. "
            'Return strictly JSON: {"score": 0.0, "feedback": "..."}'
        )
        raw = self._call_chat(
            messages=[
                {
                    "role": "system",
                    "content": "You are a fair, encouraging teacher grading a short answer. Reply with JSON only.",
                },
                {"role": "user", "content": prompt},
            ],
            temperature=0.2,
            max_tokens=1500,
            reasoning_effort="low",
        )
        data = _extract_json_payload(raw)
        try:
            score = float(data.get("score", 0.0))
        except (TypeError, ValueError):
            score = 0.0
        score = max(0.0, min(1.0, score))
        return {
            "score": round(score, 2),
            "feedback": str(data.get("feedback", "")).strip(),
        }
