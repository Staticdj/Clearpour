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
import json
import time
import base64
import hashlib
import random
import re
import secrets

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import FileResponse, RedirectResponse, HTMLResponse

from starlette.middleware.sessions import SessionMiddleware

import store
import relaybus
import billing
import mailer
import gaming_ingest as gi
import gaming_dashboard
import resend_inbound
import venues as venuelib
import auth_sms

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
    "resendWebhookSecret": _env("RESEND_WEBHOOK_SECRET"),
    "resendApiKey": _env("RESEND_API_KEY"),
    "sessionSecret": _env("SESSION_SECRET") or "clearpour-dev",
    "ownerMobile": _env("OWNER_MOBILE", "+61427963699"),
    "twilio": {
        "sid": _env("TWILIO_ACCOUNT_SID"),
        "token": _env("TWILIO_AUTH_TOKEN"),
        "from": _env("TWILIO_FROM"),
        "msgService": _env("TWILIO_MESSAGING_SERVICE_SID"),
    },
}
def _db_url():
    # CLEARPOUR_DB_URL is an explicit override we set by hand (e.g. a Neon pooled
    # connection string); it wins over any integration-provided var so we can
    # move databases without disconnecting the old integration. After that we
    # prefer the pooled standard Postgres string (best for serverless), skipping
    # any prisma+postgres:// (Accelerate) value our psycopg driver can't speak.
    # Falls back to an ephemeral SQLite file only when no Postgres var is present.
    for k in ("CLEARPOUR_DB_URL",
              # Neon via the Vercel integration, installed with a "NEON_DATABASE_URL"
              # env-var prefix -> its standard names get that prefix prepended.
              # *_DATABASE_URL / *_POSTGRES_URL are the pooled connection string.
              "NEON_DATABASE_URL_DATABASE_URL", "NEON_DATABASE_URL_POSTGRES_URL",
              "NEON_DATABASE_URL", "NEON_POSTGRES_URL",
              "DATABASE_URL_POOLED", "POSTGRES_URL",
              "DATABASE_URL", "PRISMA_DATABASE_URL"):
        v = os.environ.get(k)
        if v and v.startswith("postgres"):
            return v
    return "/tmp/clearpour.db"


STORE = _db_url()

try:
    store.init(STORE)
    store.user_seed_admin(STORE, CFG["ownerMobile"], "Owner")
    # Optionally seed the venue registry from CLEARPOUR_VENUES (comma-separated
    # names), so a fresh database has assignable venues before any data arrives.
    _seed_venues = _env("CLEARPOUR_VENUES", "")
    if _seed_venues:
        import venues as _vl
        for _nm in _seed_venues.split(","):
            _nm = _nm.strip()
            if _nm:
                _c, _disp = _vl.canonical(_nm)
                store.venue_register(STORE, _c, _nm)
except Exception:
    pass          # table may already exist / cold start; routes re-check
billing.configure(CFG)

app = FastAPI(title="Clearpour")
app.add_middleware(
    SessionMiddleware,
    secret_key=_env("SESSION_SECRET") or secrets.token_hex(32),
    # Persistent, sliding login: the cookie survives browser restarts and is
    # re-issued on every request, so it only lapses after 90 days without a
    # visit. Removing a user still locks them out at once (_current_user
    # re-checks the user table on each request); /logout ends it explicitly.
    https_only=True, same_site="lax", max_age=90 * 24 * 3600,
)


@app.get("/favicon.svg")
def favicon_svg():
    return FileResponse(os.path.join(WEB, "favicon.svg"), media_type="image/svg+xml")


@app.get("/favicon.ico")
def favicon_ico():
    return FileResponse(os.path.join(WEB, "favicon.svg"), media_type="image/svg+xml")


@app.get("/")
def landing():
    # Public marketing + pricing page with lead-capture (posts to /api/interest).
    # /login (and the dashboard behind it) are linked from it.
    return FileResponse(os.path.join(WEB, "landing.html"))


@app.post("/api/interest")
async def api_interest(request: Request):
    """Public lead capture from the coming-soon page."""
    if not store.rate_allow(STORE, f"interest:{_client_ip(request)}", 10, 3600):
        raise HTTPException(status_code=429, detail="Too many submissions. Try again later.")
    try:
        body = await request.json()
    except Exception:
        body = {}
    name = (body.get("name") or "").strip()[:120]
    email = (body.get("email") or "").strip()[:160]
    phone = (body.get("phone") or "").strip()[:40]
    venue = (body.get("venue") or "").strip()[:160]
    note = (body.get("note") or "").strip()[:1000]
    import re as _re
    if not name or not _re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        raise HTTPException(status_code=400, detail="Please enter your name and a valid email.")
    store.lead_add(STORE, secrets.token_hex(8), name, email, phone, venue, note)
    return {"ok": True}


@app.get("/leads")
def leads_page(request: Request):
    user = _current_user(request)
    if not user:
        return RedirectResponse("/login")
    if not _is_super(user):          # signups are platform-level: super-admin only
        return RedirectResponse("/dashboard")
    return FileResponse(os.path.join(WEB, "leads.html"))


