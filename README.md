🧠 AI Therapist

Meet Neo , An AI-powered Therapist that speaks Genz it is designed to provide empathetic, context-aware conversations through structured conversational sessions., Gen-Z–friendly tone. It integrates sentiment analysis to adapt responses based on the user’s emotional state, making interactions feel more supportive and personalized.

The project was built to explore how conversational AI can lower barriers to mental health support by providing an always-available, judgment-free space for reflection. Neo is not a replacement for professional care, but a complementary tool that helps users articulate thoughts, track mood patterns, and engage in meaningful self-dialogue.

---

## ✨ Features

* 🤖 AI-powered empathetic conversations
* 🧠 Context-aware real time voice sessions
* ⚡ WebSocket session lifecycle events
* 🔊 Speech-to-text and text-to-speech support
* 🗃️ Session storage using SQLite
* 🖥️ React-based frontend
* 🔐 API keys read from `.env` (never committed)

---

## 🛠 Tech Stack

### Backend

* **Python 3.10 / 3.11**
* Flask
* Flask-SocketIO
* SQLite
* Groq API (LLM inference + Whisper STT)
* Groq Whisper API (speech-to-text)
* edge-tts (text-to-speech)

### Frontend

* React (Create React App)
* Node.js 18 LTS
* npm

---

## 📁 Project Structure

```
AI_Therapist/
│
├── backend/
│   ├── app.py                  # routes + startup
│   ├── config.py               # app factory & settings
│   ├── services/
│   │   ├── ai_service.py       # Groq chat + emotion analysis
│   │   ├── voice_service.py    # Groq Whisper transcription
│   │   └── tts_service.py      # Edge neural TTS
│   ├── database/
│   ├── data/                   # ❌ not in git (SQLite DB)
│   ├── venv/                   # ❌ not in git
│   ├── .env                    # ❌ not in git (API keys)
│   └── requirements.txt
│
├── frontend/
│   ├── src/
│   ├── public/
│   ├── package.json
│   └── node_modules/           # ❌ not in git
│
├── .gitignore
└── README.md
```

---

## ⚠️ Prerequisites

### Software Required

| Software | Version      |
| -------- | ------------ |
| Python   | 3.10 or 3.11 |
| Node.js  | 18 LTS       |
| Git      | Latest       |

---

## 🚀 Setup Instructions (Corrected)

### 1️⃣ Clone the Repository

```cmd
git clone https://github.com/ayushhirlekar/AI_Therapist.git
cd AI_Therapist
```

---

## 🔧 Backend Setup

### 2️⃣ Create & Activate Virtual Environment

```cmd
cd backend
python -m venv venv
venv\Scripts\activate
```

---

### 3️⃣ Install Backend Dependencies

```cmd
python -m pip install --upgrade pip
pip install -r requirements.txt
```

---

### 4️⃣ Configure Environment Variables (IMPORTANT)

Copy the template and fill in your key:

```cmd
copy .env.example .env
```

Then edit `backend\.env`:

```env
GROQ_API_KEY=your_groq_api_key_here
SECRET_KEY=generate_with_python_secrets_token_hex_32
```

Get a key at <https://console.groq.com/keys>.

⚠️ **Never commit `.env`** - it is gitignored.

> **Model note:** `GROQ_CHAT_MODEL` defaults to `openai/gpt-oss-120b`.
> Groq retired `llama-3.3-70b-versatile` on free and developer tiers on
> 2026-08-16; see <https://console.groq.com/docs/deprecations>.

Without a key the server still starts in **degraded mode**: the UI, session
history and insights all work, and only the endpoints that need a model
return 503.

---

### 5️⃣ Start Backend Server

```cmd
python app.py
```

Expected:

```
Running on http://localhost:8000
```

Test:

```
http://localhost:8000/health
```

---

## 🎨 Frontend Setup

### 6️⃣ Install Frontend Dependencies

Open a **new terminal**:

```cmd
cd AI_Therapist\frontend
npm install
```

---

### 7️⃣ Start Frontend

```cmd
npm start
```

Open:

```
http://localhost:3000
```

---

## ▶️ Running the Application

### Backend (Terminal 1)

```cmd
cd backend
venv\Scripts\activate
python app.py
```

### Frontend (Terminal 2)

```cmd
cd frontend
npm start
```

## 📚 Dependencies

Dependencies are declared in the manifests, not duplicated here (the old
hand-maintained inventory had drifted badly out of date):

* Backend - [`backend/requirements.txt`](backend/requirements.txt)
* Frontend - [`frontend/package.json`](frontend/package.json)

All AI inference is remote: Groq for chat and Whisper transcription, Microsoft
Edge neural voices for speech. Nothing runs a model locally.

---


---

---

## 🔐 Accounts (Supabase)

Optional. With no Supabase keys the app runs exactly as before — one local,
anonymous user, data in SQLite — so you can get the AI pipeline working first
and add accounts later.

### 1. Create the project and schema

Create a project at <https://supabase.com>, then open **SQL Editor → New
query**, paste [`supabase/schema.sql`](supabase/schema.sql) and run it. It
creates the tables, indexes and the Row Level Security policies that stop one
user reading another's conversations.

Then **Authentication → Providers → Email**: enable it and decide whether to
require email confirmation.

### 2. Switch to asymmetric signing keys

