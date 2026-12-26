# BhashaLearn — Hackathon Submission & Deployment Pack

> **Tagline:** Learn Anything in Your Own Language.

---

## 1. Elevator Pitch

Millions of students in India understand complex ideas far better in their native language, yet most learning tools assume fluent English. **BhashaLearn** is a personal multilingual AI tutor powered by **Sarvam AI** that teaches step by step in **English**, **Telugu (తెలుగు)**, and **Hindi (हिन्दी)** — including mixed-script and Romanized questions (**Tenglish** and **Hinglish**).

Unlike a generic chatbot, BhashaLearn detects the student's language and question type, adapts its teaching format (conceptual, programming, math, comparison, exam prep, or follow-up), streams answers in real time, supports voice questions and spoken explanations, generates graded quizzes, and tracks **real** learning progress in SQLite.

---

## 2. System Architecture

```mermaid
flowchart LR
    U["Student Browser\n(HTML5 / CSS3 / JS)"]
    U -->|"POST /api/chat/stream (SSE)"| API["Flask REST & SSE API\n(app.py)"]
    U -->|"POST /api/voice/stt & tts"| API
    U -->|"GET/POST /api/quizzes, /api/progress"| API

    API --> LD["Hybrid Language Detector\n(Unicode + Tenglish/Hinglish + Override)"]
    API --> AE["Adaptive Learning Engine\n(Question Classifier + Prompt Builder)"]
    API --> DB["SQLite Database\n(Sessions, Messages, Quizzes, Attempts)"]

    AE --> LLM["Sarvam AI LLM\n(sarvam-105b streaming)"]
    API --> STT["Sarvam AI STT\n(saaras:v3)"]
    API --> TTS["Sarvam AI TTS\n(bulbul:v3 MP3)"]

    API -->|"Safe Markdown + KaTeX + Highlight.js\n(sanitized with DOMPurify)"| U
```

---

## 3. Standout Features

| Feature | How It Works |
| :--- | :--- |
| **Hybrid Language Detection** | Separates UI language from question language. Detects Telugu/Devanagari scripts, mixed-language queries, Romanized Tenglish/Hinglish, and explicit overrides (*"explain in Telugu"*). |
| **Adaptive Teaching Engine** | Classifies questions (`conceptual`, `programming`, `mathematical`, `comparison`, `exam_prep`, `practical`, `followup`) and formats responses appropriately instead of using one rigid template. |
| **Real-Time Streaming (SSE)** | Streams `sarvam-105b` replies token-by-token over Server-Sent Events (`/api/chat/stream`), rendering Markdown, tables, code, and KaTeX math live. |
| **Voice Tutor (STT + TTS)** | Students can record spoken questions via `MediaRecorder` → Sarvam `saaras:v3` STT, and click **🔊 Listen** on any answer → Sarvam `bulbul:v3` MP3 TTS in EN/TE/HI. |
| **Quiz & Practice Mode** | Generates topic-based or session-based MCQ, short-answer, and mixed quizzes in English, Telugu, or Hindi, with difficulty selector (`Easy` / `Medium` / `Hard`) and AI grading. |
| **Safe Rendering & Export** | Marked.js + KaTeX + Highlight.js sanitized through **DOMPurify**, plus one-click **Download Markdown (`.md`)** and **Print / Save as PDF**. |
| **Honest Progress Analytics** | Real SQLite-backed KPIs (topics studied, questions asked, completed lessons, 7-day activity chart, quiz scores) — zero fabricated metrics. |

---

## 4. Two-Minute Live Demo Script

1. **0:00 – 0:20 · Hook & Welcome Screen**
   - State the problem: *"Students think in Telugu or Hindi, but most AI tutors default to English."*
   - Show the welcome screen and point out **Interface Language** vs **Reply Language (Auto-detect)**.

2. **0:20 – 0:50 · Tenglish / Mixed-Language + Streaming + Comparison**
   - Keep UI in English and click/send:
     > `RAM and ROM madhya difference enti? Simple table tho Telugu lo cheppu.`
   - Point out the live `Detected: Telugu (Romanized)` badge, real-time streaming response, and clean Markdown comparison table in Telugu.

3. **0:50 – 1:15 · Voice Tutor + Follow-up Memory**
   - Click **🔊 Listen** on the Telugu answer to play Sarvam AI spoken audio!
   - Then ask a short follow-up:
     > `Which one is faster and why?`
   - Show that BhashaLearn understands *"one"* refers to RAM vs ROM without repeating the topic.

4. **1:15 – 1:40 · Code Highlighting / Math + Export Notes**
   - Ask a quick Python or quadratic equation question to show colorized Highlight.js code blocks (with Copy) or KaTeX math.
   - Click **Export ▾ → Download Markdown (.md)** (or Print / PDF).

5. **1:40 – 2:00 · Quiz & Real Progress**
   - Click **Quiz me**, pick difficulty (`Easy` / `Medium` / `Hard`), generate a 3-question quiz, submit it, and switch to **Progress** to show the live SQLite stats update.

---

## 5. Judge Q&A Cheat Sheet

- **Why Sarvam AI instead of a generic LLM?**
  Sarvam AI models (`sarvam-105b`, `saaras:v3`, `bulbul:v3`) are natively optimized for Indian languages and code-mixed speech/text — enabling accurate Telugu, Hindi, English, Tenglish, and Hinglish tutoring + voice in one unified SDK.
- **How do you handle Romanized Telugu/Hindi?**
  Instead of relying only on Unicode ranges, [language_detector.py](file:///c:/Users/appal/OneDrive/Desktop/New%20folder/backend/language_detector.py) combines Unicode script ratios, weighted lexical markers & phrase bigrams for Tenglish/Hinglish, and explicit override parsing.
- **Is AI-generated HTML safe?**
  Yes — every rendered response passes through **DOMPurify** with `<script>`, `<iframe>`, `<object>`, and inline forms forbidden.
- **How would this scale to production?**
  Swap SQLite for PostgreSQL via the clean `Database` layer in `backend/database.py`, add user authentication, and move audio caching/background jobs to object storage.

---

## 6. Safe GitHub Push & Deploy to Render

### Step A: Push Safely to GitHub

1. Initialize Git (if not already done) and **verify `.env` is NOT listed**:
   ```powershell
   git init
   git status
   ```
   *(Make sure `.env` and `data/*.db` do NOT appear in `git status`. They are already blocked in `.gitignore`.)*

2. Commit and push to a new GitHub repository:
   ```powershell
   git add .
   git commit -m "Initial BhashaLearn multilingual AI tutor"
   git branch -M main
   git remote add origin https://github.com/<your-username>/<your-repo>.git
   git push -u origin main
   ```

### Step B: Deploy to Render (Free Tier)

1. Go to [render.com](https://render.com) → **New + → Blueprint** (or **Web Service**).
2. Connect your GitHub repository. Render automatically detects **`render.yaml`**.
3. When prompted for **`SARVAM_API_KEY`**, paste your real Sarvam AI key in Render's Environment Variables dashboard.
4. Click **Deploy**. Render installs `requirements.txt`, starts `gunicorn`, verifies `/api/health`, and gives you a live public `https://...onrender.com` URL for judges!

> **Note:** On Render's free tier, the SQLite filesystem resets on redeploys/restarts. For long-term student accounts in production, attach a persistent disk or switch to managed PostgreSQL.
