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
import base64
import secrets

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import FileResponse, RedirectResponse, HTMLResponse

from starlette.middleware.sessions import SessionMiddleware

import store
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
    store.user_seed_admin(STORE, CFG["ownerMobile"], "Owner")
except Exception:
    pass          # table may already exist / cold start; routes re-check
billing.configure(CFG)

app = FastAPI(title="Clearpour")
app.add_middleware(
    SessionMiddleware,
    secret_key=_env("SESSION_SECRET") or secrets.token_hex(32),
    https_only=True, same_site="lax", max_age=12 * 3600,
)


@app.get("/favicon.svg")
def favicon_svg():
    return FileResponse(os.path.join(WEB, "favicon.svg"), media_type="image/svg+xml")


@app.get("/favicon.ico")
def favicon_ico():
    return FileResponse(os.path.join(WEB, "favicon.svg"), media_type="image/svg+xml")


@app.get("/")
def landing():
    # Public "coming soon" page for now. The real marketing page is index.html;
    # restore it here when ready. /login (and the dashboard behind it) still work.
    return FileResponse(os.path.join(WEB, "construction.html"))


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
    if user["role"] != "admin":
        return RedirectResponse("/dashboard")
    return FileResponse(os.path.join(WEB, "leads.html"))


@app.get("/api/leads")
def api_leads(request: Request):
    user = _current_user(request)
    if not user or user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admins only.")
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


def _current_user(request: Request):
    m = request.session.get("user_mobile")
    return store.user_get(STORE, m) if m else None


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
    return {"ok": True, "admin": user["role"] == "admin"}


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
        gaming_latest = gdays[0] if gdays else None
        if gaming_latest:
            machines = store.gaming_machines(STORE, gaming_latest["venue"],
                                             gaming_latest["business_date"])
        pos_days = store.pos_days_by_canonical(STORE, sel, 30)
        pos_latest = pos_days[0] if pos_days else None

    html = gaming_dashboard.render(canon_list, sel, pos_latest, pos_days,
                                   gaming_latest, gaming_days, machines, key=key,
                                   admin=(user["role"] == "admin"))
    return HTMLResponse(html)


# ------------------------------------------------- user management (admin) ----
@app.get("/users")
def users_page(request: Request):
    user = _current_user(request)
    if not user:
        return RedirectResponse("/login")
    if user["role"] != "admin":
        return RedirectResponse("/dashboard")
    return FileResponse(os.path.join(WEB, "users.html"))


@app.get("/api/users")
def api_users_list(request: Request):
    user = _current_user(request)
    if not user or user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admins only.")
    rows = store.users_list(STORE)
    return {"users": [{"name": r["name"], "mobile": r["mobile"], "role": r["role"]}
                      for r in rows],
            "me": user["mobile"]}


@app.post("/api/users")
async def api_users_add(request: Request):
    user = _current_user(request)
    if not user or user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admins only.")
    try:
        body = await request.json()
    except Exception:
        body = {}
    name = (body.get("name") or "").strip()
    mobile = auth_sms.normalize_mobile(body.get("mobile", ""))
    role = "admin" if body.get("role") == "admin" else "user"
    if not name or not mobile:
        raise HTTPException(status_code=400, detail="Name and a valid mobile are required.")
    store.user_add(STORE, mobile, name, role)
    return {"ok": True, "mobile": mobile}


@app.post("/api/users/delete")
async def api_users_delete(request: Request):
    user = _current_user(request)
    if not user or user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admins only.")
    try:
        body = await request.json()
    except Exception:
        body = {}
    mobile = auth_sms.normalize_mobile(body.get("mobile", ""))
    if mobile == user["mobile"]:
        raise HTTPException(status_code=400, detail="You can't remove your own admin account.")
    store.user_delete(STORE, mobile)
    store.code_clear(STORE, mobile)
    return {"ok": True}