@app.get("/api/leads")
def api_leads(request: Request):
    user = _current_user(request)
    if not _is_super(user):
        raise HTTPException(status_code=403, detail="Not permitted.")
    import datetime as _dt
    out = []
    for l in store.leads_list(STORE):
        out.append({"name": l["name"], "email": l["email"], "phone": l["phone"],
                    "venue": l["venue"], "note": l["note"],
                    "when": _dt.datetime.utcfromtimestamp(int(l["created"])).strftime("%Y-%m-%d %H:%M UTC")})
    return {"leads": out}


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
    # Header only: never accept the token in the URL, where it leaks into access
    # logs, browser history and referrers.
    sent = request.headers.get("x-clearpour-token", "")
    if not sent or sent != tok:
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
    sm = body.get("summary") or {}
    machines = body.get("machines") or []
    try:
        res = gi.store_day(
            STORE, venue_name, business_date, sm, machines,
            machine_count=body.get("machineCount") or len(machines),
            total_net=body.get("totalNet"), negative_count=body.get("negativeCount"),
            account=(body.get("account") or "").strip() or None)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Store error: {e}")
    return {"ok": True, **res}


@app.post("/api/gaming/ingest-pdf")
async def gaming_ingest_pdf(request: Request):
    """Universal front door for external feeds (Power Automate / email forward ->
    Resend inbound): accepts the two raw report PDFs and parses them server-side.
    Body: {account?, venue?, attachments:[{filename, contentBase64}]}."""
    _check_ingest_token(request)
    body = await request.json()
    atts = body.get("attachments") or []
    pdfs = {}
    for a in atts:
        kind = gi.classify(a.get("filename"))
        b64 = a.get("contentBase64") or a.get("content") or ""
        if kind and b64:
            try:
                pdfs[kind] = base64.b64decode(b64)
            except Exception:
                raise HTTPException(status_code=400, detail=f"Bad base64 for {a.get('filename')}")
    if "summary" not in pdfs or "clearance" not in pdfs:
        raise HTTPException(status_code=400,
                            detail="Need both report PDFs (Management Summary + Daily Meter Clearance).")
    try:
        res = gi.ingest_pdfs(STORE, pdfs["summary"], pdfs["clearance"],
                                        account=(body.get("account") or "").strip() or None,
                                        venue_hint=(body.get("venue") or "").strip() or None)
    except Exception as e:
        raise HTTPException(status_code=422, detail=f"Parse/store error: {e}")
    return {"ok": True, **res}


@app.post("/api/resend/inbound")
async def resend_inbound_webhook(request: Request):
    """Resend posts here when a forwarded Utopia email is received. Verify the
    Svix signature, pull the two report PDFs from their download URLs, parse and
    store. Returns 200 on success; logs a compact summary for observability."""
    raw = (await request.body()).decode("utf-8", "replace")
    secret = CFG.get("resendWebhookSecret")
    if not resend_inbound.verify_svix(secret, request.headers, raw):
        raise HTTPException(status_code=401, detail="Invalid webhook signature.")
    try:
        payload = json.loads(raw)
    except Exception:
        raise HTTPException(status_code=400, detail="Bad JSON.")
    etype = payload.get("type")
    if etype and "received" not in etype:
        return {"ok": True, "ignored": etype}
    summary = resend_inbound.summarize_payload(payload)
    print("[resend-inbound]", json.dumps(summary))
    # Webhooks carry attachment metadata only -> fetch content via the API.
    pdfs = {}
    eid = resend_inbound.email_id(payload)
    api_key = CFG.get("resendApiKey")
    fp = (api_key[:6] + "..." + str(len(api_key))) if api_key else "none"
    print("[resend-inbound] key fingerprint:", fp)
    if eid and api_key:
        try:
            pdfs = resend_inbound.fetch_attachments_api(eid, api_key, gi.classify)
        except Exception as e:
            body = ""
            try:
                import urllib.error as _ue
                if isinstance(e, _ue.HTTPError):
                    body = e.read().decode("utf-8", "replace")[:300]
            except Exception:
                pass
            print("[resend-inbound] attachments API error:", repr(e), "body:", body)
    # fallback: any download URLs embedded directly in the payload
    if "summary" not in pdfs or "clearance" not in pdfs:
        pdfs = {**resend_inbound.extract_pdfs(payload, gi.classify), **pdfs}
    if "summary" not in pdfs or "clearance" not in pdfs:
        print("[resend-inbound] missing PDFs:", json.dumps(
            {k: (len(v) if isinstance(v, bytes) else v) for k, v in pdfs.items()}))
        # 200 so Resend doesn't retry forever on a non-gaming email
        return {"ok": False, "reason": "both report PDFs not found", "got": list(pdfs.keys())}
    try:
        res = gi.ingest_pdfs(STORE, pdfs["summary"], pdfs["clearance"], account="golden-crown")
    except Exception as e:
        print("[resend-inbound] ingest error:", repr(e))
        raise HTTPException(status_code=500, detail=f"Ingest error: {e}")
    print("[resend-inbound] ingested", json.dumps(res))
    return {"ok": True, **res}


