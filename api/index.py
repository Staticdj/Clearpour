"""
Clearpour cloud app - the Vercel-hosted layer: landing page, sign-up, Stripe
Checkout + webhook, and accounts. NO POS/database access lives here (that's the
on-site connector). Vercel serves this whole FastAPI app as one serverless
function (see vercel.json); `app` below is the ASGI entrypoint.

Configuration is via environment variables (set them in the Vercel dashboard):
  APP_BASE_URL          e.g. https://clearpour.com.au
  STRIPE_SECRET_KEY     sk_live_... or sk_test_...
  STRIPE_PRICE_ID       price_...  (recurring, per venue)
  STRIPE_WEBHOOK_SECRET whsec_...
  TRIAL_DAYS            14
  SESSION_SECRET        a long random string
  DATABASE_URL          Postgres URL (Vercel Postgres / Neon). Falls back to a
                        /tmp SQLite file for local dev only (ephemeral on Vercel).
"""
import os
import sys
import secrets

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import FileResponse, RedirectResponse
from starlette.middleware.sessions import SessionMiddleware

import store
import billing
import mailer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(ROOT, "web")


def _env(k, d=None):
    return os.environ.get(k, d)


CFG = {
    "appBaseUrl": _env("APP_BASE_URL", ""),
    "billing": {
        "enabled": True,
        "secretKey": _env("STRIPE_SECRET_KEY"),
        "priceId": _env("STRIPE_PRICE_ID"),
        "webhookSecret": _env("STRIPE_WEBHOOK_SECRET"),
        "trialDays": int(_env("TRIAL_DAYS", "14")),
    },
    "mail": {
        "apiKey": _env("RESEND_API_KEY"),
        "from": _env("MAIL_FROM", "Clearpour <onboarding@resend.dev>"),
    },
    "ingestToken": _env("GAMING_INGEST_TOKEN"),
}
def _db_url():
    # Prefer the pooled standard Postgres string (best for serverless). Skip any
    # prisma+postgres:// (Accelerate) value - our psycopg driver can't speak it.
    # Falls back to an ephemeral SQLite file only when no Postgres var is present.
    for k in ("DATABASE_URL_POOLED", "POSTGRES_URL", "DATABASE_URL", "PRISMA_DATABASE_URL"):
        v = os.environ.get(k)
        if v and v.startswith("postgres"):
            return v
    return "/tmp/clearpour.db"


STORE = _db_url()

try:
    store.init(STORE)
except Exception:
    pass          # table may already exist / cold start; routes re-check
billing.configure(CFG)

app = FastAPI(title="Clearpour")
app.add_middleware(
    SessionMiddleware,
    secret_key=_env("SESSION_SECRET") or secrets.token_hex(32),
    https_only=True, same_site="lax", max_age=12 * 3600,
)


@app.get("/")
def landing():
    return FileResponse(os.path.join(WEB, "index.html"))


@app.get("/signup")
def signup_page():
    return FileResponse(os.path.join(WEB, "signup.html"))


@app.get("/api/health")
def health():
    return {"ok": True, "store": "postgres" if "://" in STORE else "sqlite"}


@app.post("/api/signup")
async def api_signup(request: Request):
    body = await request.json()
    email = (body.get("email") or "").strip().lower()
    business = (body.get("business") or "").strip()
    venues_n = int(body.get("venues") or 1)
    if not email or "@" not in email or not business:
        raise HTTPException(status_code=400, detail="Enter your venue name and a valid email.")
    store.create_account(STORE, email, business, venues_n)
    try:
        url = billing.create_checkout_session(CFG, email, venues_n)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Payment setup error: {e}")
    if not url:
        raise HTTPException(status_code=500, detail="Billing isn't configured. Set the Stripe env vars.")
    return {"url": url}


@app.get("/billing/return")
def billing_return(request: Request):
    sid = request.query_params.get("session_id")
    if not sid:
        return RedirectResponse("/signup")
    try:
        sess = billing.retrieve_checkout(sid)
    except Exception:
        sess = None
    if sess:
        email = (getattr(sess, "client_reference_id", None)
                 or getattr(sess, "customer_email", None) or "").lower()
        if email:
            fields = {"stripe_customer": getattr(sess, "customer", None)}
            sub = getattr(sess, "subscription", None)
            if sub is not None:
                fields.update({k: v for k, v in billing._sub_fields(sub).items() if v is not None})
            else:
                fields["status"] = "trialing"
            store.update(STORE, email, **{k: v for k, v in fields.items() if v is not None})
            request.session["account_email"] = email
    # land the new customer on the welcome / onboarding screen
    return RedirectResponse("/welcome")


@app.get("/welcome")
def welcome_page():
    return FileResponse(os.path.join(WEB, "welcome.html"))


