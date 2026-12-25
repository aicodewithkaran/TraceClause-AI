# TraceClause AI v2 — Production Deployment & Razorpay Integration Guide

This guide provides the step-by-step roadmap to configure Razorpay payments, deploy the frontend to **Vercel** (Hobby Free), deploy the backend to **Render Free** (via [`../render.yaml`](../render.yaml) or manual Docker service), configure **Upstash Serverless Redis**, and verify the entire pipeline for **$0/month** during testing (upgrade to Render Starter `$7/mo` or Fly.io when ready for always-on webhooks).

---

## Architecture Overview

```mermaid
flowchart LR
    User["Client Browser"]
    Vercel["Frontend (Next.js 16.3.4 Static Export)<br/>Vercel (Global Edge CDN)"]
    Render["Backend (FastAPI + Worker)<br/>Render Free (512 MB Docker)"]
    Upstash["Upstash Serverless Redis<br/>TLS (rediss://)"]
    Supabase[("Supabase Cloud<br/>PostgreSQL + pgvector")]
    Gemini["Google Gemini API<br/>Models + Embeddings-2"]
    Razorpay["Razorpay Gateway<br/>Checkout & Webhooks"]

    User -->|"Visits App"| Vercel
    Vercel -->|"Auth & Sessions"| Supabase
    Vercel -->|"REST API Requests"| Render
    Render -->|"Rate Limiting (Lua)"| Upstash
    Render -->|"SKIP LOCKED Queue"| Supabase
    Render -->|"LLM & 1536-dim Embeddings"| Gemini
    User -->|"Pays via Modal"| Razorpay
    Razorpay -->|"Signature Verification"| Render
    Razorpay -.->|"Async Webhook Event"| Render
    Render -->|"fulfill_purchase RPC"| Supabase
```

| Component | Technology | Recommended Host | Why | Cost Target |
| :--- | :--- | :--- | :--- | :--- |
| **Frontend** | Next.js `16.3.4` (Static HTML Export `output: "export"`), React `19.2.8`, Tailwind CSS `3.4.17` | **Vercel** | Clean `.vercel.app` URL, native Next.js support, built-in Analytics & Speed Insights. | **$0/mo (Free)** |
| **Backend & Worker** | FastAPI `0.141.1` (Python `3.12.3`), In-Process Worker Daemon (`RUN_WORKER_IN_PROCESS=true`, `WORKER_CONCURRENCY=1`), PyMuPDF `1.28.2` | **Render Free** | Single 512 MB Docker container via `render.yaml`, `MALLOC_ARENA_MAX=2`, sleeps after 15 min idle (~45–60s cold start). | **$0/mo (Free)** |
| **Rate Limiter** | Redis Sorted Sets, Atomic Lua Sliding-Window (`rediss://`) | **Upstash Serverless Redis** | Serverless pay-as-you-go, 10,000 free commands/day, TLS encrypted, zero idle server cost. | **$0/mo (Free tier)** |
| **Database & Auth** | PostgreSQL 15, `pgvector`, Supabase Auth | **Supabase Cloud** | Managed database, RLS security, atomic stored procedures, built-in vector search. | **$0/mo (Free / Micro tier)** |
| **AI Inference** | Google Gemini `3.5-flash-lite`, `3.6-flash`, `gemini-embedding-2` | **Google Gemini API** | Ultra-cost-effective inference ($0.075 to $0.15 / 1M tokens), high speed, 1M context window. | **Usage-based** |
| **Payments** | Razorpay Standard Checkout, Payment Links & Webhooks | **Razorpay** | UPI, Credit/Debit cards, Netbanking, International cards. | **2% per transaction** |

**Total Fixed Infrastructure Cost:** **$0.00/month** on Render Free + Vercel Hobby + Upstash Free + Supabase Free *(note: Render Free sleeps after 15 min idle with a ~45–60s cold start; upgrade to always-on before heavy live Razorpay webhook traffic).*

---

## Part 1: Razorpay Setup & Credentials

You need **three credentials** from Razorpay:
1. `RAZORPAY_KEY_ID` (Public identifier, used by frontend modal & backend API)
2. `RAZORPAY_KEY_SECRET` (Private secret, used by backend to sign orders & verify checkout)
3. `RAZORPAY_WEBHOOK_SECRET` (Shared secret string, used by backend to authenticate asynchronous webhooks)

---

