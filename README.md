# Clearpour

Venue-intelligence for Idealpos + gaming venues. Managers get a phone dashboard
that combines live POS (bar/food) with gaming, plus a daily plain-English brief.

- **Live demo / app:** https://clearpour.vercel.app
- **Repo:** `Staticdj/Clearpour` — push to `main` auto-deploys to Vercel.

---

## Architecture (how the pieces fit)

```
 Venue PC (on-site)                    Cloud (Vercel)                 Managers
 ┌───────────────────┐   STOMP/relay   ┌──────────────────┐  phone    ┌────────┐
 │ connector/        │ ───────────────▶│ api/index.py     │◀──────────│ /login │
 │  reads Idealpos   │   push + poll   │  FastAPI app     │  dashboard │ (SMS)  │
 │  SQL, pushes POS  │                 │  Neon Postgres   │           └────────┘
 └───────────────────┘                 │  Upstash Redis   │
                                        │  (relay queue)   │
 Gaming reports ──Outlook fwd──▶ Resend ─inbound webhook─▶ │ (parses + stores) │
                                        └──────────────────┘
```

- **Cloud app** (`api/index.py` + the top-level `*.py` modules): the FastAPI
  server. Runs on Vercel; the ASGI app is `api.index:app`.
- **Connector** (`connector/`): a separate Python app that runs on each venue's
  PC, reads the live Idealpos SQL database, and talks to the cloud. Has its own
  `README.md`, `requirements.txt` and installer notes. One instance per venue.
- **Gaming feed:** venue emails the Utopia gaming report → Outlook forwards it to
  a Resend inbound address → webhook (`resend_inbound.py`) parses the PDF and
  stores it. See `gaming_*.py`.

## Repo layout

| Path | What it is |
|---|---|
| `api/index.py` | FastAPI app — all routes (auth, dashboard, gaming, users, events, billing, webhooks) |
| `store.py` | Data layer — works on Postgres (prod) or SQLite (local fallback) |
| `relaybus.py` | Relay queue + connector heartbeat (Redis when configured, else Postgres) |
| `gaming_*.py` | Gaming ingest, parsing (Utopia PDFs) and the gaming dashboard page |
| `resend_inbound.py` | Inbound email webhook that drives the gaming feed |
| `auth_sms.py` | Phone + SMS one-time-code login (Twilio) |
| `billing.py` | Stripe subscription plumbing |
| `venues.py` | Canonical venue name mapping (gaming ↔ POS) |
| `web/` | Static pages: `landing.html`, `app.html` (dashboard), `login.html`, `users.html`, … |
| `connector/` | On-site Idealpos connector (separate app — see its own README) |

## Run the cloud app locally

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pip install uvicorn
export SESSION_SECRET=dev-secret
export OWNER_MOBILE=+61400000000          # your login; seeded as super-admin
uvicorn api.index:app --reload
# open http://127.0.0.1:8000
```

With no database env set, `store.py` falls back to a local SQLite file
(`/tmp/clearpour.db`), so it runs with just the two vars above. SMS login needs
Twilio vars (below) — without them, codes can't be sent, so for pure local UI
work use the SQLite DB and read the code from the server log if you wire one in.

## Environment variables

Set in Vercel → Project → Settings → Environment Variables (prod). For local dev
only `SESSION_SECRET` + `OWNER_MOBILE` are required.

| Var | Purpose |
|---|---|
| `CLEARPOUR_DB_URL` | Postgres connection string (Neon). Checked first; falls back to `NEON_DATABASE_URL_*`, `POSTGRES_URL`, then SQLite |
| `SESSION_SECRET` | Signs sessions + hashes login codes |
| `OWNER_MOBILE` | Seeded super-admin login (E.164, e.g. `+61427…`) |
| `TWILIO_ACCOUNT_SID` / `TWILIO_AUTH_TOKEN` / `TWILIO_FROM` | SMS login |
| `KV_REST_API_URL` / `KV_REST_API_TOKEN` | Upstash Redis for the relay queue |
| `RESEND_API_KEY` / `RESEND_WEBHOOK_SECRET` | Inbound gaming-email pipeline |
| `GAMING_INGEST_TOKEN` | Shared secret for `POST /api/gaming/ingest` |
| `STRIPE_SECRET_KEY` / `STRIPE_PRICE_ID` / `STRIPE_WEBHOOK_SECRET` | Billing |
| `CLEARPOUR_VENUES` | Optional comma-separated venue names to seed the registry |
| `APP_BASE_URL` / `TRIAL_DAYS` / `MAIL_FROM` | Misc config |

## Deploy

Push to `main` → Vercel builds and deploys automatically. There is no separate
build step; `requirements.txt` + `api/index.py` are all Vercel needs.

The **connector** is deployed separately onto each venue PC (zip of the
`connector/` folder). See `connector/README.md`.

## Roadmap — before selling to outside customers

Current build runs the owner's own venues well. Still needed for external, paying
customers (highest priority first):

1. **Per-tenant isolation** — wall off each customer's data + secrets; per-customer
   connector tokens. (Biggest architectural change — decide row-level vs
   database-per-tenant first.)
2. **Self-serve connector install** — signed installer, auto-config, auto-update;
   retire the manual zip.
3. **Onboarding flow** — create account → site → owner → issue connector token.
4. **Billing wired end-to-end** — Stripe plans, trials, dunning (plumbing exists).
5. **Connector health alerts** — detect a site going dark.
6. **Legal** — Terms, Privacy, data-processing; reseller agreement.

See the pricing/go-to-market one-pager for the full picture.