**Project Settings → JWT Keys → Migrate JWT secret**, then rotate so ES256 is
the current key.

This matters: the backend verifies tokens against the project's JWKS endpoint,
which is what Supabase now recommends. Verifying with the legacy HS256 shared
secret is discouraged and breaks when keys rotate, so it is deliberately not
supported here. `check_setup.py` tells you if the endpoint publishes no keys.

### 3. Fill in the keys

`backend/.env`:

```env
STORE_BACKEND=supabase
SUPABASE_URL=https://<project-id>.supabase.co
SUPABASE_ANON_KEY=<anon / publishable key>
```

`frontend/.env`:

```env
REACT_APP_SUPABASE_URL=https://<project-id>.supabase.co
REACT_APP_SUPABASE_ANON_KEY=<same anon key>
```

The anon key is safe in the browser **because** RLS is on. If RLS were ever
disabled on a table, that key would read every row in it.

### 4. Move existing conversations to your account

Sign up in the app first, then:

```cmd
cd backend
set SUPABASE_SERVICE_ROLE_KEY=<service role key>
python migrate_to_supabase.py --email you@example.com --dry-run
python migrate_to_supabase.py --email you@example.com
```

Clear `SUPABASE_SERVICE_ROLE_KEY` afterwards — it bypasses RLS and must never
be set on a server that handles requests. The local SQLite file is not
modified, so keep it as a backup.

---

### Test accounts

Two throwaway accounts are kept in Supabase on purpose, for exercising the
signed-in paths without touching real data:

    neo-pipeline-test@example.com
    neo-browser-test@example.com

Their conversations have been erased. Row Level Security means they can only
ever see their own rows, so they are harmless to leave in place — but they are
real accounts, so delete them (Authentication -> Users) before this project is
exposed to anyone else.

Passwords were generated per run and not kept. To reuse an account, send it a
password reset, or just sign up a new one.

## ✅ Preflight

After filling in `backend/.env`, check every leg of the pipeline at once:

```cmd
cd backend
python check_setup.py
```

It verifies the key, the database, Supabase and its JWKS endpoint, the chat
model, Edge TTS, Whisper (by transcribing audio TTS just produced) and the
emotion analysis — printing a pass or fail line for each.

---

## 🧪 Tests

```cmd
cd backend
python -m pytest -q
```

81 tests, no API key or network required. They cover the conversation
pipeline, session storage, token verification (with a real generated keypair,
including expired, tampered, wrong-issuer and algorithm-confusion attacks) and
user isolation.

```cmd
cd frontend
npm test
```

---

## 🔌 API Reference

| Method | Path | Purpose |
| ------ | ---- | ------- |
| GET | `/health` | Liveness and which services are configured |
| POST | `/chat` | Text turn - `{message, session_id?}` |
| POST | `/voice-chat-complete` | Voice turn - multipart `audio` + `session_id?` |
| GET | `/audio/<file>` | Serve a generated reply clip |
| GET | `/sessions` | Session list for History and Insights |
| GET | `/sessions/<id>` | One full transcript |
| POST | `/sessions/<id>/end` | Close a session and run emotion analysis |
| DELETE | `/sessions/<id>` | Delete a session and its turns |
| GET | `/me` | The signed-in user |
| DELETE | `/account/data` | Erase every conversation for this user |

Conversations are stored in SQLite (`backend/data/mental_health.db`) and read
back through these endpoints - the browser is not the source of truth.
Emotion analysis runs **once per session at close**, not per message, so it
adds no latency to the conversation.

All endpoints except `/health` require a signed-in user when
`STORE_BACKEND=supabase`.

### Safety

Messages are screened for explicit self-harm language by a deterministic
pattern check in `backend/services/ai_service.py`. It runs **before the model,
before the API-key check and before authentication**, so a person in crisis
gets helplines whether or not the server is configured and whether or not they
are signed in. Nothing is persisted for a signed-out request. The check errs
toward over-triggering on purpose: showing resources to someone discussing a
film is a minor annoyance, missing a real signal is not.

NEO is not a clinician and is not a substitute for professional care.

---

## 🔄 Project Maintenance

### Updating Dependencies

**Backend**:
```cmd
cd backend
venv\Scripts\activate
pip install --upgrade -r requirements.txt
```

**Frontend**:
```cmd
cd frontend
npm update
```

---

### Pulling Latest Changes from GitHub

```cmd
cd C:\Projects\AI_Therapist
git pull origin main
```

Then reinstall dependencies if `requirements.txt` or `package.json` changed.

---

### Creating a New Feature

```cmd
git checkout -b feature-name
# Make your changes
git add .
git commit -m "Description of changes"
git push origin feature-name
```

---

### Cleaning Up

**Remove Python cache**:
```cmd
cd backend
rmdir /s /q __pycache__
del /s *.pyc
```

**Rebuild virtual environment**:
```cmd
cd backend
rmdir /s /q venv
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

**Rebuild node_modules**:
```cmd
cd frontend
rmdir /s /q node_modules
npm install
```

---

## 📞 Support & Resources

### Getting Help

1. **Check this README first** - Most common issues are covered
2. **Search existing GitHub issues**: https://github.com/ayushhirlekar/AI_Therapist/issues
3. **Create a new issue** with:
   - What you were trying to do
   - What command you ran
   - Full error message
   - Your Windows version
   - Python version (`python --version`)
   - Node version (`node --version`)