### Step 1.1: Create & Access Razorpay Account
1. Go to [https://dashboard.razorpay.com](https://dashboard.razorpay.com) and sign up or log in.
2. Complete initial email verification and business details.
3. In the top navbar or left sidebar, notice the toggle: **Test Mode** vs **Live Mode**.
   > **Tip**: Always start in **Test Mode**. Test Mode allows you to generate mock payments, test card declines, and test webhooks without real money or business KYC approval.

---

### Step 1.2: Generate API Key ID & Key Secret
1. In the left navigation menu, click **Account & Settings** (or the gear icon).
2. Under the **API Keys & Plugins** section, select **API Keys**.
3. Click the blue **Generate Key** (or **Generate Test Key**) button.
4. A popup will appear displaying:
   - **Key ID**: Starts with `rzp_test_...` (in test mode) or `rzp_live_...` (in live mode).
   - **Key Secret**: A 24-character random string (e.g. `w8K2x9...`).
5. **Download the Key Details file** or copy both strings immediately.
   > **Warning**: The `Key Secret` is displayed **only once**. If you navigate away without copying it, you will need to revoke it and generate a new key pair.

---

### Step 1.3: Configure Webhook & Webhook Secret
The webhook allows Razorpay to notify your backend asynchronously when a payment succeeds, ensuring users receive their subscription even if their browser crashes or closes during checkout.

1. In Razorpay Dashboard, go to **Account & Settings** -> **Webhooks** (under Developer Controls).
2. Click **+ Add New Webhook**.
3. Fill in the fields:
   - **Webhook URL**:
     - *For Production (Render)*: `https://<your-render-app>.onrender.com/api/v1/payments/razorpay/webhook`
     - *For Local Testing*: Use an ngrok URL e.g. `https://xxxx.ngrok-free.app/api/v1/payments/razorpay/webhook`
   - **Secret**: Create your own custom random alphanumeric string (32 characters recommended).
     - *Example command to generate one*: `openssl rand -hex 16`
     - Copy this exact secret — this is your `RAZORPAY_WEBHOOK_SECRET`.
   - **Alert Email**: Enter your developer email to receive failure notifications.
   - **Active Events**: Check the following checkboxes:
     - `payment.captured` *(Crucial: triggers immediate subscription fulfillment)*
     - `order.paid` *(Crucial: secondary trigger for order completion)*
     - `payment.failed` *(Optional: logs failed transactions)*
4. Click **Create Webhook**.

---

### Step 1.4: Razorpay Test Cards & Verification
When testing in **Test Mode**, use these details in the checkout modal:

| Field | Test Value |
| :--- | :--- |
| **Card Number** | `4111 1111 1111 1111` (Visa) or `5123 4567 8901 2346` (Mastercard) |
| **Expiry Date** | Any future date (e.g., `12/28`) |
| **CVV** | `123` |
| **OTP** | Any 4 or 6 digit number (e.g., `123456`) or click "Success" on Razorpay emulator |
| **UPI VPA** | `success@razorpay` |

---

## Part 2: Upstash Serverless Redis Setup

1. Sign up at [https://upstash.com](https://upstash.com).
2. Create a new Redis database:
   - **Name**: `traceclause-redis`
   - **Region**: Select the region closest to your Railway deployment (e.g. `us-east-1` or `ap-southeast-1`).
   - **Type**: Regional (Free).
   - **TLS**: Enabled (required for `rediss://`).
3. Under the **Connect** tab, copy the **`rediss://...`** connection string (Python / Redis URL).
   - Example: `rediss://default:YOUR_PASSWORD@YOUR_ENDPOINT.upstash.io:6379`
4. Set this string as `REDIS_URL` in your Railway environment variables.

---

## Part 3: Backend Deployment on Render Free

The backend runs Python `3.12.3` FastAPI (`0.141.1`) and hosts the background worker inside the FastAPI lifespan using `RUN_WORKER_IN_PROCESS=true` and `WORKER_CONCURRENCY=1` (tuned for Render Free's 512 MB RAM).

### Option A: One-Click Blueprint (`render.yaml`) — Recommended
1. Commit and push [`render.yaml`](../render.yaml) to your GitHub repo (`TraceClause-AI`).
2. In [Render Dashboard](https://dashboard.render.com), click **New +** → **Blueprint** → select **`TraceClause-AI`**.
3. Render automatically reads `render.yaml`, creates `traceclause-api` (Free Docker plan, `rootDir: backend`, `healthCheckPath: /api/v1/health/live`), and prompts you for the secret values below.

### Option B: Manual Docker Web Service
1. In [Render Dashboard](https://dashboard.render.com), click **New +** → **Web Service** → connect **`TraceClause-AI`**.
2. Configure:
   - **Name**: `traceclause-api`
   - **Root Directory**: `backend`
   - **Runtime**: `Docker`
   - **Instance Type**: `Free` (512 MB RAM)
   - **Health Check Path**: `/api/v1/health/live`

### Environment Variables in Render
Under the **Environment** tab, configure:

```env
ENVIRONMENT=production
PROJECT_NAME=TraceClause AI
VERSION=2.0.0
API_V1_STR=/api/v1
ALLOW_DEMO_AUTH=false
ALLOW_SYNCHRONOUS_ANALYSIS=false
SECRET_KEY=<generate via openssl rand -hex 32>
ALLOWED_ORIGINS=["https://your-app.vercel.app"]

# Worker & Polling Controls (512 MB RAM safe)
RUN_WORKER_IN_PROCESS=true
WORKER_CONCURRENCY=1
WORKER_IDLE_SLEEP_MINUTES=15
WORKER_IDLE_POLL_SECONDS=300
MALLOC_ARENA_MAX=2

# Upstash Serverless Redis + Render internal proxy CIDR
REDIS_URL=rediss://default:PASSWORD@ENDPOINT.upstash.io:6379
TRUSTED_PROXIES=["10.0.0.0/8","127.0.0.1","::1"]
MAX_REQUESTS_PER_MINUTE_PER_IP=30
FAIL_CLOSED_ON_REDIS_ERROR=true

# Google Gemini API
LLM_PROVIDER=gemini
GEMINI_API_KEY=AIzaSy...
GEMINI_FREE_MODEL=gemini-3.5-flash-lite
GEMINI_FREE_FALLBACK_MODEL=gemini-3-flash-preview
GEMINI_PAID_MODEL=gemini-3.6-flash
GEMINI_PAID_FALLBACK_MODEL=gemini-3.1-flash-lite

# Gemini Embeddings (1536-dim)
EMBEDDING_PROVIDER=gemini
GEMINI_EMBEDDING_MODEL=gemini-embedding-2
GEMINI_EMBEDDING_FALLBACK_MODEL=gemini-embedding-001

# Supabase DB & Auth
SUPABASE_URL=https://your-project.supabase.co
SUPABASE_PUBLISHABLE_KEY=sb_publishable_...
SUPABASE_SECRET_KEY=sb_secret_...
SUPABASE_JWKS_URL=https://your-project.supabase.co/auth/v1/.well-known/jwks.json

# Razorpay
RAZORPAY_KEY_ID=rzp_live_...
RAZORPAY_KEY_SECRET=your_secret_key
RAZORPAY_WEBHOOK_SECRET=your_webhook_secret
```

Click **Deploy**. Once live, copy your Render URL (e.g. `https://traceclause-api.onrender.com`) and verify:
- `https://<your-render-url>/api/v1/health/live` → `"status": "alive"`
- `https://<your-render-url>/api/v1/health/ready` → `"status": "ready"`

> **Important notes before go-live:**
> - Do **not** include inline `# comments` when pasting values into Render's Environment UI.
> - Frontend API timeouts are set to **70s** (`API_WAKE_TIMEOUT_MS`) so Render Free cold starts (~45–60s) don't fail the first request.
> - Ensure all 3 Supabase migrations (`20261105_production_master_hardening.sql`, `20261118_durable_ai_budget_and_fenced_cleanup.sql`, `20261124_fix_quota_reservations_status_constraint.sql`) have been applied.
> - Frontend uses Node.js `22` (`.node-version`, `package.json` `engines: >=22.0.0`, CI `22`).

---

## Part 4: Frontend Deployment on Vercel

The frontend compiles to static HTML/JS/CSS (`output: "export"`) and deploys cleanly on **Vercel** with security headers from [`../frontend/vercel.json`](../frontend/vercel.json).

### Step 4.1: Import GitHub Repo in Vercel
1. Log in to [vercel.com/dashboard](https://vercel.com/dashboard).
2. Click **Add New...** → **Project** → import **`aicodewithkaran/TraceClause-AI`**.
3. Set **Root Directory** to **`frontend`** (click **Edit** and select `frontend`).
4. Leave Framework Preset as **Next.js** (Build Command: `npm run build`, Output Directory: `out` or auto-detected).

### Step 4.2: Configure Frontend Environment Variables
Add these under **Environment Variables** (Production & Preview) — **do NOT wrap values in quotes** and **never add `RAZORPAY_KEY_SECRET`**:

| Variable Name | Value | Purpose |
| :--- | :--- | :--- |
| `NEXT_PUBLIC_API_URL` | `https://traceclause-api.onrender.com/api/v1` | Points frontend API calls to Render backend (`https://`, no trailing slash) |
| `NEXT_PUBLIC_SUPABASE_URL` | `https://your-project.supabase.co` | Supabase Authentication client URL |
| `NEXT_PUBLIC_SUPABASE_ANON_KEY` | `sb_publishable_...` | Supabase public publishable / `anon` key |
| `NEXT_PUBLIC_RAZORPAY_KEY_ID` | `rzp_live_...` | Optional public Razorpay key for checkout modal |

5. Click **Deploy**. Copy your clean URL (e.g., `https://traceclause.vercel.app`).

---

## Part 5: Connecting All Services & Verification

1. **Update Render CORS**: Ensure `ALLOWED_ORIGINS` in Render includes your Vercel domain (e.g. `["https://traceclause.vercel.app"]`).
2. **Update Supabase Auth URLs**: Set Site URL to `https://traceclause.vercel.app` and add `https://traceclause.vercel.app/**` to Redirect URLs.
3. **Update Razorpay Webhook URL**: Set Webhook URL in Razorpay Dashboard to `https://<your-render-app>.onrender.com/api/v1/payments/razorpay/webhook`.
4. **End-to-End Verification**:
   - Visit the frontend on Vercel.
   - Register or sign in via Supabase Auth (check terms checkbox).
   - Upload a test agreement (`.pdf` or `.docx`). The job will be submitted to the queue, wake the worker, chunk dynamically, analyze clauses using Gemini, and display the complete report.
   - Initiate a checkout via the Upgrade modal. Complete test payment with Razorpay test credentials.
   - Confirm subscription plan reflects immediately on user profile.
