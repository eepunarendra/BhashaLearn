# BhashaLearn — Final Submission Guide

> **Tagline:** Learn Anything in Your Own Language.  
> **Live App:** https://bhashalearn-fc48.onrender.com  
> **GitHub Repository:** https://github.com/eepunarendra/BhashaLearn  
> **Track:** Learn a New Skill  

---

## 1. Elevator Pitch

Millions of students across India understand concepts far better in their native language, yet most AI learning tools assume fluent English. **BhashaLearn** is a personal multilingual AI tutor powered by **four Sarvam AI products** (`Sarvam 105B`, `Saaras v3`, `Bulbul v3`, and `Document AI / Sarvam Vision OCR`) that teaches thoroughly and interactively in **English**, **Telugu (తెలుగు)**, and **Hindi (हिन्दी)** — including mixed-script and Romanized questions (**Tenglish** and **Hinglish**).

Unlike a basic chatbot, BhashaLearn detects the student's language and question type, streams detailed ChatGPT-quality lessons in real time, supports voice questions and spoken explanations, reads uploaded PDFs and textbook photos via OCR, draws vector diagrams, generates graded quizzes and revision flashcards, exports printable PDF study guides, and tracks **real** learning progress in SQLite.

---

## 2. System Architecture

```mermaid
flowchart LR
    U["Student Browser / PWA\n(HTML5 / CSS3 / JS)"]
    U -->|"POST /api/chat/stream (SSE)"| API["Flask REST & SSE API\n(app.py)"]
    U -->|"POST /api/voice/stt & tts"| API
    U -->|"POST /api/attachments/upload"| API
    U -->|"GET/POST /api/quizzes, /api/flashcards, /api/share"| API

    API --> LD["Hybrid Language Detector\n(Unicode + Tenglish/Hinglish + Override)"]
    API --> AE["Adaptive Learning Engine\n(Classifier + Natural Depth Prompts)"]
    API --> DOC["Document Service\n(pypdf + Sarvam Vision OCR fallback)"]
    API --> DB["SQLite Database\n(Sessions, Attachments, Quizzes, Flashcards, Quotas)"]

    AE --> LLM["Sarvam AI LLM\n(sarvam-105b streaming)"]
    API --> STT["Sarvam AI STT\n(saaras:v3)"]
    API --> TTS["Sarvam AI TTS\n(bulbul:v3 · priya / kavitha / ritu)"]
    DOC --> OCR["Sarvam Document AI\n(doc_ai.parse OCR)"]

    API -->|"Markdown + KaTeX + Highlight.js + Mermaid\n(sanitized with DOMPurify)"| U
```

---

## 3. Sarvam AI Products Used

| Sarvam Product | Model / Endpoint | Role in BhashaLearn |
| :--- | :--- | :--- |
| **Sarvam 105B** | `sarvam-105b` (SSE streaming) | Powers adaptive multilingual tutoring, conversational memory, quiz generation, short-answer grading, and printable Study Guides. |
| **Saaras** | `saaras:v3` (`speech_to_text.transcribe`) | Transcribes spoken student questions in English, Telugu, or Hindi directly from the browser microphone. |
| **Bulbul** | `bulbul:v3` (`text_to_speech.convert`) | Reads explanations aloud in native voices (`priya` EN, `kavitha` TE, `ritu` HI) with LRU audio caching. |
| **Document AI** | `doc_ai.parse` (Sarvam Vision OCR) | Extracts text from uploaded textbook photos, handwritten notes, and scanned PDFs across EN/TE/HI. |

---

## 4. Complete Feature List

- **Real-Time Streaming Chat (SSE)** — Word-by-word replies with Stop Generating, Regenerate, and auto-saved drafts.
- **Hybrid Multilingual Detection** — Handles native Telugu/Devanagari scripts, mixed-language queries, Romanized **Tenglish / Hinglish**, and explicit language overrides — kept separate from Interface Language.
- **Adaptive Teaching Engine** — Automatically matches format to intent (`Conceptual`, `Learning Path`, `Programming`, `Mathematics`, `Comparison`, `Exam Prep`, `Practical Guide`, `Follow-up`) with smooth simple-to-deep progression.
- **Voice Tutor (STT + TTS)** — Speak doubts with the mic and listen to explanations in native EN/TE/HI voices with instant replay caching.
- **PDF & Image Upload** — Fast local `pypdf` extraction for digital PDFs + automatic **Sarvam Vision OCR** for scanned PDFs and images, linked directly to the lesson and quiz generator.
- **Rich, Safe Rendering** — **Marked.js** + **KaTeX** + **Highlight.js** + **Mermaid.js** vector diagrams (with Save SVG), all sanitized through **DOMPurify**.
- **Export & Share** — One-click **Generate PDF Study Guide**, **Download Markdown (`.md`)**, **Print / Save as PDF**, and read-only **Shareable Links** (`/shared/<token>`).
- **Quizzes, Flashcards & Real Progress** — MCQ/short-answer/mixed quizzes with configurable difficulty; missed answers automatically turn into tap-to-flip **revision flashcards**. Dashboard shows real SQLite stats and study streaks.
- **Dark Mode, Full-Text Search & PWA** — Light/Dark theme, search inside saved answers, rename/complete lessons, installable mobile PWA, Privacy Policy, and Terms of Use.
- **CI & Cloud Deployment** — Automated GitHub Actions checks (`.github/workflows/ci.yml`), Gunicorn production server, and live Render Blueprint (`render.yaml`).