def _pos_store_one(d):
    venue_name = (d.get("venue") or d.get("venueName") or "").strip()
    bdate = (d.get("businessDate") or "").strip()
    if not venue_name or not bdate:
        return {"error": "venue and businessDate required", "venue": venue_name, "businessDate": bdate}
    raw = store.slugify(venue_name)
    canon, canon_name = venuelib.canonical(venue_name)
    extra = d.get("extra")
    if extra is not None and not isinstance(extra, str):
        extra = json.dumps(extra)
    row = {
        "canonical": canon, "venue_name": venue_name,
        "account": (d.get("account") or "").strip() or None,
        "sales_inc": d.get("salesInc"), "sales_ex": d.get("salesEx"),
        "transactions": d.get("transactions"), "avg_sale": d.get("avgSale"),
        "gp_pct": d.get("gpPct"), "sales_change": d.get("salesChange"),
        "txn_change": d.get("txnChange"), "flagged": d.get("flagged"),
        "high_flags": d.get("highFlags"), "extra": extra,
    }
    store.pos_upsert_day(STORE, raw, bdate, row)
    return {"venue": raw, "canonical": canon, "businessDate": bdate,
            "salesInc": d.get("salesInc")}


@app.post("/api/pos/ingest")
async def pos_ingest(request: Request):
    """The on-site connector POSTs per-venue daily POS summaries here (one or
    many). Token-protected; idempotent per venue-day."""
    _check_ingest_token(request)
    body = await request.json()
    days = body.get("days") if isinstance(body, dict) and "days" in body else [body]
    out = []
    for d in days:
        try:
            out.append(_pos_store_one(d))
        except Exception as e:
            out.append({"error": str(e), "businessDate": (d or {}).get("businessDate")})
    return {"ok": True, "count": len(out), "stored": out}


@app.get("/api/gaming/venues")
def gaming_venues(request: Request):
    # Reading data requires a signed-in user, never the connector token.
    if not _current_user(request):
        raise HTTPException(status_code=401, detail="Sign in required.")
    return {"venues": store.gaming_venues(STORE)}


@app.get("/api/gaming/summary")
def gaming_summary(request: Request):
    """Latest day + recent trend + ranked machines for a venue. Signed-in users
    only - this returns business data, so it is never token-accessible."""
    if not _current_user(request):
        raise HTTPException(status_code=401, detail="Sign in required.")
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


SESSION_REFRESH = 24 * 3600   # re-issue the login cookie at most once a day


def _current_user(request: Request):
    m = request.session.get("user_mobile")
    user = store.user_get(STORE, m) if m else None
    if user:
        # Touch the session so the cookie is re-sent with a fresh 90-day
        # Max-Age: active users stay signed in indefinitely.
        import time as _t
        now = int(_t.time())
        if now - int(request.session.get("ts") or 0) > SESSION_REFRESH:
            request.session["ts"] = now
    return user


# ---- roles & venue scoping ------------------------------------------------
# Roles: super_admin (all sites, creates owners), owner (own sites, adds
# managers), manager (one site). dash_user.venues holds canonical slugs, or '*'.
def _role(user):
    return (user or {}).get("role") or "manager"


def _is_super(user):
    # 'admin' is the legacy super role (pre-migration): never lock the owner out.
    return _role(user) in ("super_admin", "admin")


def _can_manage_users(user):
    return _role(user) in ("super_admin", "admin", "owner")


def _allowed_canon(user):
    """Set of canonical venue slugs the user may see, or None for ALL."""
    if not user:
        return set()
    v = (user.get("venues") or "").strip()
    if _is_super(user) or v == "*":
        return None
    return {s for s in v.split(",") if s}


def _all_canon_venues():
    """Every known canonical venue: declared in the registry plus any seen in
    stored gaming/POS data -> {slug: name}. The registry means venues are
    assignable before any data has arrived for them (e.g. a brand-new database)."""
    out = {}
    for r in store.venues_registered(STORE):
        out.setdefault(r["canon"], r["name"])
    for r in store.gaming_venues(STORE):
        c, name = venuelib.canonical(r.get("venue_name") or r["venue"])
        out.setdefault(c, name)
    for r in store.pos_venues(STORE):
        c = r.get("canonical") or venuelib.canonical(r.get("venue_name") or r["venue"])[0]
        _, name = venuelib.canonical(r.get("venue_name") or r["venue"])
        out.setdefault(c, name)
    return {c: n for c, n in out.items() if c not in venuelib.HIDDEN}


POS_SITES_KEY = "pos_site_names"   # relay_state key: connector's live Idealpos site list


def _connector_site_names():
    """Idealpos site names the connector last reported (cached from any 'venues'
    relay job). Lets scoped users resolve their venues even when no daily POS
    push has been stored yet (e.g. a fresh database)."""
    try:
        v = json.loads(store.state_get(STORE, POS_SITES_KEY) or "[]")
        return [s for s in v if isinstance(s, str) and s and not venuelib.is_hidden(s)]
    except Exception:
        return []


