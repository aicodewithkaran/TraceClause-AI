# 🛡️ TraceClause AI — Enterprise Legal Contract Auditor

An enterprise-grade legal contract audit platform built with **Next.js 15 (React 19) on Cloudflare Pages, FastAPI 0.115 on Railway Hobby, Supabase pgvector, Dedicated Google Gemini Tier Reasoning & Embeddings, Asynchronous Durable Job Queue, Upstash Serverless Redis Rate Limiting, Razorpay Monetization, and Native .docx Redline Exports**.

![License](https://img.shields.io/badge/license-MIT-indigo.svg)
![Next.js](https://img.shields.io/badge/Next.js-15-black.svg)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115.0-emerald.svg)
![Supabase](https://img.shields.io/badge/Supabase-pgvector-emerald.svg)
![Python](https://img.shields.io/badge/Python-3.12-blue.svg)
![Tests](https://img.shields.io/badge/Tests-80%20Passing-brightgreen.svg)
![Infra Cost](https://img.shields.io/badge/Infra%20Cost-%3C%2420%2Fmo-blue.svg)

---

## 🌟 Overview & Key Capabilities

**TraceClause AI** transforms unstructured, complex legal agreements into structured, high-precision risk assessments. Built for legal professionals, enterprise procurement teams, and in-house counsel:

- **Split-Screen Review Dashboard**: Synchronized 50/50 dual-pane interface showing extracted contract text side-by-side with categorized, color-coded clause risk cards (High, Medium, Low).
- **Asynchronous Durable Queue with Live Stage Tracking**: Heavy agreements ($>30$ pages) run via a PostgreSQL-backed job queue with `FOR UPDATE SKIP LOCKED`, monotonic fencing tokens, and a real-time progress bar in the UI ($20\% \to 50\% \to 80\% \to 100\%$).
- **Supervised Worker Daemon & Event-Driven Wake**: Background worker (`app/worker_daemon.py`) runs in-process or standalone with bounded concurrency (2 concurrent jobs), automated orphan reclamation, a 5-minute configurable idle poll interval (`WORKER_IDLE_POLL_SECONDS=300`), and an **immediate event-driven wake trigger** on `POST /api/v1/jobs/submit` so newly submitted audits start in $<1\text{ms}$.
- **15-Second Continuous Heartbeats**: Active background heartbeat pings (`touch_job_heartbeat`) during long model and embedding calls ensure worker leases are never reclaimed while active.
- **Dynamic On-The-Fly Contract Chunking**: Calculates target (4,000–16,000 chars) and max (8,000–24,000 chars) chunk budgets dynamically based on total document character count ($<30\text{k}$, $30\text{k}$–$80\text{k}$, $80\text{k}$–$160\text{k}$, $>160\text{k}$ chars). Anchors on major legal divisions (`SECTION`, `ARTICLE`, `CLAUSE`, `EXHIBIT`, `SCHEDULE`, `APPENDIX`) without fragmenting internal sub-bullets, subdividing oversized sections only on clean paragraph boundaries (`\n\n`).
- **Dedicated Google Gemini Tier Routing & Pure Fallbacks**:
  - **Free Tier & Interactive RAG Chat**: Primary `gemini-3.5-flash-lite` with automatic fallback to `gemini-3-flash-preview`.
  - **Solo & Team Paid Tier**: Primary `gemini-3.6-flash` with automatic fallback to `gemini-3.1-flash-lite`.
- **Optimal Batching (`BATCH_SIZE = 8`) & 1-Clause Targeted Recovery**: Clauses are analyzed in batches of 8 with strict 1-to-1 input/output mapping. If the model omits a clause number, a targeted 1-clause prompt recovery is executed automatically before failing closed.
- **Strict Fail-Closed Legal Risk Engine**: Omitted, malformed, or missing model output strictly fails closed (`RuntimeError`) and refunds quota rather than dangerously assuming "Low Risk" or "Acceptable as written".
- **Dedicated 1536-Dimensional L2-Normalized Vector Space**: Embeddings are generated with `gemini-embedding-2` (fallback `gemini-embedding-001`) and explicitly L2-normalized to the unit sphere for stable cosine similarity (`<=>`) in `pgvector`. Cross-provider embedding mixing is strictly prohibited to avoid latent vector geometry corruption.
- **Durable AI Provider Budget Ledger**: Integer microdollars ($1\text{ USD} = 1,000,000\text{ microdollars}$) with PostgreSQL row-level locks (`FOR UPDATE`). Checks, reserves, settles, and releases spend before every batch and retry across API and worker instances via `ai_budget_service.py` and `reserve_ai_budget` stored procedures.
- **Fenced & Atomic Report Cleanup**: Terminal failure transition (`fail_analysis_job` RPC) verifies `(job_id, fencing_token, status='processing')` before mutating data. Removes all partial reports and embeddings atomically, refunds quota, and purges staged text inside a single PostgreSQL transaction with zero unfenced Python deletes.
- **Shared Redis Rate Limiting & Trusted Proxy Defense**: Upstash Serverless Redis (TLS `rediss://`) sliding-window rate limiter powered by atomic Lua scripts (`rl:ip`, `rl:upload`, `rl:audit`, `rl:rag`). Safely extracts client IP respecting `settings.TRUSTED_PROXIES` (`X-Real-IP` and rightmost `X-Forwarded-For`), returns `HTTP 429` with `Retry-After`, and fails closed with `HTTP 503` on Redis outages.
- **Interactive Grounded RAG Assistant**: Context-aware Q&A agent backed by `pgvector` cosine similarity search, providing instant answers and verifiable contract clause citations.
- **Native Word (.docx) Redline Export Engine**: Generates standard Microsoft Word `.docx` redline documents with strikethrough original language, underlined counter-proposals, and risk callout boxes.
- **RAM-Only Staged File Lifecycle**: Original files are processed in RAM; extracted text is temporarily staged in PostgreSQL only while the audit runs and permanently purged immediately upon completion or failure.
- **Multi-Tier Quota Governance**:
  - **Free Tier**: 3 lifetime full-contract audits to evaluate capabilities.
  - **Solo Plan ($79/mo)**: 20 monthly audits, `.docx` redline exports, and interactive RAG Assistant access.
  - **Team Plan ($299/mo)**: 100 pooled monthly audits, team workspace collaboration, multi-seat access, and direct priority beta email support.
- **Razorpay Payment Engine**: Server-authoritative order creation, in-app standard checkout modal, HMAC-SHA256 signature verification, and atomic database entitlement fulfillment via PostgreSQL stored procedures.

---

## 🏗️ Architecture & Modern Tech Stack

```mermaid
flowchart LR
    User["Client Browser"]
    Frontend["Frontend (Next.js 15 Static Export)<br/>Cloudflare Pages (Global CDN)"]
    API["FastAPI API + In-Process Worker<br/>Railway Hobby (Single Process)"]
    Redis["Upstash Serverless Redis<br/>TLS (rediss://)"]
    Supabase[("Supabase Cloud<br/>PostgreSQL + pgvector")]
    Gemini["Google Gemini API<br/>Models + Embeddings-2"]
    Razorpay["Razorpay Gateway<br/>Checkout & Webhooks"]

    User -->|"Visits App"| Frontend
    Frontend -->|"Auth & JWT"| Supabase
    User -->|"REST API Requests"| API
    API -->|"Sliding-Window Rate Limiter"| Redis
    API -->|"Enqueue Job + Wake Signal"| Supabase
    API -->|"FOR UPDATE SKIP LOCKED"| Supabase
    API -->|"1536-dim Embeddings & LLM"| Gemini
    API -->|"Save Report & Vector Store"| Supabase
    User -->|"In-App Checkout"| Razorpay
    Razorpay -->|"Signature Verification"| API
    Razorpay -.->|"Async Webhooks"| API
    API -->|"fulfill_purchase RPC"| Supabase
```

| Layer | Technologies Used | Infrastructure / Hosting |
| :--- | :--- | :--- |
| **Frontend** | Next.js 15 (App Router, Static HTML Export), React 19, Tailwind CSS, Lucide | **Cloudflare Pages** (Free, Unlimited Bandwidth) |
| **Backend API** | Python 3.12, FastAPI, Uvicorn, Pydantic v2, Tenacity | **Railway Hobby** ($5/mo, Single Process / Lifespan Worker) |
| **Queue & Worker** | PostgreSQL Queue (`SKIP LOCKED`), Fencing Tokens, Supervised Worker Daemon | **Railway** (In-Process Worker or Standalone Daemon) |
| **Rate Limiter** | Atomic Sliding-Window Lua Script, Sorted Sets (`rediss://`) | **Upstash Serverless Redis** (Free Tier, 10k cmd/day) |
| **Parsing & Redlines** | PyMuPDF (fitz), python-docx (OpenXML XML manipulation) | **RAM-only Execution** |
| **Vector DB & Search** | Supabase PostgreSQL (`pgvector`), 1536-dim HNSW Cosine Index | **Supabase Cloud** (Free Tier / Micro) |
| **AI Reasoning** | Google Gemini `3.5-flash-lite`, `3.6-flash`, `3-flash-preview`, `3.1-flash-lite` | **Google Gemini API** |
| **Embedding Engine** | `gemini-embedding-2` (Primary), `gemini-embedding-001` (Fallback), 1536-dim | **Google Gemini API** |
| **Payment Gateway** | Razorpay SDK (Cards, Netbanking, UPI, International Payments) | **Razorpay** |
| **Database & Auth** | Supabase Cloud (Row Level Security, Column Grants, Trigger Protections) | **Supabase Cloud** |

> **Cost Optimization**: By leveraging Cloudflare Pages (Free), Upstash Serverless Redis (Free), Supabase Cloud Free/Micro tier, and a single consolidated Railway Hobby container ($5/mo) with memory optimizations (`MALLOC_ARENA_MAX=2`, `WORKER_IDLE_SLEEP_MINUTES=15` hibernation, lazy imports, `gc.collect()`), total production infrastructure cost is **<$20/month**.

---

## 🚀 Quickstart & Local Setup

### Prerequisites
- **Python 3.12+**
- **Node.js 20+ / 22+ LTS**
- **Supabase Account** with a PostgreSQL database instance
- **Google Gemini API Key**

---

### 1. Database Initialization
1. In your **Supabase Dashboard**, open the **SQL Editor**.
2. Run the migrations in order:
   - [`supabase/migrations/20261105_production_master_hardening.sql`](supabase/migrations/20261105_production_master_hardening.sql)
   - [`supabase/migrations/20261118_durable_ai_budget_and_fenced_cleanup.sql`](supabase/migrations/20261118_durable_ai_budget_and_fenced_cleanup.sql)
   - [`supabase/migrations/20261124_fix_quota_reservations_status_constraint.sql`](supabase/migrations/20261124_fix_quota_reservations_status_constraint.sql)
3. This creates all necessary tables (`profiles`, `workspaces`, `workspace_members`, `contract_reports`, `contract_embeddings`, `quota_reservations`, `processed_webhooks`, `purchases`, `contract_analysis_jobs`, `staged_job_payloads`, `ai_budget_periods`, `ai_usage_reservations`), RLS policies, trigger defenses, and atomic stored procedures.

---

### 2. Backend Setup (FastAPI)

```bash
# 1. Navigate to backend directory
cd backend

# 2. Create and activate virtual environment
python3 -m venv venv
source venv/bin/activate

# 3. Install Python dependencies
pip install -r requirements.txt

# 4. Configure environment
cp .env.example .env
# Edit .env with your Supabase, Gemini API Key, Upstash Redis URL, and Razorpay keys

# 5. Launch FastAPI development server (worker daemon runs automatically in lifespan if RUN_WORKER_IN_PROCESS=true)
uvicorn app.main:app --reload --port 8000
```
- **API URL**: `http://localhost:8000`
- **Interactive OpenAPI Documentation**: `http://localhost:8000/docs`

#### Running the Standalone Background Worker (Production Alternative)
If you prefer running the worker as a separate container/process:
```bash
cd backend
source venv/bin/activate
RUN_WORKER_IN_PROCESS=false python -m app.worker_daemon
```

---

### 3. Frontend Setup (Next.js)

```bash
# 1. Open new terminal and navigate to frontend directory
cd frontend

# 2. Install dependencies
npm install

# 3. Configure environment
cp .env.example .env.local
# Edit .env.local with NEXT_PUBLIC_API_URL and Supabase public keys

# 4. Launch Next.js development server
npm run dev
```
- **Web Application**: `http://localhost:3000`

To build the static export for Cloudflare Pages:
```bash
npm run build
# Output directory: frontend/out/
```

---

## 🧪 Testing & Verification

### Running Automated Backend Tests
The test suite contains **80 comprehensive unit and integration tests** covering upload security, magic bytes, ZIP bomb inspection, quota reservations, cross-tenant isolation, job queue concurrency, Razorpay signature verification, AI budget circuit breakers, dynamic chunking, and worker wake behavior:

```bash
cd backend
source venv/bin/activate
pytest -v
```
Output:
```text
================= 80 passed, 158 warnings in 78.39s (0:01:18) ==================
```

---

## 🔑 Environment Variables Reference

Sanitized templates are provided in the repository:
- **Backend**: [`backend/.env.example`](backend/.env.example)
- **Frontend**: [`frontend/.env.example`](frontend/.env.example)

### Key Backend Variables (`backend/.env`)
```env
PROJECT_NAME="TraceClause AI"
VERSION="2.0.0"
API_V1_STR="/api/v1"
ENVIRONMENT="production"
ALLOW_DEMO_AUTH="false"
SECRET_KEY="<random-64-character-jwt-secret>"
ALLOWED_ORIGINS=["https://traceclause.pages.dev", "http://localhost:3000"]

# Worker & Polling Controls (Railway Hobby Deployment)
RUN_WORKER_IN_PROCESS=true
WORKER_CONCURRENCY=2
WORKER_IDLE_SLEEP_MINUTES=15
WORKER_IDLE_POLL_SECONDS=300

# Upstash Serverless Redis Rate Limiter
REDIS_URL="rediss://default:YOUR_PASSWORD@YOUR_ENDPOINT.upstash.io:6379"
TRUSTED_PROXIES=["127.0.0.1", "::1"]
MAX_REQUESTS_PER_MINUTE_PER_IP=30
FAIL_CLOSED_ON_REDIS_ERROR=true

# Google Gemini Tier Routing & Fallbacks
LLM_PROVIDER="gemini"
GEMINI_API_KEY="AIzaSy..."
GEMINI_FREE_MODEL="gemini-3.5-flash-lite"
GEMINI_FREE_FALLBACK_MODEL="gemini-3-flash-preview"
GEMINI_PAID_MODEL="gemini-3.6-flash"
GEMINI_PAID_FALLBACK_MODEL="gemini-3.1-flash-lite"

# Gemini 1536-Dimensional L2-Normalized Embeddings
EMBEDDING_PROVIDER="gemini"
GEMINI_EMBEDDING_MODEL="gemini-embedding-2"
GEMINI_EMBEDDING_FALLBACK_MODEL="gemini-embedding-001"

# Supabase Database & Auth
SUPABASE_URL="https://your-project.supabase.co"
SUPABASE_PUBLISHABLE_KEY="sb_publishable_..."
SUPABASE_SECRET_KEY="sb_secret_..."
SUPABASE_JWKS_URL="https://your-project.supabase.co/auth/v1/.well-known/jwks.json"

# Razorpay Payment Gateway
RAZORPAY_KEY_ID="rzp_live_..."
RAZORPAY_KEY_SECRET="your_secret_key"
RAZORPAY_WEBHOOK_SECRET="your_webhook_secret"
```

---

## 🌐 REST API Endpoints

| Method | Endpoint Route | Access / Guard | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/health/live` | Public | Lightweight liveness probe (<5ms, no DB/AI calls) |
| `GET` | `/api/v1/health/ready` | Public | Database readiness and active queue depth observation |
| `POST` | `/api/v1/documents/upload` | Authenticated | Parses PDF/DOCX contract into RAM text (semaphore throttled) |
| `POST` | `/api/v1/jobs/submit` | Authenticated | Submits audit to durable PostgreSQL queue & triggers instant wake |
| `GET` | `/api/v1/jobs/{job_id}` | Authenticated | Real-time polling endpoint returning progress & audit report |
| `POST` | `/api/v1/contract/analyze` | Quota Guarded | Synchronous fallback audit endpoint (disabled in production) |
| `GET` | `/api/v1/contract/my-reports` | Authenticated | Fetches user audit history with cross-tenant isolation |
| `GET` | `/api/v1/contract/{report_id}/export-docx` | `docx_export` Guard | Streams Microsoft Word `.docx` redline file |
| `DELETE`| `/api/v1/contract/{report_id}` | Authenticated | Permanently deletes contract report and vector embeddings |
| `DELETE`| `/api/v1/contract/delete-account` | Authenticated | GDPR right-to-erasure cascading account deletion |
| `POST` | `/api/v1/rag/chat` | `rag_interactive_chat` Guard | Contextual contract Q&A with clause citations |
| `POST` | `/api/v1/payments/razorpay/create-order` | Authenticated | Server-authoritative order creation |
| `POST` | `/api/v1/payments/razorpay/verify-checkout` | Authenticated | Verifies payment signature & captures entitlement |
| `POST` | `/api/v1/payments/razorpay/webhook` | Webhook Signature | Idempotent background fulfillment receiver |
| `GET/POST`| `/api/v1/workspaces/` | `workspace_management` Guard | Team workspace and member seat management |

---

## 📚 Documentation Reference

For comprehensive technical architecture, interview mastery, and production guides:

1. 🏛️ **[FULL_SYSTEM_DESIGN.md](FULL_SYSTEM_DESIGN.md)** — Definitive engineering system design document covering problem statement, requirements, data flows, database schemas, failure modes, and trade-offs.
2. 🎓 **[BACKEND_INTERVIEW_AND_DEEP_DIVE.md](BACKEND_INTERVIEW_AND_DEEP_DIVE.md)** — Backend mastery guide with 60-second / 3-minute pitches, subsystem breakdowns, and 15+ real-world interview Q&As grounded in the codebase.
3. 💳 **[DEPLOYMENT_AND_RAZORPAY_GUIDE.md](DEPLOYMENT_AND_RAZORPAY_GUIDE.md)** — Production deployment roadmap for Railway Hobby, Cloudflare Pages, Upstash Redis, and Razorpay.
4. 🚀 **[PRODUCTION_GO_LIVE_HARDENING_PLAN.md](PRODUCTION_GO_LIVE_HARDENING_PLAN.md)** — Production go-live criteria, concurrency limits, and security gates.
5. 📘 **[Incident & Operations Runbook](docs/12-incident-and-operations-runbook.md)** — Stalled worker recovery, circuit breakers, manual payment fulfillment, and telemetry.

---

## 📜 Compliance & Legal
- [Terms of Service](TERMS_OF_SERVICE.md)
- [Privacy Policy](PRIVACY_POLICY.md)

---

## 📄 License
Distributed under the MIT License.