@app.post("/api/stripe/webhook")
async def stripe_webhook(request: Request):
    payload = await request.body()
    sig = request.headers.get("stripe-signature", "")
    try:
        event = billing.parse_webhook(payload, sig, CFG["billing"]["webhookSecret"])
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Webhook verification failed: {e}")
    try:
        touched = billing.apply_event(STORE, event)
    except Exception:
        touched = None
    # send the welcome + licence-key email once, when a checkout completes
    if touched and event.get("type") == "checkout.session.completed":
        try:
            acct = store.get_by_email(STORE, touched)
            if acct and not acct.get("welcomed") and acct.get("license_key"):
                if mailer.send_welcome(CFG, acct):
                    store.update(STORE, touched, welcomed=1)
        except Exception:
            pass
    return {"received": True}


@app.get("/api/account")
def api_account(request: Request):
    email = request.session.get("account_email")
    acct = store.get_by_email(STORE, email) if email else None
    if not acct:
        return {"account": None}
    return {"account": {"email": acct["email"], "business": acct["business"],
                        "status": acct["status"], "comped": bool(acct["comped"]),
                        "venues": acct["venues"], "trialEnd": acct["trial_end"],
                        "licenseKey": acct.get("license_key"),
                        "entitled": billing.is_entitled(acct)}}


def _check_ingest_token(request: Request):
    tok = CFG.get("ingestToken")
    if not tok:
        raise HTTPException(status_code=503, detail="Gaming ingest not configured (set GAMING_INGEST_TOKEN).")
    sent = request.headers.get("x-clearpour-token") or request.query_params.get("token", "")
    if sent != tok:
        raise HTTPException(status_code=401, detail="Bad or missing ingest token.")


@app.post("/api/gaming/ingest")
async def gaming_ingest(request: Request):
    """Machine-to-machine: the daily feeder POSTs one venue-day of parsed gaming
    data (summary totals + machine lines). Idempotent - re-posting the same day
    overwrites it. Protected by the shared GAMING_INGEST_TOKEN."""
    _check_ingest_token(request)
    body = await request.json()
    venue_name = (body.get("venue") or body.get("venueName") or "").strip()
    business_date = (body.get("businessDate") or "").strip()
    if not venue_name or not business_date:
        raise HTTPException(status_code=400, detail="venue and businessDate are required.")
    venue = store.slugify(venue_name)
    sm = body.get("summary") or {}
    machines = body.get("machines") or []
    row = {
        "venue_name": venue_name,
        "account": (body.get("account") or "").strip() or None,
        "turnover": sm.get("turnover"), "total_wins": sm.get("totalWins"),
        "gross_profit": sm.get("grossProfit"), "net_profit": sm.get("netProfit"),
        "hold_pct": sm.get("holdPct"), "clearance": sm.get("clearance"),
        "payouts": sm.get("payouts"), "banking_figure": sm.get("bankingFigure"),
        "net_banked": sm.get("netBanked"), "cash_in": sm.get("cashIn"),
        "ticket_in": sm.get("ticketIn"), "ticket_out": sm.get("ticketOut"),
        "machine_count": body.get("machineCount") or len(machines),
        "total_net": body.get("totalNet"),
        "negative_count": body.get("negativeCount"),
    }
    try:
        store.gaming_upsert_day(STORE, venue, business_date, row)
        store.gaming_replace_machines(STORE, venue, business_date, machines)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Store error: {e}")
    gross = sm.get("grossProfit")
    reconciles = (gross is not None and row["total_net"] is not None
                  and abs(row["total_net"] - gross) <= 0.05)
    return {"ok": True, "venue": venue, "businessDate": business_date,
            "machineCount": row["machine_count"], "totalNet": row["total_net"],
            "reconciles": reconciles}


@app.get("/api/gaming/venues")
def gaming_venues(request: Request):
    _check_ingest_token(request)
    return {"venues": store.gaming_venues(STORE)}


@app.get("/api/gaming/summary")
def gaming_summary(request: Request):
    """Latest day + recent trend + ranked machines for a venue. Powers the
    dashboard gaming panel and the Manager's Brief gaming lines."""
    _check_ingest_token(request)
    venue = request.query_params.get("venue", "")
    try:
        days_n = int(request.query_params.get("days", "30"))
    except ValueError:
        days_n = 30
    if not venue:
        vs = store.gaming_venues(STORE)
        if not vs:
            return {"venue": None, "days": [], "latest": None, "machines": []}
        venue = vs[0]["venue"]
    days = store.gaming_days(STORE, venue, days_n)
    latest = days[0] if days else None
    machines = store.gaming_machines(STORE, venue, latest["business_date"]) if latest else []
    return {
        "venue": venue,
        "venueName": latest["venue_name"] if latest else None,
        "latest": latest,
        "days": days,
        "machines": machines,
        "top": machines[:5],
        "bottom": list(reversed(machines[-5:])) if len(machines) >= 5 else list(reversed(machines)),
    }


@app.get("/api/entitlement")
def api_entitlement(request: Request):
    """Machine-to-machine check the on-site connector calls with its licence key.
    No session; the key is the credential. Always 200 so the connector can tell
    'not entitled' apart from a network error."""
    key = request.query_params.get("key", "")
    acct = store.get_by_license(STORE, key)
    if not acct:
        return {"entitled": False, "reason": "unknown licence key"}
    return {"entitled": billing.is_entitled(acct),
            "status": acct["status"],
            "business": acct["business"],
            "trialEnd": acct["trial_end"]}