def _canon_to_pos_names(allowed_canon):
    """Map allowed canonical slugs -> the POS venue names the connector filters on.
    Sources: stored daily POS pushes, plus the connector's live site list."""
    names = set()
    for r in store.pos_venues(STORE):
        c = r.get("canonical") or venuelib.canonical(r.get("venue_name") or r["venue"])[0]
        if c in allowed_canon and c not in venuelib.HIDDEN:
            names.add(r.get("venue_name") or r["venue"])
    for site in _connector_site_names():
        if venuelib.canonical(site)[0] in allowed_canon:
            names.add(site)
    return names


def _scope_live_params(user, params):
    """Constrain a live job's `venues` to what the user may see. Never returns an
    empty list for a scoped user (empty == all on the connector), so a user with
    no resolvable venue gets a sentinel that matches nothing."""
    allowed = _allowed_canon(user)
    if allowed is None:
        return params  # super_admin: as requested (empty = all)
    names = _canon_to_pos_names(allowed)
    req = [v for v in params.get("venues", []) if v]
    use = [v for v in req if v in names] or sorted(names)
    params["venues"] = use or ["\x00no-venue"]
    return params


def _client_ip(request: Request):
    xff = request.headers.get("x-forwarded-for", "")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "?"


@app.get("/login")
def login_page():
    return FileResponse(os.path.join(WEB, "login.html"))


@app.post("/api/login/request")
async def api_login_request(request: Request):
    """Step 1: a registered user enters their mobile; we text them a code."""
    if not store.rate_allow(STORE, f"loginreq:{_client_ip(request)}", 20, 600):
        raise HTTPException(status_code=429, detail="Too many attempts. Try again in a few minutes.")
    try:
        body = await request.json()
    except Exception:
        body = {}
    mobile = auth_sms.normalize_mobile(body.get("mobile", ""))
    if not mobile:
        raise HTTPException(status_code=400, detail="Enter a valid mobile number.")
    user = store.user_get(STORE, mobile)
    if not user:
        # Don't reveal who is registered; generic message, no code sent.
        raise HTTPException(status_code=404,
                            detail="That number isn't registered. Ask your admin to add you.")
    existing = store.code_get(STORE, mobile)
    import time as _t
    if existing and (_t.time() - int(existing.get("created") or 0)) < auth_sms.RESEND_GAP:
        raise HTTPException(status_code=429,
                            detail="A code was just sent - wait a moment before trying again.")
    code = auth_sms.gen_code()
    store.code_set(STORE, mobile, auth_sms.hash_code(mobile, code, CFG["sessionSecret"]),
                   int(_t.time()) + auth_sms.CODE_TTL)
    ok, msg = auth_sms.send_code(CFG, mobile, code)
    if not ok:
        raise HTTPException(status_code=502, detail=f"Couldn't send the code: {msg}")
    return {"ok": True, "mobile": mobile}


@app.post("/api/login/verify")
async def api_login_verify(request: Request):
    """Step 2: user submits the code; on success we start their session."""
    if not store.rate_allow(STORE, f"loginver:{_client_ip(request)}", 30, 600):
        raise HTTPException(status_code=429, detail="Too many attempts. Try again in a few minutes.")
    try:
        body = await request.json()
    except Exception:
        body = {}
    mobile = auth_sms.normalize_mobile(body.get("mobile", ""))
    code = (body.get("code") or "").strip()
    row = store.code_get(STORE, mobile)
    ok, reason = auth_sms.code_valid(row, mobile, code, CFG["sessionSecret"])
    if not ok:
        if row and reason == "wrong code":
            store.code_bump(STORE, mobile)
        raise HTTPException(status_code=401, detail="Incorrect or expired code.")
    store.code_clear(STORE, mobile)
    user = store.user_get(STORE, mobile)
    if not user:
        raise HTTPException(status_code=404, detail="That number isn't registered.")
    request.session.clear()
    request.session["user_mobile"] = mobile
    return {"ok": True, "admin": _can_manage_users(user)}


@app.get("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login")


@app.get("/dashboard")
def dashboard(request: Request):
    """Main dashboard: the live POS app (Brief/Overview/Flags/Ask) mirrored from
    the on-site connector. Access requires a signed-in (phone-login) user."""
    if not _current_user(request):
        return RedirectResponse("/login")
    return FileResponse(os.path.join(WEB, "app.html"))


