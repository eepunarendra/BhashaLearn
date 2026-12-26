# BhashaLearn — Your Personal Multilingual AI Tutor

> **Learn Anything in Your Own Language.**

BhashaLearn is a full-stack multilingual AI tutoring web application built with **Python (Flask)**, **SQLite**, **Sarvam AI (`sarvam-105b`, `saaras:v3`, `bulbul:v3`)**, and clean **HTML/CSS/JavaScript**. It teaches concepts step by step in **English**, **Telugu (తెలుగు)**, and **Hindi (हिन्दी)** — including mixed-script and Romanized questions (**Tenglish** & **Hinglish**).

---

## Key Features

- **Personal AI Tutor with Streaming Responses** — Streams `sarvam-105b` answers token-by-token over Server-Sent Events (`/api/chat/stream`), adapting explanation depth naturally to each question.
- **Voice Tutor (Sarvam AI STT + TTS)** — Speak questions in English, Telugu, or Hindi via the microphone button (`saaras:v3`), and click **🔊 Listen** on any tutor reply to hear natural spoken explanations (`bulbul:v3` MP3).
- **Hybrid Multilingual Support** — Supports English, Telugu, and Hindi across native Unicode scripts, Romanized **Tenglish / Hinglish**, mixed technical queries (*"Python లో for loop అంటే ఏంటి?"*), and explicit overrides (*"explain in Telugu"*). Keeps **Interface Language** separate from **Question / Reply Language**.
- **Adaptive Learning Engine** — Automatically selects the right teaching format (`Conceptual`, `Programming`, `Mathematics`, `Comparison`, `Exam Prep`, `Practical Guide`, or `Follow-up`) instead of forcing one rigid template.
- **Conversational Memory** — Remembers prior turns per session with message & character limits while keeping separate sessions isolated.
- **Safe Markdown, Math & Code Rendering** — **Marked.js**, **KaTeX**, and **Highlight.js** sanitized safely with **DOMPurify**, plus copy buttons on every code block.
- **Export Study Notes** — One-click **Download Markdown (`.md`)** and clean **Print / Save as PDF** view for any lesson.
- **My Learning Library** — Search, filter, resume, mark lessons completed, delete sessions, or jump straight into a quiz.
- **Quiz & Practice Mode** — Generate topic-based or session-based MCQ, short-answer, and mixed quizzes with configurable difficulty (`Easy` / `Medium` / `Hard`) in English, Telugu, or Hindi, with instant grading and AI feedback.
- **Honest Learning Progress Dashboard** — Live SQLite-backed stats (topics studied, questions asked, completed lessons, 7-day learning activity chart, subjects, question types, languages used, and quiz scores) — zero fabricated metrics.

---

## Project Structure

```text
.
├── app.py                     # Flask app factory, REST API, SSE streaming & voice endpoints
├── requirements.txt           # Python dependencies (including gunicorn for deployment)
├── Procfile                   # Production server command (Railway / Heroku / Render)
├── render.yaml                # One-click Render Blueprint deployment config
├── .env.example               # Safe environment variables template
├── backend/
│   ├── config.py              # Reads .env settings safely
│   ├── database.py            # SQLite schema, sessions, messages, quizzes, analytics
│   ├── language_detector.py   # Hybrid Unicode + Romanized EN/TE/HI detector
│   ├── tutor_engine.py        # Adaptive engine, streaming LLM, quizzes, STT & TTS
│   └── validators.py          # Input normalization & validation
├── templates/
│   └── index.html             # Responsive app layout
├── static/
│   ├── css/style.css          # Warm scholarly UI, responsive & print/PDF styles
│   └── js/
│       ├── i18n.js            # UI translations (EN / TE / HI)
│       └── app.js             # Streaming chat, voice, Highlight.js, KaTeX, export, quiz
├── docs/
│   └── HACKATHON_GUIDE.md     # Architecture diagram, 2-min demo script & deploy guide
└── tests/
    └── test_core.py           # Automated pytest suite
```

---

## Setup Instructions (Windows PowerShell)

1. **Create and activate the virtual environment**:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```
   *(If PowerShell blocks activation, run `.\.venv\Scripts\python.exe` directly.)*

2. **Install dependencies**:
   ```powershell
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

3. **Configure your Sarvam AI API key**:
   ```powershell
   Copy-Item .env.example .env
   ```
   Open `.env` and set `SARVAM_API_KEY=your_real_key_here` (get one from [dashboard.sarvam.ai](https://dashboard.sarvam.ai/)). **Never paste your real key into `.env.example` or commit `.env` to GitHub.**

4. **Run locally**:
   ```powershell
   .\.venv\Scripts\python.exe app.py
   ```
   Open `http://127.0.0.1:5000` in your browser.

5. **Run automated tests**:
   ```powershell
   .\.venv\Scripts\python.exe -m pytest -v
   ```

---

## REST API Overview

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Check server & Sarvam AI key status |
| `POST` | `/api/detect-language` | Preview detected question language & reply language |
| `POST` | `/api/chat/stream` | Stream adaptive tutor replies token-by-token (SSE) |
| `POST` | `/api/chat` | Non-streaming chat endpoint |
| `POST` | `/api/voice/stt` | Transcribe spoken EN/TE/HI audio (`saaras:v3`) |
| `POST` | `/api/voice/tts` | Convert tutor explanation to spoken MP3 (`bulbul:v3`) |
| `GET/POST` | `/api/sessions` | List or create study sessions |
| `GET/PATCH/DELETE` | `/api/sessions/<id>` | Load, update, or delete a session |
| `GET` | `/api/progress` | Fetch real SQLite-backed learning statistics |
| `GET/POST` | `/api/quizzes`, `/api/quizzes/generate` | List or generate interactive quizzes |
| `GET/POST` | `/api/quizzes/<id>`, `/api/quizzes/<id>/submit` | Load or grade a quiz attempt |

---

## Deployment & Hackathon Pack

See [docs/HACKATHON_GUIDE.md](docs/HACKATHON_GUIDE.md) for the **architecture diagram**, **2-minute demo script**, **judge Q&A cheat sheet**, and step-by-step **GitHub + Render deployment guide**.
