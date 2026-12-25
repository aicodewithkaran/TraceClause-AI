# 🛡️ TraceClause AI — Enterprise Legal Contract Auditor

An enterprise-grade legal contract audit platform built with **Next.js 16.3.4 (React 19.2.8) on Cloudflare Pages, FastAPI 0.141.1 (Python 3.12.3) on Render Free, Supabase Cloud (`pgvector`), Google Gemini reasoning & embeddings, a PostgreSQL-backed durable job queue, Upstash Serverless Redis rate limiting, Razorpay monetization, and native `.docx` redline exports**.

![License](https://img.shields.io/badge/license-MIT-indigo.svg)
![Next.js](https://img.shields.io/badge/Next.js-16.3.4-black.svg)
![React](https://img.shields.io/badge/React-19.2.8-61DAFB.svg)
![FastAPI](https://img.shields.io/badge/FastAPI-0.141.1-emerald.svg)
![Python](https://img.shields.io/badge/Python-3.12.3-blue.svg)
![Supabase](https://img.shields.io/badge/Supabase-pgvector-emerald.svg)
![Tests](https://img.shields.io/badge/Tests-80%20collected%20(78%20offline)-yellow.svg)
![Infra Cost](https://img.shields.io/badge/Infra%20Cost-%240%2Fmo%20Free%20Tier-blue.svg)

---

## 🌟 Overview & Key Capabilities

**TraceClause AI** transforms unstructured legal agreements into structured, clause-by-clause risk assessments for legal professionals, procurement teams, and in-house counsel:

- **Split-Screen Review Dashboard**: Synchronized 50/50 dual-pane interface showing extracted contract text side-by-side with categorized, color-coded clause risk cards (High, Medium, Low).
- **Asynchronous Durable Queue with Live Stage Tracking**: Heavy agreements run via a PostgreSQL-backed job queue (`FOR UPDATE SKIP LOCKED`) with monotonic fencing tokens and real-time UI polling (`GET /api/v1/jobs/{job_id}`).
- **Supervised Worker Daemon & Event-Driven Wake**: Background worker (`backend/app/worker_daemon.py`) runs in-process inside the FastAPI lifespan (`RUN_WORKER_IN_PROCESS=true`) or as a standalone daemon with bounded concurrency (`WORKER_CONCURRENCY=2`), orphan reclamation, idle polling (`WORKER_IDLE_POLL_SECONDS=300`), and instant wake on `POST /api/v1/jobs/submit`.
- **15-Second Continuous Heartbeats**: Active background heartbeat pings (`touch_job_heartbeat`) keep worker leases valid during long LLM and embedding calls.
- **Dynamic On-The-Fly Contract Chunking**: Dynamically sizes target (4,000–16,000 chars) and max (8,000–24,000 chars) chunks based on document length (`<30k`, `30k–80k`, `80k–160k`, `>160k` chars), anchored on major legal divisions (`SECTION`, `ARTICLE`, `CLAUSE`, `EXHIBIT`, `SCHEDULE`, `APPENDIX`).
- **Google Gemini Tier Routing & Pure Fallbacks**:
  - **Free Tier & Interactive RAG Chat**: Primary `gemini-3.5-flash-lite` → fallback `gemini-3-flash-preview`.
  - **Solo & Team Paid Tier**: Primary `gemini-3.6-flash` → fallback `gemini-3.1-flash-lite`.
- **Optimal Batching (`BATCH_SIZE = 8`) & Targeted Recovery**: Batches clauses with strict 1-to-1 input/output mapping; runs single-clause prompt recovery if a clause is omitted before failing closed.
- **Strict Fail-Closed Legal Risk Engine**: Malformed or missing model output fails closed (`RuntimeError`) and refunds reserved quota rather than returning mock or low-risk fallbacks.
- **1536-Dim L2-Normalized Vector Space**: Embeddings generated via `gemini-embedding-2` (fallback `gemini-embedding-001`) and L2-normalized for cosine similarity (`<=>`) in `pgvector`.
- **Durable AI Provider Budget Ledger**: Integer microdollar accounting (`$1 USD = 1,000,000 microdollars`) enforced in PostgreSQL (`reserve_ai_budget`, `settle_ai_budget`, `release_ai_budget`).
- **Fenced & Atomic Report Cleanup**: Terminal failure RPC (`fail_analysis_job`) verifies `(job_id, fencing_token, status='processing')` before deleting partial reports/embeddings, refunding quota, and purging staged text in one transaction.
- **Shared Redis Rate Limiting**: Upstash Serverless Redis (`rediss://`) sliding-window rate limiter via atomic Lua scripts (`rl:ip`, `rl:upload`, `rl:audit`, `rl:rag`), returning `HTTP 429` with `Retry-After` and failing closed (`HTTP 503`) on Redis outages.
- **Interactive Grounded RAG Assistant**: Clause-cited Q&A backed by `pgvector` cosine similarity search.
- **Native Word (`.docx`) Redline Export**: Generates `.docx` redline documents with strikethrough original language, underlined counter-proposals, and risk callout boxes.
- **RAM-Only Upload Parsing**: Uploaded files are parsed in RAM; extracted text is staged in PostgreSQL only for the lifetime of the active job and deleted on completion or failure.
- **Tiered Quotas & Razorpay Billing** (USD, server-authoritative catalog; Stripe removed):
  - **Free**: 3 lifetime contract audits.
  - **Solo ($79 / 30 days)**: 20 audits, `.docx` redline export, RAG assistant.
  - **Team ($299 / 30 days)**: 100 pooled audits, workspace collaboration, priority support.

---

## 🏗️ Planned Deployment Architecture

**Frontend and backend are deployed separately:**

```mermaid
flowchart LR
    User["Client Browser"]
    Frontend["Frontend (Next.js 16.3.4 Static Export)<br/>Cloudflare Pages (out/)"]
    API["FastAPI 0.141.1 + In-Process Worker<br/>Render Free (Docker, Python 3.12.3, 512 MB)"]
    Redis["Upstash Serverless Redis<br/>TLS (rediss://)"]
    Supabase[("Supabase Cloud<br/>PostgreSQL + pgvector")]
    Gemini["Google Gemini API<br/>Models + gemini-embedding-2"]
    Razorpay["Razorpay Gateway<br/>Checkout & Webhooks"]

    User -->|"Visits App"| Frontend
    Frontend -->|"Auth & Sessions"| Supabase
    Frontend -->|"REST API Requests"| API
    API -->|"Sliding-Window Rate Limit"| Redis
    API -->|"SKIP LOCKED Job Queue"| Supabase
    API -->|"LLM & 1536-dim Embeddings"| Gemini
    User -->|"Checkout Modal"| Razorpay
    Razorpay -->|"Signature Verification"| API
    Razorpay -.->|"Async Webhooks"| API
    API -->|"fulfill_purchase RPC"| Supabase
```

| Layer | Technologies | Target Host |
| :--- | :--- | :--- |
| **Frontend** | Next.js `16.3.4` (`output: "export"`), React `19.2.8`, Tailwind CSS `3.4.17` | **Cloudflare Pages** (`frontend/wrangler.jsonc`, output: `frontend/out`) |
| **Backend & Worker** | FastAPI `0.141.1`, Uvicorn `0.52.4`, Python `3.12.3`, in-process worker (`WORKER_CONCURRENCY=1`) | **Render Free** (`render.yaml`, `backend/Dockerfile`) |
| **Rate Limiter** | Redis `8.1.0` client, atomic Lua sliding-window (`rediss://`) | **Upstash Serverless Redis** |
| **Database & Auth** | PostgreSQL + `pgvector`, Supabase Auth, RLS & RPCs | **Supabase Cloud** |
| **AI Reasoning** | Google Gemini `3.5-flash-lite`, `3-flash-preview`, `3.6-flash`, `3.1-flash-lite` | **Google Gemini API** |
| **Embeddings** | `gemini-embedding-2` (fallback `gemini-embedding-001`), 1536-dim | **Google Gemini API** |
| **Payments** | Razorpay SDK `2.0.1` (server-authoritative USD orders + HMAC webhooks) | **Razorpay** |

---

## 📦 Verified Tech & Dependency Versions

Verified against [`backend/requirements.txt`](backend/requirements.txt), `backend/venv`, [`backend/.python-version`](backend/.python-version), [`backend/Dockerfile`](backend/Dockerfile), [`frontend/package.json`](frontend/package.json), [`frontend/.node-version`](frontend/.node-version), installed `frontend/node_modules`, and [`.github/workflows/ci.yml`](.github/workflows/ci.yml):

### Runtimes
| Runtime | Pinned / Config | CI | Notes |
| :--- | :--- | :--- | :--- |
| **Python** | `3.12.3` (`backend/.python-version`, `python:3.12-slim` in Dockerfile) | `3.12` | Local venv: `Python 3.12.3` |
| **Node.js** | `20.18.0` (`frontend/.node-version`) | `20` | Next.js `16.3.4` requires `>=20.9.0`; local machine tested on `v24.20.0` (`@types/node: ^24`) |

### Backend Packages (`backend/requirements.txt`)
| Package | Version |
| :--- | :--- |
| `fastapi` | `0.141.1` |
| `uvicorn` | `0.52.4` |
| `pydantic` / `pydantic-settings` | `2.13.5` / `2.15.0` |
| `python-multipart` | `0.0.32` |
| `PyMuPDF` / `python-docx` | `1.28.2` / `1.2.0` |
| `langchain` | `1.3.18` |
| `langchain-google-genai` / `langchain-openai` / `langchain-anthropic` | `4.4.0` / `1.6.0` / `1.7.0` |
| `google-genai` / `openai` / `anthropic` | `2.21.0` / `3.6.0` / `1.3.0` |
| `supabase` / `pgvector` | `2.31.0` / `0.5.0` |
| `redis` / `razorpay` | `8.1.0` / `2.0.1` |
| `tiktoken` / `tenacity` / `python-dotenv` / `httpx` / `pytest` | `0.14.0` / `9.1.4` / `1.2.3` / `0.28.1` / `9.2.0` |

### Frontend Packages (`frontend/package.json`)
| Package | Spec | Installed |
| :--- | :--- | :--- |
| `next` | `16.3.4` | `16.3.4` |
| `react` / `react-dom` | `19.2.8` | `19.2.8` |
| `tailwindcss` | `^3.4.17` | `3.4.17` |
| `typescript` | `^5` | `5.9.3` |
| `@supabase/supabase-js` / `@supabase/ssr` | `^2.109.0` / `^0.12.5` | `2.114.0` (js) |
| `axios` / `framer-motion` / `lucide-react` | `^1.20.0` / `^13.1.1` / `^1.39.0` | — |
| `clsx` / `tailwind-merge` | `^2.1.1` / `^3.6.0` | — |
| `eslint` / `eslint-config-next` | `^9` / `16.3.4` | — |

> **Cleanup note:** `@vercel/analytics` (`^2.0.1`) and `@vercel/speed-insights` (`^2.1.0`) are still listed in `frontend/package.json` and imported in `frontend/src/app/layout.tsx` from an earlier Vercel setup; they can be removed for Cloudflare Pages.

---

## 📁 Repository Structure

```text
TraceClause-AI/                  # GitHub repo name (rename local ScanShield_AI_v2 folder to match)
├── README.md                    # Project overview & quickstart (this file)
├── render.yaml                  # Render Blueprint (backend free Docker service)
├── backend/                     # FastAPI 0.141.1 + in-process worker (Render Free)
│   ├── Dockerfile
│   ├── railway.toml             # Optional Railway alternative config
│   ├── requirements.txt
│   ├── .python-version          # 3.12.3
│   ├── .env.example
│   ├── app/
│   └── tests/
├── frontend/                    # Next.js 16.3.4 static export (Cloudflare Pages)
│   ├── README.md
│   ├── next.config.ts           # output: "export"
│   ├── wrangler.jsonc
│   ├── package.json
│   ├── .node-version            # 20.18.0
│   ├── public/                  # Static assets & served legal PDFs
│   └── src/
├── supabase/migrations/         # Ordered PostgreSQL + pgvector migrations
├── scripts/check_release.sh     # Pre-deployment release gate script
├── .github/workflows/ci.yml     # GitHub Actions CI
└── docs/                        # Single consolidated documentation folder (see docs/README.md)
```

---

## 🚀 Quickstart & Local Setup

### Prerequisites
- **Python `3.12.3`** (3.12.x)
- **Node.js `20.18+` LTS** (local dev also tested on `v24.20.0`)
- **Supabase** project (PostgreSQL + `pgvector`)
- **Google Gemini API Key**

### 1. Database Initialization
In your **Supabase Dashboard → SQL Editor**, run these migrations **in order**:
1. [`supabase/migrations/20261105_production_master_hardening.sql`](supabase/migrations/20261105_production_master_hardening.sql)
2. [`supabase/migrations/20261118_durable_ai_budget_and_fenced_cleanup.sql`](supabase/migrations/20261118_durable_ai_budget_and_fenced_cleanup.sql)
3. [`supabase/migrations/20261124_fix_quota_reservations_status_constraint.sql`](supabase/migrations/20261124_fix_quota_reservations_status_constraint.sql)

### 2. Backend Setup (FastAPI)
```bash
cd backend
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Fill in Supabase, Gemini, Upstash Redis, and Razorpay keys (no inline comments in hosting dashboards)
uvicorn app.main:app --reload --port 8000
```
- **API:** `http://localhost:8000`
- **Swagger Docs:** `http://localhost:8000/docs`

Optional standalone worker mode:
```bash
RUN_WORKER_IN_PROCESS=false python -m app.worker_daemon
```

### 3. Frontend Setup (Next.js)
```bash
cd frontend
npm install
cp .env.example .env.local
# Fill in NEXT_PUBLIC_API_URL, NEXT_PUBLIC_SUPABASE_URL, NEXT_PUBLIC_SUPABASE_ANON_KEY
npm run dev
```
- **App:** `http://localhost:3000`
- **Static production build (Cloudflare Pages):** `npm run build` → outputs `frontend/out/`

---

## 🧪 Testing & Verification

### Backend (`pytest`)
```bash
cd backend
./venv/bin/pytest -v
```
- **80 tests collected** across upload security, quota enforcement, tenant isolation, job queue concurrency, worker idle/wake behavior, Razorpay lifecycle, rate limiting, AI budget ledger, and Gemini model routing.
- **Latest offline audit status:** `78 passed, 2 failed` — `test_gemini_embedding_fallback_to_gemini_embedding_001` and `test_rag_interactive_chat_routes_to_gemini_free_model` in `backend/tests/test_ai_model_routing.py` do not mock `ai_budget_service.reserve()` and fail closed when `SUPABASE_URL` from local `backend/.env` cannot be reached.

### Frontend
```bash
cd frontend
npx tsc --noEmit && npm run build
```
- **Latest audit status:** Passed cleanly (static routes `/` and `/_not-found` prerendered to `frontend/out/`).

---

## 🔑 Key Environment Variables

Templates: [`backend/.env.example`](backend/.env.example) and [`frontend/.env.example`](frontend/.env.example) *(ensure no real secrets are placed in frontend env files; `RAZORPAY_KEY_SECRET` belongs on the backend only)*.

See [`docs/DEPLOYMENT_AND_RAZORPAY_GUIDE.md`](docs/DEPLOYMENT_AND_RAZORPAY_GUIDE.md) for the complete Render Free + Cloudflare Pages + Upstash + Razorpay variable reference and setup steps.

---

## 🌐 REST API Endpoints

| Method | Route | Guard | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/health/live` | Public | Lightweight liveness probe (<5ms) |
| `GET` | `/api/v1/health/ready` | Public | DB readiness & active queue depth |
| `POST` | `/api/v1/documents/upload` | Auth | Parses PDF/DOCX into RAM text |
| `POST` | `/api/v1/jobs/submit` | Auth | Submits job to durable queue & wakes worker |
| `GET` | `/api/v1/jobs/{job_id}` | Auth | Job progress polling & report result |
| `POST` | `/api/v1/contract/analyze` | Quota | Synchronous fallback (disabled in prod) |
| `GET` | `/api/v1/contract/my-reports` | Auth | User audit history (tenant-isolated) |
| `GET` | `/api/v1/contract/{report_id}/export-docx` | `docx_export` | Streams `.docx` redline file |
| `DELETE` | `/api/v1/contract/{report_id}` | Auth | Deletes report & embeddings |
| `DELETE` | `/api/v1/contract/delete-account` | Auth | Cascading account deletion |
| `POST` | `/api/v1/rag/chat` | `rag_interactive_chat` | Clause-cited RAG Q&A |
| `POST` | `/api/v1/payments/razorpay/create-order` | Auth | Server-authoritative USD order creation |
| `POST` | `/api/v1/payments/razorpay/verify-checkout` | Auth | Signature + API capture verification |
| `POST` | `/api/v1/payments/razorpay/webhook` | Webhook HMAC | Idempotent async fulfillment |
| `GET/POST` | `/api/v1/workspaces/` | `workspace_management` | Team workspace & seat management |

---

## 📚 Documentation (All Consolidated in [`docs/`](docs/))

Start at **[`docs/README.md`](docs/README.md)** for the full index. Highlights:
- **[`docs/DEPLOYMENT_AND_RAZORPAY_GUIDE.md`](docs/DEPLOYMENT_AND_RAZORPAY_GUIDE.md)** — Canonical Render Free + Cloudflare Pages + Upstash + Razorpay deployment guide
- **[`docs/PRODUCTION_GO_LIVE_HARDENING_PLAN.md`](docs/PRODUCTION_GO_LIVE_HARDENING_PLAN.md)** — v2.2 launch gates & hardening roadmap
- **[`docs/FULL_SYSTEM_DESIGN.md`](docs/FULL_SYSTEM_DESIGN.md)** — End-to-end system design & trade-offs
- **[`docs/TRACECLAUSE_AI_TECHNICAL_DOCUMENTATION.md`](docs/TRACECLAUSE_AI_TECHNICAL_DOCUMENTATION.md)** — Comprehensive technical reference
- **[`docs/BACKEND_INTERVIEW_AND_DEEP_DIVE.md`](docs/BACKEND_INTERVIEW_AND_DEEP_DIVE.md)** — Backend architecture deep dive & interview Q&A
- **[`docs/12-incident-and-operations-runbook.md`](docs/12-incident-and-operations-runbook.md)** — Incident response & operations
- **[`docs/TERMS_OF_SERVICE.md`](docs/TERMS_OF_SERVICE.md)** / **[`docs/PRIVACY_POLICY.md`](docs/PRIVACY_POLICY.md)** — Legal policies *(served PDFs remain in `frontend/public/`)*

---

## 📄 License
Distributed under the MIT License.