@app.get("/gaming")
def gaming_view(request: Request):
    """Server-rendered gaming + pushed-POS summary. Signed-in users only."""
    user = _current_user(request)
    if not user:
        return RedirectResponse("/login")
    key = ""  # the ingest token is never used for dashboard access anymore
    # Build the canonical venue list from both gaming and POS sources.
    gv = store.gaming_venues(STORE)
    pv = store.pos_venues(STORE)
    canon = {}
    for r in gv:
        c, name = venuelib.canonical(r.get("venue_name") or r["venue"])
        canon.setdefault(c, {"canonical": c, "name": name, "gaming": [], "pos": []})
        canon[c]["gaming"].append(r["venue"])
    for r in pv:
        c = r.get("canonical") or venuelib.canonical(r.get("venue_name") or r["venue"])[0]
        _, name = venuelib.canonical(r.get("venue_name") or r["venue"])
        canon.setdefault(c, {"canonical": c, "name": name, "gaming": [], "pos": []})
        canon[c]["pos"].append(r["venue"])
    # scope to the user's venues (owner/manager); super_admin sees all
    canon = {c: v for c, v in canon.items() if c not in venuelib.HIDDEN}
    allowed = _allowed_canon(user)
    if allowed is not None:
        canon = {c: v for c, v in canon.items() if c in allowed}
    canon_list = sorted(canon.values(), key=lambda v: v["name"])

    sel = request.query_params.get("venue")
    if sel not in canon:
        sel = canon_list[0]["canonical"] if canon_list else None

    gaming_days = gaming_latest = machines = None
    pos_days = pos_latest = None
    if sel:
        v = canon[sel]
        # gaming: merge days across any raw gaming slugs for this canonical venue
        gdays = []
        for raw in v["gaming"]:
            gdays += store.gaming_days(STORE, raw, 30)
        gdays.sort(key=lambda d: d["business_date"], reverse=True)
        gaming_days = gdays
        # pick the requested trading day (?date=YYYY-MM-DD), else the latest
        sel_date = request.query_params.get("date")
        gaming_latest = (next((d for d in gdays if d["business_date"] == sel_date), gdays[0])
                         if gdays else None)
        if gaming_latest:
            machines = store.gaming_machines(STORE, gaming_latest["venue"],
                                             gaming_latest["business_date"])
        pos_days = store.pos_days_by_canonical(STORE, sel, 30)
        pos_latest = pos_days[0] if pos_days else None

    html = gaming_dashboard.render(canon_list, sel, pos_latest, pos_days,
                                   gaming_latest, gaming_days, machines, key=key,
                                   admin=_can_manage_users(user))
    return HTMLResponse(html)


# ------------------------------------------------- user management (admin) ----
def _assignable_venues(user, known=None):
    """Canonical venues the caller may assign: all for super_admin, own for owner."""
    known = _all_canon_venues() if known is None else known
    allowed = _allowed_canon(user)
    if allowed is None:
        items = known
    else:
        items = {c: known.get(c, c.replace("-", " ").title()) for c in allowed}
    return [{"slug": c, "name": n} for c, n in sorted(items.items(), key=lambda kv: kv[1])]


def _manages(user, target):
    """Can `user` see/manage `target` (a dash_user row)?"""
    if _is_super(user):
        return True
    if _role(user) != "owner":
        return False
    if _role(target) != "manager":
        return False
    tv = {s for s in (target.get("venues") or "").split(",") if s}
    return bool(tv) and tv.issubset(_allowed_canon(user) or set())


@app.get("/users")
def users_page(request: Request):
    user = _current_user(request)
    if not user:
        return RedirectResponse("/login")
    if not _can_manage_users(user):
        return RedirectResponse("/dashboard")
    return FileResponse(os.path.join(WEB, "users.html"))


@app.get("/api/users")
def api_users_list(request: Request):
    user = _current_user(request)
    if not _can_manage_users(user):
        raise HTTPException(status_code=403, detail="Not permitted.")
    names = _all_canon_venues()

    now = int(time.time())

    def view(r):
        vs = "*" if (r.get("venues") or "") == "*" else [s for s in (r.get("venues") or "").split(",") if s]
        ls = int(r.get("last_seen") or 0)
        return {"name": r["name"], "mobile": r["mobile"], "role": r["role"],
                "venues": vs,
                "venueNames": "All sites" if vs == "*" else ", ".join(names.get(s, s) for s in vs),
                "online": bool(ls) and (now - ls) < ONLINE_WINDOW,
                "lastSeen": ls}

    rows = [r for r in store.users_list(STORE) if _is_super(user) or r["mobile"] == user["mobile"] or _manages(user, r)]
    return {"users": [view(r) for r in rows], "me": user["mobile"],
            "myRole": _role(user), "canCreateOwner": _is_super(user),
            "assignable": _assignable_venues(user, known=names)}


@app.post("/api/users")
async def api_users_add(request: Request):
    user = _current_user(request)
    if not _can_manage_users(user):
        raise HTTPException(status_code=403, detail="Not permitted.")
    try:
        body = await request.json()
    except Exception:
        body = {}
    name = (body.get("name") or "").strip()
    mobile = auth_sms.normalize_mobile(body.get("mobile", ""))
    if not name or not mobile:
        raise HTTPException(status_code=400, detail="Name and a valid mobile are required.")

    want_role = body.get("role")
    req_venues = [v for v in (body.get("venues") or []) if v]
    assignable = {v["slug"] for v in _assignable_venues(user)}

    if _is_super(user):
        role = want_role if want_role in ("owner", "manager") else "manager"
    else:  # owner can only add managers, within their own venues
        role = "manager"
    bad = [v for v in req_venues if v not in assignable]
    if bad:
        raise HTTPException(status_code=403, detail="You can only assign your own venues.")
    if not req_venues:
        raise HTTPException(status_code=400, detail="Assign at least one venue.")
    # don't let anyone edit an existing user they don't manage (e.g. the super_admin)
    existing = store.user_get(STORE, mobile)
    if existing and not _manages(user, existing) and existing["mobile"] != user["mobile"]:
        raise HTTPException(status_code=403, detail="You can't modify that user.")
    store.user_add(STORE, mobile, name, role, req_venues)
    return {"ok": True, "mobile": mobile}


