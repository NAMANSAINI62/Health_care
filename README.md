# Pharma QMS Complaint Hub (`Health_care`)

An AI-powered **Pharmaceutical Quality Management System (QMS)** for logging, editing, triaging, and auditing customer product complaints with **21 CFR Part 11-style audit trails**, **LangGraph multi-node orchestration**, **Human-in-the-Loop (HITL) Critical QA Approval**, and **per-user data isolation**.

---

## Architecture Overview

```mermaid
flowchart TD
    START([FastAPI / React Client]) --> IR[intent_router]
    IR -->|log_complaint| LOG[log_complaint_node]
    IR -->|edit_complaint| EDIT[edit_complaint_node]
    IR -->|document_extraction| DOC[document_extraction_node]
    IR -->|general_qa| QA[general_qa_node]

    LOG --> RISK[risk_assessment_node]
    DOC --> RISK
    EDIT -->|ok| RISK
    EDIT -->|error| FMT[response_formatter_node]
    RISK --> FMT

    FMT -->|Critical severity| HITL["human_approval_node (interrupt)"]
    FMT -->|Major / Minor| END([END -> PostgreSQL + Audit Log])
    HITL -->|Approve / Reject| END
    QA --> END
```

### Tech Stack
- **Backend**: FastAPI (async), SQLAlchemy 2.0 (`asyncpg`), PostgreSQL (Supabase), SlowAPI rate limiting, GZip middleware
- **AI / Agent Layer**: LangGraph (`StateGraph`, `RetryPolicy`, `interrupt()`, `AsyncPostgresSaver`), LangChain Core, Groq (`qwen/qwen3.8-27b` primary) + Google Gemini (`gemini-3.5-flash-lite` fallback)
- **Frontend**: React 18, Vite 4, Redux Toolkit, Axios, Lucide React (with `React.lazy` code splitting & `React.memo`)
- **Auth & Security**: HttpOnly JWT cookies (`SameSite=None; Secure` in production, `SameSite=Lax` locally), bcrypt password hashing, per-user complaint isolation (`user_id`), XML `<user_input>` prompt-injection guard

---

## LangGraph Pipeline (8 Nodes)

| # | Node | Purpose |
| :--- | :--- | :--- |
| 1 | `intent_router` | Semantically classifies user input into `log_complaint`, `edit_complaint`, `document_extraction`, or `general_qa` |
| 2 | `log_complaint_node` | Extracts 12 QMS fields + Risk Assessment in a single structured LLM call |
| 3 | `edit_complaint_node` | Performs partial field updates, computes `old_value -> new_value` Part 11 diffs, and preserves untouched fields |
| 4 | `document_extraction_node` | Structurally chunks `.pdf`, `.txt`, `.eml`, `.docx` uploads and extracts 12 fields + risk in 1 LLM call |
| 5 | `general_qa_node` | Answers greetings & QMS questions without creating blank complaints |
| 6 | `risk_assessment_node` | Validates/computes `Minor`, `Major`, or `Critical` severity, suggested action, narrative, and likely root cause (with safety-keyword fallback) |
| 7 | `response_formatter_node` | Deterministic confirmation & fallback-error formatter (0 LLM calls) |
| 8 | `human_approval_node` | Pauses `Critical` complaints via LangGraph `interrupt()` until a QA Manager / Doctor approves or rejects |

---

## Project Structure

```text
Health_care/
├── .env                          # Unified environment file (Backend + Frontend VITE_*)
├── docker-compose.yml            # Optional local PostgreSQL container
├── README.md
├── backend/
│   ├── app.py                    # Primary backend runner (`python app.py`)
│   ├── main.py                   # FastAPI app, middleware, lifespan, `/health`
│   ├── config.py                 # Loads root `.env`
│   ├── requirements.txt
│   ├── auth/                     # JWT HttpOnly cookie security & dependencies
│   ├── database/                 # Async SQLAlchemy engine (pooled), models, indexes
│   ├── routes/                   # `auth_routes.py`, `complaints.py`, `chat.py`
│   ├── schemas/                  # Pydantic API schemas
│   └── agents/                   # LangGraph `graph.py`, `state.py`, `llm.py`, `prompts.py`, `checkpointer.py`, `nodes/`
└── frontend/
    ├── vite.config.js            # Configured with `envDir: '..'` to read root `.env`
    ├── vercel.json               # SPA rewrites for Vercel
    └── src/                      # React app, Redux slices, API client, UI components
```

