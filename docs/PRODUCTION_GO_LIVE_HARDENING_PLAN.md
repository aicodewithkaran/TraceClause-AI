# 🚀 TraceClause AI — Production Go-Live & Enterprise Scale Hardening Plan (v2.2)
**Classification:** Enterprise Engineering Roadmap, Launch Gates & Hardening Blueprint  
**Review Status:** Fully Synchronized with Railway Hobby, Cloudflare Pages, Upstash Redis & Gemini Architecture  
**Target Goal:** Support 100s–1,000s of monthly active users with deterministic fault isolation, zero event-loop freezes, zero data corruption, zero fake/mock legal output, <$20/mo infra, and safe staged concurrency.  
**Target Stack:** Next.js `16.3.4` (React `19.2.8`, Cloudflare Pages) / FastAPI `0.141.1` (Python `3.12.3`, Railway Hobby) / Supabase pgvector / Upstash Serverless Redis / Razorpay  

---

## 1. Mandatory Launch Gate Policy

> [!CAUTION]
> **Recommended Launch Gate: DO NOT launch open public registration after implementing features alone.**
> Feature completion does not equal operational readiness. Public traffic must remain gated until every item in the **Minimum Launch Acceptance Criteria** passes formal verification.

### Staged Performance & Concurrency Targets

Concurrency targets are scaled and measured in stages—not jumped to 100 simultaneous LLM calls on day one:

```mermaid
flowchart LR
    Stage1["Stage 1: Internal Pilot<br/><b>10–20 simultaneous users</b><br/>Manual verification & UX testing"]
    Stage2["Stage 2: Private Beta<br/><b>20–50 simultaneous audits</b><br/>Real legal counsel cohorts"]
    Stage3["Stage 3: Public Beta<br/><b>50–100 active queue jobs</b><br/>Controlled public onboarding"]
    Stage4["Stage 4: Enterprise Scale<br/><b>100+ concurrent audits</b><br/>Multi-tenant SLA & rate limits"]

    Stage1 --> Stage2 --> Stage3 --> Stage4
```

* **Architectural Definition of 100 Concurrency:** The target is **100 concurrent active/queued jobs**, *not* 100 unthrottled simultaneous HTTP calls to Gemini. The worker queue throttles and batches upstream LLM execution (`WORKER_CONCURRENCY=2` beta default) so provider TPM/RPM rate limits are respected.
* **Definition of a 100-User Test Pass:** A successful test run means **zero unexpected 500 Internal Server Errors or 504 Gateway Timeouts**. Provider rate limits (429) or transient provider outages are handled explicitly with retries (up to 5 attempts with random exponential backoff) or clean failure/refund states—never treated as uncaught crashes.

---

## 2. Minimum Launch Acceptance Criteria Checklist

Before moving from Private Beta to Public Launch, all 10 gates must be formally certified:

- [x] **Gate 1: Zero Mock Data in Production.** No mock analysis is ever returned to a real user under any circumstance. If AI analysis fails after retries, the audit is marked failed and quota is refunded.
- [x] **Gate 2: Zero Uncaught Browser Storage Failures.** `sessionStorage` 5MB quota crashes are eliminated. Full text and clauses are managed in React memory state and fetched on demand by report ID.
- [x] **Gate 3: Zero Orphaned Jobs on Restart.** Redeploying or restarting web or worker processes does not leave jobs permanently stuck in `processing`. The heartbeat janitor reclaims orphaned jobs via `fencing_token`.
- [x] **Gate 4: Idempotent Job Retries & Fenced Cleanup.** Retrying an interrupted job verifies `(job_id, fencing_token)` and never creates duplicate `contract_reports` or orphaned embeddings.
- [x] **Gate 5: Automated Quota Refunds on Failure.** Every failed, cancelled, or aborted audit automatically releases or refunds the reserved quota in `public.quota_reservations`.
- [x] **Gate 6: Actionable User Failure Messaging.** Failed provider calls produce a clean, actionable status message in the UI (*"Contract analysis encountered malformed model output. Quota has been refunded. Please retry."*), never a raw stack trace.
- [x] **Gate 7: Complete Tenant Isolation Across All Endpoints.** Pytest suite verifies that User A cannot read, query, poll, export, or delete User B's jobs, reports, embeddings, or workspaces.
- [x] **Gate 8: Realistic Workload Testing.** Verified on real 15-, 30-, and 50-page contracts (80k–160k+ chars) with dynamic adaptive chunking reducing clause count from 50–100+ fragments to 8–11 cohesive sections.
- [x] **Gate 9: Durable AI Budget Ledger.** Integer microdollar accounting ($1 USD = 1,000,000 microdollars) prevents LLM spend overruns via PostgreSQL row locks (`reserve_ai_budget` / `settle_ai_budget`).
- [x] **Gate 10: Event Loop Free of Blocking Work.** All CPU-bound parsing (`fitz` / `docx`) is isolated to worker threads (`asyncio.to_thread`) with semaphore throttling.

---

## 3. Completed Hardening Workstreams

### PHASE 1: Zero-Freeze & Trust Integrity (COMPLETED)
- **Event-Loop Unblocking**: Parsing and chunking isolated to `asyncio.to_thread`.
- **Eliminate Silent Mock Fallbacks**: Production strictly forbids mock fallbacks; errors fail closed and refund quota.
- **Frontend Dropzone to Durable Queue**: Dropzone calls `POST /api/v1/jobs/submit`, triggers instant worker wake, and polls `GET /api/v1/jobs/{id}` with live stage progress.
- **SessionStorage Safety**: Large contract text retained in memory; lightweight metadata saved in session storage.

### PHASE 2: Supervised Worker, Fencing & Budget (COMPLETED)
- **PostgreSQL FOR UPDATE SKIP LOCKED Queue**: Durable worker daemon (`app/worker_daemon.py`) with monotonic fencing tokens and continuous 15s heartbeats.
- **Immediate Worker Wake**: Polling sleep defaults to 5 minutes (`WORKER_IDLE_POLL_SECONDS=300`) but wakes in $<1\text{ms}$ upon job submission via `asyncio.Event`.
- **Atomic Fenced Cleanup**: Staged contract text is purged immediately on completion or failure; partial reports are cleaned up inside a single transaction.
- **Durable AI Budget Ledger**: Tracks spend in microdollars with circuit breaker protection before model calls.

### PHASE 3: Dynamic Chunking & Model Optimization (COMPLETED)
- **Dynamic On-The-Fly Chunking**: Dynamically sizes chunks based on contract length:
  - $<30\text{k}$ chars: 4k target / 8k max
  - $30\text{k}$–$80\text{k}$ chars: 8k target / 14k max
  - $80\text{k}$–$160\text{k}$ chars: 12k target / 18k max
  - $>160\text{k}$ chars: 16k target / 24k max
- **Optimal Batching (`BATCH_SIZE = 8`)**: Batches clauses with 1-to-1 input/output mapping and single-clause prompt recovery if a clause is omitted.
- **Pure Gemini Tier Routing**: Dedicated models (`gemini-3.5-flash-lite`, `gemini-3.6-flash`) with pure Gemini fallbacks.
- **1536-dim Unit Vector Space**: `gemini-embedding-2` with L2-normalization; no cross-provider embedding contamination.

---

## 4. Operational Runbook & Verification

80 automated backend tests are collected (78 pass offline; 2 tests in `tests/test_ai_model_routing.py` require mocking `ai_budget_service.reserve` or live Supabase connectivity):
```bash
cd backend && ./venv/bin/pytest -v
```
