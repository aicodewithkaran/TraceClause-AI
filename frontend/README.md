# TraceClause AI — Frontend

Static Next.js application for **TraceClause AI**, deployed separately to **Cloudflare Pages** (`frontend/out/`).

## Verified Stack & Versions

| Tool / Package | Version | Notes |
| :--- | :--- | :--- |
| **Node.js** | `20.18.0` (`.node-version` / CI `20`) | Next.js `16.3.4` requires `>=20.9.0`; tested locally on `v24.20.0` |
| **Next.js** | `16.3.4` | App Router, Turbopack, `output: "export"` static build |
| **React / React DOM** | `19.2.8` | — |
| **TypeScript** | `5.9.3` (`^5`) | Strict typecheck via `npx tsc --noEmit` |
| **Tailwind CSS** | `3.4.17` | PostCSS `8.5.26`, Autoprefixer `10.5.4` |
| **Supabase Client** | `@supabase/supabase-js ^2.109.0` (installed `2.114.0`), `@supabase/ssr ^0.12.5` | Auth & session management |
| **HTTP & UI** | `axios ^1.20.0`, `framer-motion ^13.1.1`, `lucide-react ^1.39.0`, `clsx ^2.1.1`, `tailwind-merge ^3.6.0` | — |
| **Linting** | `eslint ^9`, `eslint-config-next 16.3.4` | — |

> **Cleanup note:** `@vercel/analytics` (`^2.0.1`) and `@vercel/speed-insights` (`^2.1.0`) remain in `package.json` and `src/app/layout.tsx` from an earlier Vercel deployment; they are not used on Cloudflare Pages.

## Local Development

```bash
cd frontend
npm install
cp .env.example .env.local
npm run dev
```

Open `http://localhost:3000`.

## Environment Variables (`.env.local` / Cloudflare Pages)

Only `NEXT_PUBLIC_*` variables belong in the frontend. **Never** add `RAZORPAY_KEY_SECRET` or Supabase service-role secrets here.

| Variable | Description |
| :--- | :--- |
| `NEXT_PUBLIC_API_URL` | FastAPI backend base URL (local: `http://localhost:8000/api/v1`; prod: `https://<your-render-app>.onrender.com/api/v1`) |
| `NEXT_PUBLIC_SUPABASE_URL` | Supabase project URL |
| `NEXT_PUBLIC_SUPABASE_ANON_KEY` | Supabase public anon/publishable key |
| `NEXT_PUBLIC_RAZORPAY_KEY_ID` | Optional public Razorpay Key ID (`PaymentModal` also receives `key_id` from the backend order response) |

## Scripts & Build

| Command | Purpose |
| :--- | :--- |
| `npm run dev` | Start Next.js dev server on `http://localhost:3000` |
| `npx tsc --noEmit` | Run TypeScript typecheck |
| `npm run lint` | Run ESLint |
| `npm run build` / `npm run pages:build` | Generate static export in `frontend/out/` for Cloudflare Pages |

## Deployment (Cloudflare Pages)

Configured via [`wrangler.jsonc`](wrangler.jsonc) (`pages_build_output_dir: "out"`), [`next.config.ts`](next.config.ts) (`output: "export"`, `images: { unoptimized: true }`), and [`public/_headers`](public/_headers).

See [`../docs/DEPLOYMENT_AND_RAZORPAY_GUIDE.md`](../docs/DEPLOYMENT_AND_RAZORPAY_GUIDE.md) for the full deployment guide.