---

## 5. Two-Minute Final Demo Script

1. **0:00 – 0:20 · Problem & Hook**  
   Open **https://bhashalearn-fc48.onrender.com**. Explain: *"Students think in Telugu or Hindi, yet most AI tutors assume fluent English. BhashaLearn lets anyone learn in English, Telugu, or Hindi — by text, voice, or uploaded notes."*
2. **0:20 – 0:50 · Tenglish / Mixed-Language + Live Streaming**  
   Keep UI in English and ask:  
   > `RAM and ROM madhya difference enti? Simple table tho Telugu lo cheppu.`  
   Point out the live `Detected: Telugu (Romanized)` badge, word-by-word streaming, and Telugu Markdown comparison table.
3. **0:50 – 1:15 · Voice Tutor (Bulbul v3 + Saaras v3)**  
   Click **🔊 Listen** on the Telugu reply to play native `kavitha` voice audio, then tap the **🎤 Mic** button to ask a quick follow-up question.
4. **1:15 – 1:40 · PDF/Image Upload + Study Guide / Mermaid**  
   Show **📎** attachment support (`pypdf` + Sarvam Vision OCR), Mermaid visual diagrams, and click **Export ▾ → Generate PDF Study Guide** (or **Create Shareable Link**).
5. **1:40 – 2:00 · Quiz, Auto-Flashcards & Real Progress**  
   Click **Quiz me**, submit an answer, then open **Progress** to show real SQLite stats, study streak, and auto-generated **revision flashcards**.

---

## 6. Judge Q&A Cheat Sheet

- **Why Sarvam AI?**  
  One unified SDK (`sarvamai`) powers Indic LLM reasoning (`sarvam-105b`), code-mixed STT (`saaras:v3`), natural Indic TTS (`bulbul:v3`), and multilingual Vision OCR (`doc_ai`).
- **How do you detect Romanized Telugu/Hindi?**  
  `backend/language_detector.py` combines Unicode script ratios, weighted lexical markers & bigrams for Tenglish/Hinglish, and explicit override parsing — independent of the UI language selector.
- **How do you keep AI-generated HTML safe?**  
  Every Markdown, KaTeX, and Mermaid output passes through **DOMPurify** with dangerous tags (`<script>`, `<iframe>`, `<object>`, `<form>`) blocked.
- **How do you prevent wasting API credits?**  
  TTS audio is LRU-cached in memory, digital PDFs extract locally via `pypdf` before touching OCR, burst & daily per-user quota guards are enforced, and follow-up turns support routing to `SARVAM_FAST_MODEL`.
- **How would this scale for millions of students?**  
  Multi-user auth (`AUTH_REQUIRED=true`) with salted password hashing and strict `user_id` isolation is already built in; for scale, migrate SQLite → managed PostgreSQL, add Redis for shared rate limits/caching, and vendor JS assets locally.

---

## 7. Pre-Submission Checklist

- [x] **Live app URL:** https://bhashalearn-fc48.onrender.com
- [x] **Public GitHub repo:** https://github.com/eepunarendra/BhashaLearn
- [x] **GitHub Actions CI:** `python -m pytest -v` passing (20/20 tests)
- [x] **Secrets safe:** `.env` and `data/*.db` ignored; `.env.example` contains placeholders only
- [ ] **Wake Render URL** ~1 minute before judging/demo so there is zero cold-start delay
- [ ] **Double-check demo video link** opens in an Incognito window (*Anyone with the link*)
- [ ] **Submit exact Sarvam products:** `Sarvam 105B`, `Saaras`, `Bulbul`, `Document AI`
