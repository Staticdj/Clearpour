# Deploying Clearpour (cloud layer) to Vercel

This folder is the **cloud layer** only: the landing page, sign-up, Stripe
Checkout + webhook, and the accounts database. It has **no POS/database access** —
reading a venue's on-prem SQL Server happens in the on-site connector (the
`idealpos-web` app), which runs on the venue's head-office PC, not on Vercel.

Why the split: Vercel runs in the cloud and can't reach a pub's on-premise SQL
Server, pyodbc won't build on its serverless runtime, and its filesystem is
ephemeral. So the cloud layer lives here; the data connector stays on-site.

## What's here
```
api/index.py     FastAPI app (Vercel serves this as one serverless function)
vercel.json      routes every request to api/index
store.py         accounts (Postgres via DATABASE_URL, or SQLite for local dev)
billing.py       Stripe Checkout + webhook + entitlement
web/             landing page + sign-up page
requirements.txt fastapi, stripe, psycopg, itsdangerous
```

## One-time setup
1. **Repo**: push this folder to a GitHub repo.
2. **Vercel**: New Project → Import the repo → Framework preset **Other**
   (Vercel detects Python from `requirements.txt` + `vercel.json`). Deploy.
3. **Database**: add **Vercel Postgres** (or Neon) to the project. Copy its
   connection string into the `DATABASE_URL` env var. (Without it the app falls
   back to an ephemeral `/tmp` SQLite that resets — fine for a first smoke test,
   not for real accounts.)
4. **Environment variables** (Project → Settings → Environment Variables):

   | Var | Value |
   |-----|-------|
   | `APP_BASE_URL` | your public URL, e.g. `https://clearpour.com.au` |
   | `STRIPE_SECRET_KEY` | `sk_test_...` first, then `sk_live_...` |
   | `STRIPE_PRICE_ID` | your recurring per-venue price `price_...` |
   | `STRIPE_WEBHOOK_SECRET` | `whsec_...` (from step 6) |
   | `TRIAL_DAYS` | `14` |
   | `SESSION_SECRET` | a long random string |
   | `DATABASE_URL` | your Postgres URL |
   | `RESEND_API_KEY` | `re_...` from resend.com (welcome emails) |
   | `MAIL_FROM` | e.g. `Clearpour <onboarding@clearpour.com.au>` |

   Email note: Resend only delivers to arbitrary recipients once your sending
   domain is verified. Until then set `MAIL_FROM` to `Clearpour <onboarding@resend.dev>`
   (sends to your own account email only). With no `RESEND_API_KEY`, sign-ups
   still work — they just don't get an email.

5. **Domain**: point `clearpour.com.au` at the Vercel project.
6. **Stripe webhook**: in Stripe → Developers → Webhooks, add an endpoint at
   `https://<your-domain>/api/stripe/webhook`, subscribe to
   `checkout.session.completed`, `customer.subscription.updated`,
   `customer.subscription.deleted`, `invoice.payment_failed`. Copy the signing
   secret into `STRIPE_WEBHOOK_SECRET` and redeploy.

## Test it
- Visit `/` → the landing page. Click **Start free trial** → `/signup`.
- Submit the form → you're sent to **Stripe Checkout** (use Stripe **test mode**
  and card `4242 4242 4242 4242`). Completing it starts a trialing subscription.
- `GET /api/health` shows whether you're on `postgres` or `sqlite`.
- The webhook flips the account to active/past_due/canceled as Stripe events fire.

## Licence checks for on-site connectors
Each account gets a licence key (minted on sign-up). The on-site connector calls
`GET /api/entitlement?key=<key>` and this cloud answers
`{entitled, status, business, trialEnd}` — always HTTP 200 so the connector can
tell "not paid" apart from a network error. The key is shown at `/api/account`
(and stored on the account row). The connector handles its own offline grace.

## Comped accounts (Golden Crown, internal)
Comping is an admin action against the accounts DB. Easiest: connect to the
Postgres and set `comped=1, status='comped'` for the email, or run the
`python server.py comp <email>` helper from the on-site app pointed at the same
`DATABASE_URL`.

## Local dev
```
pip install -r requirements.txt
uvicorn api.index:app --reload --port 8000
```
(uses `/tmp/clearpour.db` unless you set `DATABASE_URL`.)
