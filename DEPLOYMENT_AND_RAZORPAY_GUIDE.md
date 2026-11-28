# TraceClause AI v2 — Production Deployment & Razorpay Integration Guide

This guide provides the complete, step-by-step roadmap to configure Razorpay payments, deploy the frontend to **Cloudflare Pages**, deploy the backend to **Railway Hobby**, configure **Upstash Serverless Redis**, connect all services, and verify the entire payment-to-entitlement pipeline for **<$20/month total infrastructure cost**.

---

## Architecture Overview

```mermaid
flowchart LR
    User["Client Browser"]
    Cloudflare["Frontend (Next.js 15 Static Export)<br/>Cloudflare Pages (Global CDN)"]
    Railway["Backend (FastAPI + Worker)<br/>Railway Hobby ($5/mo)"]
    Upstash["Upstash Serverless Redis<br/>TLS (rediss://)"]
    Supabase[("Supabase Cloud<br/>PostgreSQL + pgvector")]
    Gemini["Google Gemini API<br/>Models + Embeddings-2"]
    Razorpay["Razorpay Gateway<br/>Checkout & Webhooks"]

    User -->|"Visits App"| Cloudflare
    Cloudflare -->|"Auth & Sessions"| Supabase
    Cloudflare -->|"REST API Requests"| Railway
    Railway -->|"Rate Limiting (Lua)"| Upstash
    Railway -->|"SKIP LOCKED Queue"| Supabase
    Railway -->|"LLM & 1536-dim Embeddings"| Gemini
    User -->|"Pays via Modal"| Razorpay
    Razorpay -->|"Signature Verification"| Railway
    Razorpay -.->|"Async Webhook Event"| Railway
    Railway -->|"fulfill_purchase RPC"| Supabase
```

| Component | Technology | Recommended Host | Why | Cost Target |
| :--- | :--- | :--- | :--- | :--- |
| **Frontend** | Next.js 15 (Static HTML Export `output: "export"`), React 19, Tailwind CSS | **Cloudflare Pages** | Zero serverless execution cost, unlimited global CDN bandwidth, instant asset delivery. | **$0/mo (Free)** |
| **Backend & Worker** | FastAPI (Python 3.12), In-Process Worker Daemon (`RUN_WORKER_IN_PROCESS=true`), PyMuPDF | **Railway Hobby** | Consolidated single container ($5 base), handles memory spikes via `MALLOC_ARENA_MAX=2`, sleeps via `WORKER_IDLE_SLEEP_MINUTES=15`. | **~$5/mo** |
| **Rate Limiter** | Redis Sorted Sets, Atomic Lua Sliding-Window (`rediss://`) | **Upstash Serverless Redis** | Serverless pay-as-you-go, 10,000 free commands/day, TLS encrypted, zero idle server cost. | **$0/mo (Free tier)** |
| **Database & Auth** | PostgreSQL 15, `pgvector`, Supabase Auth | **Supabase Cloud** | Managed database, RLS security, atomic stored procedures, built-in vector search. | **$0/mo (Free / Micro tier)** |
| **AI Inference** | Google Gemini `3.5-flash-lite`, `3.6-flash`, `gemini-embedding-2` | **Google Gemini API** | Ultra-cost-effective inference ($0.075 to $0.15 / 1M tokens), high speed, 1M context window. | **Usage-based** |
| **Payments** | Razorpay Standard Checkout, Payment Links & Webhooks | **Razorpay** | UPI, Credit/Debit cards, Netbanking, International cards. | **2% per transaction** |

**Total Fixed Infrastructure Cost:** **~$5.00/month** (well below the $20/mo target).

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
     - *For Production (Railway)*: `https://<your-railway-app>.up.railway.app/api/v1/payments/razorpay/webhook`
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

## Part 3: Backend Deployment on Railway

The backend runs Python 3.12 FastAPI and hosts the background worker inside the FastAPI lifespan using `RUN_WORKER_IN_PROCESS=true`, minimizing resource costs to a single container.

