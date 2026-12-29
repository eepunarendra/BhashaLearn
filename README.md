# BhashaLearn — Your Personal Multilingual AI Tutor

> **Learn Anything in Your Own Language.**

- **Live App:** https://bhashalearn-fc48.onrender.com
- **Repository:** https://github.com/eepunarendra/BhashaLearn

*(Note: Free Render instances may take ~30–60 seconds to wake up on the first visit after inactivity.)*

BhashaLearn is a full-stack multilingual AI tutoring web application built with **Python (Flask)**, **SQLite**, **Sarvam AI (`sarvam-105b`, `saaras:v3`, `bulbul:v3`, `doc_ai`)**, and clean **HTML/CSS/JavaScript**. It teaches concepts in depth across **8 languages** — **English**, **Telugu (తెలుగు)**, **Hindi (हिन्दी)**, **Tamil (தமிழ்)**, **Kannada (ಕನ್ನಡ)**, **Malayalam (മലയാളം)**, **Bengali (বাংলা)**, and **Marathi (मराठी)** — including mixed-script and Romanized questions (**Tenglish** & **Hinglish**).

---

## Key Features

- **Personal AI Tutor with Real-Time Streaming** — Streams `sarvam-105b` answers word-by-word over Server-Sent Events (`/api/chat/stream`), with **Stop Generating**, **Regenerate**, **Edit & Resend** on any past question, clickable **follow-up question suggestions**, and auto-saved message drafts.
- **Voice Tutor (Sarvam AI STT + TTS)** — Speak questions via the microphone button (`saaras:v3`), and listen to cached native spoken explanations (`bulbul:v3`) with an **Auto-speak** toggle and adjustable playback speed (`0.85×` / `1×` / `1.2×`).
- **PDF & Image Upload (with Automatic OCR)** — Upload digital PDFs (extracted fast via `pypdf`) or scanned PDFs & textbook/handwritten photos (`.png`, `.jpg`, `.jpeg`, `.webp`) read via **Sarvam Vision OCR (`doc_ai`)**. Attached notes stay linked to the session for Q&A and quizzes.
- **Hybrid Multilingual Support** — Detects **8 languages** across native Unicode scripts (`EN`, `TE`, `HI`, `TA`, `KN`, `ML`, `BN`, `MR`), Romanized **Tenglish / Hinglish**, mixed technical queries (*"Python లో for loop అంటే ఏంటి?"*), and explicit overrides (*"explain in Tamil"* / *"explain in Telugu"*). Keeps **Interface Language** separate from **Reply Language**.
- **Adaptive Teaching & Visual Diagrams** — Automatically picks the best approach (`Conceptual`, `Learning Path`, `Programming`, `Mathematics`, `Comparison`, `Exam Prep`, `Practical Guide`, or `Follow-up`) with smooth natural depth progression, **Highlight.js** code blocks, **KaTeX** math, and **Mermaid.js** vector diagrams (with **Save SVG**).
- **Safe Markdown Rendering** — Uses **Marked.js** and **DOMPurify** so AI-generated content is always safely sanitized.
- **Export & Share Study Notes** — One-click **Generate PDF Study Guide**, **Download Markdown (`.md`)**, **Print / Save as PDF**, and **Create Shareable Link** (`/shared/<token>`).
- **My Learning Library** — Full-text search across lesson titles and saved message contents, filter by completion status, rename lessons, mark complete, resume, or jump straight into a quiz.
- **Quiz, Flashcards & Real Progress Dashboard** — Generate MCQ, short-answer, and mixed quizzes with configurable difficulty (`Easy` / `Medium` / `Hard`). Missed questions automatically become tap-to-flip **revision flashcards**. Dashboard metrics (topics, questions, completed lessons, streak, 7-day chart, quiz scores) come strictly from real SQLite data.
- **Dark Mode & Installable PWA** — Persistent Light/Dark theme toggle and mobile-ready `manifest.json` + service worker.
- **Optional Multi-User Mode** — Controlled by `AUTH_REQUIRED` in `.env` (`false` by default for instant local use; set to `true` for signup/login, strict `user_id` data isolation, and daily per-user quotas).

---

## Project Structure