@app.get("/api/venues")
def api_venues_list(request: Request):
    user = _current_user(request)
    if not _can_manage_users(user):
        raise HTTPException(status_code=403, detail="Not permitted.")
    reg = {r["canon"] for r in store.venues_registered(STORE)}
    names = _all_canon_venues()
    allowed = _allowed_canon(user)
    out = []
    for c, n in sorted(names.items(), key=lambda kv: kv[1]):
        if allowed is not None and c not in allowed:
            continue
        out.append({"slug": c, "name": n, "registered": c in reg})
    return {"venues": out, "canEdit": _is_super(user)}


@app.post("/api/venues")
async def api_venues_add(request: Request):
    user = _current_user(request)
    if not _is_super(user):
        raise HTTPException(status_code=403, detail="Only the super-admin can add venues.")
    try:
        body = await request.json()
    except Exception:
        body = {}
    name = (body.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Enter a venue name.")
    canon, _disp = venuelib.canonical(name)
    store.venue_register(STORE, canon, name)
    return {"ok": True, "slug": canon, "name": name}


@app.post("/api/venues/delete")
async def api_venues_del(request: Request):
    user = _current_user(request)
    if not _is_super(user):
        raise HTTPException(status_code=403, detail="Only the super-admin can remove venues.")
    try:
        body = await request.json()
    except Exception:
        body = {}
    slug = (body.get("slug") or "").strip()
    if slug:
        store.venue_unregister(STORE, slug)
    return {"ok": True}


# ---- manager-noted events (feed into the Manager's Brief) ----
def _event_visible(user, canon):
    """A '' (all-venue) event is visible to everyone; a venue event only to users
    who can see that venue."""
    allowed = _allowed_canon(user)
    return (not canon) or (allowed is None) or (canon in allowed)


@app.get("/api/events")
def api_events_list(request: Request):
    user = _current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Sign in required.")
    names = _all_canon_venues()
    allowed = _allowed_canon(user)
    out = []
    for e in store.events_list(STORE):
        c = e.get("canon") or ""
        if not _event_visible(user, c):
            continue
        out.append({"id": e["id"], "date": e.get("date"), "title": e.get("title"),
                    "note": e.get("note"), "venue": c,
                    "venueName": names.get(c, c) if c else "All venues"})
    venues = [{"slug": c, "name": n} for c, n in sorted(names.items(), key=lambda kv: kv[1])
              if allowed is None or c in allowed]
    return {"events": out, "venues": venues}


@app.post("/api/events")
async def api_events_add(request: Request):
    user = _current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Sign in required.")
    try:
        body = await request.json()
    except Exception:
        body = {}
    title = (body.get("title") or "").strip()
    date = (body.get("date") or "").strip()
    canon = (body.get("venue") or "").strip()
    note = (body.get("note") or "").strip()
    if not title or not date:
        raise HTTPException(status_code=400, detail="A title and date are required.")
    if canon and not _event_visible(user, canon):
        raise HTTPException(status_code=403, detail="That venue isn't yours to add events for.")
    eid = secrets.token_hex(6)
    store.event_add(STORE, eid, canon, date, title, note)
    return {"ok": True, "id": eid}


@app.post("/api/events/delete")
async def api_events_del(request: Request):
    user = _current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Sign in required.")
    try:
        body = await request.json()
    except Exception:
        body = {}
    eid = (body.get("id") or "").strip()
    e = store.event_get(STORE, eid) if eid else None
    if e and _event_visible(user, e.get("canon") or ""):
        store.event_delete(STORE, eid)
    return {"ok": True}


def _brief_gaming(allowed):
    """Latest stored gaming day per in-scope venue, for the brief context."""
    out = []
    for r in store.gaming_venues(STORE):
        c, name = venuelib.canonical(r.get("venue_name") or r["venue"])
        if allowed is not None and c not in allowed:
            continue
        days = store.gaming_days(STORE, r["venue"], 1)
        if days:
            d = days[0]
            out.append({"venue": name, "date": d["business_date"],
                        "net": d.get("gross_profit"), "turnover": d.get("turnover")})
    return out


def _brief_events(allowed):
    """Upcoming manager-noted events in scope, for the brief context."""
    today = time.strftime("%Y-%m-%d")
    names = _all_canon_venues()
    out = []
    for e in store.events_list(STORE):
        c = e.get("canon") or ""
        if c and allowed is not None and c not in allowed:
            continue
        if (e.get("date") or "") < today:
            continue
        out.append({"date": e.get("date"), "title": e.get("title"),
                    "note": e.get("note"), "venue": names.get(c, "") if c else ""})
    return out


@app.post("/api/users/delete")
async def api_users_delete(request: Request):
    user = _current_user(request)
    if not _can_manage_users(user):
        raise HTTPException(status_code=403, detail="Not permitted.")
    try:
        body = await request.json()
    except Exception:
        body = {}
    mobile = auth_sms.normalize_mobile(body.get("mobile", ""))
    if mobile == user["mobile"]:
        raise HTTPException(status_code=400, detail="You can't remove your own account.")
    target = store.user_get(STORE, mobile)
    if not target:
        return {"ok": True}
    if not _manages(user, target):
        raise HTTPException(status_code=403, detail="You can't remove that user.")
    store.user_delete(STORE, mobile)
    store.code_clear(STORE, mobile)
    return {"ok": True}


# =========================================================================
# Live relay: the dashboard enqueues a request; the on-site connector runs it
# against the live Idealpos DB and posts the result back. This makes the cloud
# dashboard show exactly what the on-site app shows (Brief/Overview/Flags/Ask).
# =========================================================================
RELAY_FRESH = 45        # seconds; connector considered online if seen within this
ONLINE_WINDOW = 150     # seconds; a dash user is "online" if seen within this
                        # (the dashboard pings /api/ping every ~60s while open)


def _connector_online():
    ls = relaybus.last_seen(STORE)
    import time as _t
    return bool(ls and (_t.time() - int(ls.get("updated") or 0)) < RELAY_FRESH)


def _connector_caps():
    ls = relaybus.last_seen(STORE)
    try:
        return json.loads(ls["v"]) if ls and ls.get("v") else {}
    except Exception:
        return {}


def _poll_host(request: Request):
    """Identify the polling connector: its PC name (sent by connectors from
    2026-12-21 on) plus the address it polls from. Older connectors send no
    name, so the address still tells two of them apart."""
    name = re.sub(r"[^A-Za-z0-9._ -]", "", request.query_params.get("host", ""))[:64].strip()
    ip = _client_ip(request)[:64]
    return {"id": hashlib.sha1(f"{name}|{ip}".encode()).hexdigest()[:16],
            "name": name, "ip": ip}


def _connectors_online():
    """Connectors that polled within RELAY_FRESH, newest first."""
    hs = relaybus.hosts(STORE, RELAY_FRESH)
    hs.sort(key=lambda h: -int(h.get("updated") or 0))
    return [{"name": h.get("name") or "", "ip": h.get("ip") or ""} for h in hs]


# ---- connector side (ingest-token auth) ----
@app.get("/api/relay/poll")
def relay_poll(request: Request):
    """The on-site connector calls this every few seconds: records a heartbeat
    (+ capabilities) and claims any pending jobs to run."""
    _check_ingest_token(request)
    caps = {"askEnabled": request.query_params.get("askEnabled") in ("1", "true", "yes")}
    hot = relaybus.heartbeat(STORE, json.dumps(caps), host=_poll_host(request))
    # Old jobs are tiny and harmless; sweeping them on every poll is a wasted DB
    # operation. Clean up roughly 1 poll in 40 - plenty to keep the table small.
    if random.random() < 0.025:
        relaybus.cleanup(STORE)
    jobs = relaybus.claim(STORE, limit=10)
    # hot: a dashboard is open, so the connector should keep polling fast
    return {"jobs": [{"id": j["id"], "kind": j["kind"],
                      "params": json.loads(j["params"] or "{}")} for j in jobs],
            "hot": bool(hot)}


@app.post("/api/relay/result")
async def relay_result(request: Request):
    _check_ingest_token(request)
    try:
        body = await request.json()
    except Exception:
        body = {}
    jid = body.get("id")
    if not jid:
        raise HTTPException(status_code=400, detail="Missing job id.")
    if body.get("error") is not None:
        relaybus.result(STORE, jid, error=body.get("error"))   # failures are never cached
    else:
        res = body.get("result")
        if (isinstance(res, dict) and set(res) == {"venues"}
                and isinstance(res["venues"], list)):
            # non-trading sites (head office) never reach the venue picker
            res = {"venues": [s for s in res["venues"]
                              if not (isinstance(s, str) and venuelib.is_hidden(s))]}
        job = relaybus.result(STORE, jid, result=json.dumps(res))
        # Keep overview/flags answers for a while so a repeat of the same
        # request (another manager, a refresh) is answered without the relay.
        if job and job.get("kind") in CACHEABLE:
            try:
                params = json.loads(job.get("params") or "{}")
                relaybus.cache_set(STORE, _cache_key(job["kind"], params),
                                   json.dumps(res), _cache_ttl(params))
            except Exception:
                pass
        # A 'venues' job result is the connector's Idealpos site list: remember it
        # so scoped users' venue filters resolve without a stored POS push.
        if (isinstance(res, dict) and set(res) == {"venues"}
                and isinstance(res["venues"], list)):
            sites = sorted({s for s in res["venues"] if isinstance(s, str) and s})
            if sites:
                try:
                    store.state_set(STORE, POS_SITES_KEY, json.dumps(sites))
                except Exception:
                    pass
    return {"ok": True}


# ---- dashboard side (session auth) ----
# Answers that are safe to reuse for identical requests. Params are already
# scoped to the user's venues, so identical params mean identical data.
CACHEABLE = {"overview", "flags"}
LIVE_PERIODS = {"Today", "This week", "This month"}   # still changing
CACHE_TTL_LIVE = 60
CACHE_TTL_PAST = 900


def _cache_key(kind, params):
    raw = kind + "|" + json.dumps(params, sort_keys=True, separators=(",", ":"))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:24]