### Step 3.1: Create Project in Railway
1. Log in to [Railway](https://railway.app).
2. Click **New Project** -> **Deploy from GitHub repo**.
3. Select `ScanShield_AI_v2`.
4. In **Settings**:
   - **Root Directory**: `backend`
   - **Build Command**: `pip install -r requirements.txt`
   - **Start Command**: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`

### Step 3.2: Configure Environment Variables in Railway
Under the **Variables** tab, configure:

```env
ENVIRONMENT=production
PROJECT_NAME="TraceClause AI"
VERSION="2.0.0"
API_V1_STR=/api/v1
ALLOW_DEMO_AUTH=false
ALLOW_SYNCHRONOUS_ANALYSIS=false
SECRET_KEY=<generate via openssl rand -hex 32>
ALLOWED_ORIGINS=["https://traceclause.pages.dev","https://yourcustomdomain.com","http://localhost:3000"]

# Worker & Polling Controls
RUN_WORKER_IN_PROCESS=true
WORKER_CONCURRENCY=2
WORKER_IDLE_SLEEP_MINUTES=15
WORKER_IDLE_POLL_SECONDS=300

# Memory Optimization
MALLOC_ARENA_MAX=2

# Upstash Serverless Redis
REDIS_URL=rediss://default:PASSWORD@ENDPOINT.upstash.io:6379
TRUSTED_PROXIES=["127.0.0.1","::1"]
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

5. Click **Deploy**. Once finished, copy the public URL provided by Railway (e.g., `https://traceclause-production.up.railway.app`).

---

## Part 4: Frontend Deployment on Cloudflare Pages

The frontend compiles to static HTML/JS/CSS with zero Node.js server overhead, deploying natively on Cloudflare Pages.

### Step 4.1: Connect GitHub Repo in Cloudflare
1. Log in to the [Cloudflare Dashboard](https://dash.cloudflare.com).
2. Go to **Workers & Pages** -> **Create application** -> **Pages** -> **Connect to Git**.
3. Select your repository (`ScanShield_AI_v2`).
4. Set build configuration:
   - **Framework preset**: `Next.js (Static HTML Export)`
   - **Build command**: `cd frontend && npm install && npm run build`
   - **Build output directory**: `frontend/out`
   - **Root directory**: `/` (or `frontend` if configured with build command `npm run build` and output `out`)

### Step 4.2: Configure Frontend Environment Variables
Add the following under **Environment variables** (Production):

| Variable Name | Value | Purpose |
| :--- | :--- | :--- |
| `NEXT_PUBLIC_API_URL` | `https://traceclause-production.up.railway.app/api/v1` | Points frontend API calls to Railway backend |
| `NEXT_PUBLIC_SUPABASE_URL` | `https://your-project.supabase.co` | Supabase Authentication client URL |
| `NEXT_PUBLIC_SUPABASE_ANON_KEY` | `sb_publishable_...` | Supabase public client authorization |
| `NEXT_PUBLIC_RAZORPAY_KEY_ID` | `rzp_live_...` | Public Razorpay key to open checkout modal |

5. Click **Save and Deploy**. Cloudflare Pages will build and deploy your application globally.

---

## Part 5: Connecting All Services & Verification

1. **Update Railway CORS**: Ensure `ALLOWED_ORIGINS` in Railway includes your Cloudflare Pages domain (e.g. `https://traceclause.pages.dev`).
2. **Update Razorpay Webhook URL**: Set Webhook URL in Razorpay Dashboard to `https://<your-railway-app>.up.railway.app/api/v1/payments/razorpay/webhook`.
3. **End-to-End Verification**:
   - Visit the frontend on Cloudflare Pages.
   - Register or sign in via Supabase Auth (check terms checkbox).
   - Upload a test agreement (`.pdf` or `.docx`). The job will be submitted to the queue, wake the worker in $<1\text{ms}$, chunk dynamically, analyze clauses using Gemini, and stream the complete report.
   - Initiate a checkout via the Upgrade modal. Complete test payment with Razorpay test credentials.
   - Confirm subscription plan reflects immediately on user profile.