```text
.
├── app.py                     # Flask app factory, REST API, SSE streaming, voice & OCR routes
├── requirements.txt           # Python dependencies (including pypdf & gunicorn)
├── Procfile                   # Production server command
├── render.yaml                # Render Blueprint deployment config
├── .env.example               # Safe environment variables template
├── backend/
│   ├── config.py              # Reads .env settings safely
│   ├── database.py            # SQLite schema, sessions, attachments, quizzes, flashcards & quotas
│   ├── document_service.py    # pypdf extraction & Sarvam Vision OCR service
│   ├── language_detector.py   # Hybrid Unicode + Romanized EN/TE/HI detector
│   ├── tutor_engine.py        # Adaptive prompts, streaming LLM, study guides, quizzes, STT & TTS
│   └── validators.py          # Input normalization & validation
├── templates/
│   ├── index.html             # Responsive app layout & modals
│   ├── shared.html            # Read-only shareable quiz / study guide page
│   ├── privacy.html           # Privacy Policy page
│   └── terms.html             # Terms of Use page
├── static/
│   ├── css/style.css          # Warm scholarly UI, Dark Mode, responsive & print/PDF styles
│   ├── icons/icon.svg         # App icon
│   ├── manifest.json          # PWA manifest
│   ├── sw.js                  # Service worker (app shell only)
│   └── js/
│       ├── i18n.js            # UI translations (EN / TE / HI)
│       └── app.js             # Streaming chat, voice, uploads, Mermaid, export, quizzes & flashcards
├── .github/workflows/ci.yml   # Automated compile & pytest checks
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

3. **Configure your environment**:
   ```powershell
   Copy-Item .env.example .env
   ```
   Open `.env` and set `SARVAM_API_KEY=your_real_key_here` (from [dashboard.sarvam.ai](https://dashboard.sarvam.ai/)). **Never paste your real key into `.env.example` or commit `.env` to GitHub.**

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

## Deployment (Render)

1. Push this repository to GitHub (`.env`, `.venv/`, and `data/*.db` are ignored by `.gitignore`).
2. Go to [render.com](https://render.com) → **New + → Blueprint** and select this repository.
3. Render automatically reads `render.yaml`. Paste your `SARVAM_API_KEY` when prompted (`SECRET_KEY` is generated automatically).
4. Click **Apply** to deploy live.

> **Production note:** Render's free tier sleeps after inactivity and resets local SQLite on redeploy. For permanent multi-user data, attach a persistent disk or migrate to managed PostgreSQL and set `AUTH_REQUIRED=true` in environment variables.

---

## REST API Overview

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/api/health` | Check server & Sarvam AI status |
| `POST` | `/api/detect-language` | Preview detected question & reply language |
| `POST` | `/api/chat/stream` | Stream adaptive tutor replies token-by-token (SSE) |
| `POST` | `/api/chat` | Non-streaming chat endpoint |
| `POST` | `/api/voice/stt` | Transcribe spoken EN/TE/HI audio (`saaras:v3`) |
| `POST` | `/api/voice/tts` | Convert explanation to cached MP3 (`bulbul:v3`) |
| `POST` | `/api/attachments/upload` | Extract text from PDFs (`pypdf`) or images/scans (`doc_ai`) |
| `DELETE` | `/api/attachments/<id>` | Remove an attachment |
| `GET/POST` | `/api/sessions` | List (with `?q=` full-text search) or create sessions |
| `GET/PATCH/DELETE` | `/api/sessions/<id>` | Load, rename/complete, or delete a session |
| `POST` | `/api/sessions/<id>/pop-last` | Remove last turn for Regenerate |
| `POST` | `/api/sessions/<id>/study-guide` | Generate printable PDF Study Guide Markdown |
| `GET` | `/api/progress` | Fetch real SQLite-backed learning statistics & streak |
| `GET/PATCH/DELETE` | `/api/flashcards`, `/api/flashcards/<id>` | Manage auto-generated revision flashcards |
| `GET/POST` | `/api/quizzes`, `/api/quizzes/generate` | List or generate interactive quizzes |
| `GET/POST` | `/api/quizzes/<id>`, `/api/quizzes/<id>/submit` | Load or grade a quiz attempt |
| `POST` | `/api/share` | Create a read-only shareable link (`/shared/<token>`) |
| `GET/POST/PATCH/DELETE` | `/api/auth/*` | Optional auth, profile & account deletion |