---

## Setup & Running Locally

### 1. Environment Configuration
Create a single `.env` file in the **project root** (`Health_care/.env`):

```env
DATABASE_URL=postgresql+asyncpg://<user>:<password>@<host>:5432/postgres
JWT_SECRET_KEY=<your-strong-secret-key>

GROQ_API_KEY=<your-groq-key>
GROQ_MODEL_PRIMARY=qwen/qwen3.8-27b
GEMINI_API_KEY=<your-gemini-key>
GEMINI_MODEL=gemini-3.5-flash-lite

VITE_API_BASE_URL=http://127.0.0.1:8000
```

### 2. Run Backend (`python app.py`)
```powershell
cd backend
..\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python app.py
```
Backend runs at **`http://127.0.0.1:8000`** (Swagger docs: `http://127.0.0.1:8000/docs`).

### 3. Build & Run Frontend (`npm run build`)
```powershell
cd frontend
npm install
npm run build
npm run preview -- --host 127.0.0.1 --port 5173
```
*(For live HMR development, you can also use `npm run dev -- --host 127.0.0.1 --port 5173`.)*

Open **`http://127.0.0.1:5173/`** in your browser.

---

### 4. Run Everything in 1 Command with Docker
```powershell
docker compose up --build
```
- **Frontend**: `http://127.0.0.1:5173/`
- **Backend**: `http://127.0.0.1:8000` (Swagger: `http://127.0.0.1:8000/docs`)
- Stop with `docker compose down`.

---

## API Endpoints

| Method | Endpoint | Auth | Description |
| :--- | :--- | :---: | :--- |
| `GET` | `/health` | Public | API + PostgreSQL (`SELECT 1`) health check |
| `POST` | `/api/auth/register` | Public | Register a new user |
| `POST` | `/api/auth/login` | Public | Sign in and set HttpOnly JWT cookie |
| `GET` | `/api/auth/me` | Cookie | Verify active session |
| `POST` | `/api/auth/logout` | Public | Clear session cookie |
| `GET` | `/api/complaints` | Cookie | List all complaints owned by the logged-in user |
| `GET` | `/api/complaints/{id}` | Cookie | Fetch a single owned complaint with chats & audit logs |
| `GET` | `/api/complaints/{id}/audit` | Cookie | Fetch 21 CFR Part 11 audit trail for an owned complaint |
| `POST` | `/api/complaints/chat` | Cookie | Send a message to the LangGraph AI Copilot |
| `POST` | `/api/complaints/upload` | Cookie | Upload `.pdf`/`.docx`/`.txt`/`.eml` for auto-extraction |
| `POST` | `/api/complaints/{id}/approve` | Cookie | Resume a `Critical` HITL complaint (Approve / Reject) |

---

## Production Deployment (Render + Vercel + Supabase)
- **Render (Backend)**:
  - Root Directory: `backend`
  - Build Command: `pip install -r requirements.txt`
  - Start Command: `uvicorn main:app --host 0.0.0.0 --port $PORT`
  - Required Env Vars: `DATABASE_URL`, `JWT_SECRET_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`, `GEMINI_MODEL=gemini-3.5-flash-lite`, `CORS_ORIGINS=https://<your-vercel-app>.vercel.app`, `ENV=production`
- **Vercel (Frontend)**:
  - Root Directory: `frontend`
  - Env Var: `VITE_API_BASE_URL=https://<your-render-app>.onrender.com`