def _cache_ttl(params):
    return CACHE_TTL_LIVE if params.get("period") in LIVE_PERIODS else CACHE_TTL_PAST


def _enqueue(kind, params, fresh=False):
    relaybus.mark_viewing(STORE)        # someone is waiting: connector, poll fast
    if kind in CACHEABLE and not fresh:
        hit = relaybus.cache_get(STORE, _cache_key(kind, params))
        if hit:
            try:
                return {"cached": True, "result": json.loads(hit),
                        "online": _connector_online()}
            except Exception:
                pass
    jid = secrets.token_hex(8)
    relaybus.enqueue(STORE, jid, kind, json.dumps(params))
    return {"jobId": jid, "online": _connector_online()}


def _fresh(request: Request):
    return request.query_params.get("fresh") in ("1", "true")


def _live_params(request: Request):
    q = request.query_params
    return {"period": q.get("period", "Yesterday"),
            "venues": [v for v in q.getlist("venue") if v],
            "locations": [l for l in q.getlist("location") if l]}


@app.post("/api/ping")
def api_ping(request: Request):
    """Presence heartbeat: the dashboard calls this periodically while open so the
    super-admin can see who is currently online. Cheap single UPDATE."""
    user = _current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Sign in required.")
    try:
        store.user_touch(STORE, user["mobile"])
    except Exception:
        pass
    return {"ok": True}