# =========================================================================
# Live relay: the dashboard enqueues a request; the on-site connector runs it
# against the live Idealpos DB and posts the result back. This makes the cloud
# dashboard show exactly what the on-site app shows (Brief/Overview/Flags/Ask).
# =========================================================================
RELAY_FRESH = 45        # seconds; connector considered online if seen within this


def _connector_online():
    ls = store.relay_last_seen(STORE)
    import time as _t
    return bool(ls and (_t.time() - int(ls.get("updated") or 0)) < RELAY_FRESH)


def _connector_caps():
    ls = store.relay_last_seen(STORE)
    try:
        return json.loads(ls["v"]) if ls and ls.get("v") else {}
    except Exception:
        return {}


# ---- connector side (ingest-token auth) ----
@app.get("/api/relay/poll")
def relay_poll(request: Request):
    """The on-site connector calls this every few seconds: records a heartbeat
    (+ capabilities) and claims any pending jobs to run."""
    _check_ingest_token(request)
    caps = {"askEnabled": request.query_params.get("askEnabled") in ("1", "true", "yes")}
    store.relay_heartbeat(STORE, json.dumps(caps))
    store.relay_cleanup(STORE)
    jobs = store.relay_claim(STORE, limit=10)
    return {"jobs": [{"id": j["id"], "kind": j["kind"],
                      "params": json.loads(j["params"] or "{}")} for j in jobs]}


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
        store.relay_result(STORE, jid, error=body.get("error"))
    else:
        store.relay_result(STORE, jid, result=json.dumps(body.get("result")))
    return {"ok": True}


# ---- dashboard side (session auth) ----
def _enqueue(kind, params):
    jid = secrets.token_hex(8)
    store.relay_enqueue(STORE, jid, kind, json.dumps(params))
    return {"jobId": jid, "online": _connector_online()}


def _live_params(request: Request):
    q = request.query_params
    return {"period": q.get("period", "Yesterday"),
            "venues": [v for v in q.getlist("venue") if v],
            "locations": [l for l in q.getlist("location") if l]}


@app.get("/api/live/me")
def live_me(request: Request):
    user = _current_user(request)
    if not user:
        raise HTTPException(status_code=401, detail="Sign in required.")
    caps = _connector_caps()
    return {"user": user["name"], "mobile": user["mobile"],
            "admin": user["role"] == "admin", "business": "Clearpour",
            "askEnabled": bool(caps.get("askEnabled")),
            "connectorOnline": _connector_online()}


@app.get("/api/live/venues")
def live_venues(request: Request):
    if not _current_user(request):
        raise HTTPException(status_code=401, detail="Sign in required.")
    return _enqueue("venues", {})


@app.get("/api/live/overview")
def live_overview(request: Request):
    if not _current_user(request):
        raise HTTPException(status_code=401, detail="Sign in required.")
    return _enqueue("overview", _live_params(request))


@app.get("/api/live/flags")
def live_flags(request: Request):
    if not _current_user(request):
        raise HTTPException(status_code=401, detail="Sign in required.")
    return _enqueue("flags", _live_params(request))


@app.get("/api/live/brief")
def live_brief(request: Request):
    if not _current_user(request):
        raise HTTPException(status_code=401, detail="Sign in required.")
    p = _live_params(request)
    p["period"] = request.query_params.get("period", "This week")
    return _enqueue("brief", p)


@app.post("/api/live/ask")
async def live_ask(request: Request):
    if not _current_user(request):
        raise HTTPException(status_code=401, detail="Sign in required.")
    try:
        body = await request.json()
    except Exception:
        body = {}
    return _enqueue("ask", {"question": (body.get("question") or "").strip(),
                            "period": body.get("period", "Yesterday"),
                            "venues": body.get("venues", []) or [],
                            "locations": body.get("locations", []) or []})


@app.get("/api/live/result/{job_id}")
def live_result(request: Request, job_id: str):
    if not _current_user(request):
        raise HTTPException(status_code=401, detail="Sign in required.")
    j = store.relay_get(STORE, job_id)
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