@app.get("/api/live/me")
def live_me(request: Request):
    user = _current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Sign in required.")
    try:
        store.user_touch(STORE, user["mobile"])   # mark online on dashboard load
    except Exception:
        pass
    # The page calls this on load and every 20s while open: keep the connector
    # in fast polling so the next click doesn't wait out its idle interval.
    relaybus.mark_viewing(STORE)
    caps = _connector_caps()
    allowed = _allowed_canon(user)
    conns = _connectors_online()
    return {"user": user["name"], "mobile": user["mobile"],
            "role": _role(user),
            "admin": _is_super(user),              # legacy flag some UI still reads
            "isSuper": _is_super(user),
            "canManageUsers": _can_manage_users(user),
            "venues": "*" if allowed is None else sorted(allowed),
            "business": "Clearpour",
            "askEnabled": bool(caps.get("askEnabled")),
            "connectorOnline": _connector_online(),
            # how many connectors are answering; names/addresses for the
            # super-admin only (they share one token, so >1 is a misconfig)
            "connectorCount": len(conns),
            "connectors": conns if _is_super(user) else []}


@app.get("/api/live/venues")
def live_venues(request: Request):
    user = _current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Sign in required.")
    allowed = _allowed_canon(user)
    if allowed is None:
        # super_admin: the full live list. Answer at once from the connector's
        # last-reported site list (saved by relay_result) and queue a refresh;
        # waiting on the relay alone can outlast the page's timeout when the
        # connector is in its slow idle poll.
        job = _enqueue("venues", {})
        cached = _connector_site_names()
        if cached:
            return {"direct": True, "venues": cached, "online": job["online"]}
        return job
    # scoped user: return only their venues (POS names the connector uses)
    names = sorted(_canon_to_pos_names(allowed))
    return {"direct": True, "venues": names}


@app.get("/api/live/overview")
def live_overview(request: Request):
    user = _current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Sign in required.")
    return _enqueue("overview", _scope_live_params(user, _live_params(request)),
                    fresh=_fresh(request))


@app.get("/api/live/flags")
def live_flags(request: Request):
    user = _current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Sign in required.")
    return _enqueue("flags", _scope_live_params(user, _live_params(request)),
                    fresh=_fresh(request))


@app.get("/api/live/brief")
def live_brief(request: Request):
    user = _current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Sign in required.")
    p = _scope_live_params(user, _live_params(request))
    p["period"] = request.query_params.get("period", "This week")
    allowed = _allowed_canon(user)
    p["gaming"] = _brief_gaming(allowed)      # whole-venue: POS + gaming
    p["events"] = _brief_events(allowed)      # manager-noted events
    return _enqueue("brief", p)


@app.post("/api/live/ask")
async def live_ask(request: Request):
    user = _current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Sign in required.")
    try:
        body = await request.json()
    except Exception:
        body = {}
    p = _scope_live_params(user, {"venues": body.get("venues", []) or [],
                                  "locations": body.get("locations", []) or []})
    p["question"] = (body.get("question") or "").strip()
    p["period"] = body.get("period", "Yesterday")
    return _enqueue("ask", p)


@app.get("/api/live/result/{job_id}")
def live_result(request: Request, job_id: str):
    if not _current_user(request):
        raise HTTPException(status_code=401, detail="Sign in required.")
    j = relaybus.get(STORE, job_id)
    if not j:
        return {"status": "unknown", "online": _connector_online()}
    if j["status"] == "done":
        return {"status": "done", "result": json.loads(j["result"] or "null")}
    if j["status"] == "error":
        return {"status": "error", "error": j.get("error") or "Failed on the connector."}
    return {"status": "pending", "online": _connector_online()}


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
