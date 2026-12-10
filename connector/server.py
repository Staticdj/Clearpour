"""
Idealpos web app - mobile dashboard (Overview, Flags, Ask) over the same mapping
the desktop tool uses. Read-only. Binds to localhost; put a Cloudflare Tunnel with
Access (login) in front for secure internet access. See README.

Run:        python server.py            (serves on 127.0.0.1:8080)
Add a user: python server.py adduser
Test DB:    python server.py check
"""
import os
import sys
import json
import time
import hashlib
import hmac
import secrets

CONFIG_PATH = os.environ.get("IDEALPOS_WEB_CONFIG", os.path.join(os.path.dirname(__file__), "config.json"))


def load_config():
    path = CONFIG_PATH
    if not os.path.exists(path):
        example = os.path.join(os.path.dirname(__file__), "config.example.json")
        if os.path.exists(example):
            print("=" * 60)
            print(" No config.json yet - run setup first to create it:")
            print("   double-click setup.bat  (or ClearpourSetup.exe)")
            print(" Starting with EXAMPLE settings for now - the database")
            print(" features won't work until you've run setup.")
            print("=" * 60)
            path = example
        else:
            raise SystemExit("No config.json found. Run setup.bat (or ClearpourSetup.exe) first.")
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


# ---- password hashing (PBKDF2) ----
def hash_password(password, salt=None, iterations=200000):
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), iterations)
    return {"salt": salt, "hash": dk.hex(), "iterations": iterations}


def verify_password(password, rec):
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"),
                             bytes.fromhex(rec["salt"]), int(rec.get("iterations", 200000)))
    return hmac.compare_digest(dk.hex(), rec["hash"])


# ---- CLI helpers (no web server needed) ----
def cli_adduser():
    import getpass
    name = input("New username: ").strip()
    pw = getpass.getpass("Password: ")
    if getpass.getpass("Password again: ") != pw:
        print("Passwords didn't match."); return
    rec = hash_password(pw)
    rec["username"] = name
    print("\nAdd this object to the \"users\" list in config.json:\n")
    print(json.dumps(rec, indent=2))


def cli_check():
    import db as dbmod
    cfg = load_config()
    d = dbmod.Db(cfg["db"])
    try:
        info = d.check()
        print("Connected OK:", info)
        if int(info.get("IdealposTables", 0)) < 2:
            print("WARNING: this doesn't look like the Idealpos transaction database.")
    except Exception as e:
        print("Connection FAILED:", e)


def _store_path():
    cfg = load_config()
    b = cfg.get("billing", {})
    return os.path.join(os.path.dirname(__file__), b.get("dbPath", "clearpour.db"))


def cli_comp():
    import store
    if len(sys.argv) < 3:
        print("Usage: python server.py comp <email>"); return
    email = sys.argv[2].strip().lower()
    path = _store_path(); store.init(path)
    acct = store.get_by_email(path, email)
    if not acct:
        acct = store.create_account(path, email, business="(comped)", comped=True)
    else:
        acct = store.mark_comped(path, email)
    print(f"Comped: {acct['email']} (status={acct['status']}). This account skips billing and always has access.")


def cli_accounts():
    import store
    path = _store_path(); store.init(path)
    rows = store.list_accounts(path)
    if not rows:
        print("No accounts yet."); return
    for a in rows:
        tag = " [COMPED]" if a["comped"] else ""
        print(f"{a['email']:32} {a['status']:10} venues={a['venues']} {a['business']}{tag}")


if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] in ("adduser", "check", "comp", "accounts"):
    {"adduser": cli_adduser, "check": cli_check, "comp": cli_comp, "accounts": cli_accounts}[sys.argv[1]]()
    sys.exit(0)


# ---- web app ----
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import JSONResponse, FileResponse, RedirectResponse
from starlette.middleware.sessions import SessionMiddleware
import uvicorn

import db as dbmod
import iqmap
import logic
import ask as askmod
import brief as briefmod
import pos as posmod
import store
import billing
import license as licensemod

CFG = load_config()
MAP, POS_PROFILE = posmod.resolve(CFG, os.path.dirname(__file__))
DB = dbmod.Db(CFG["db"])
DAY = int(CFG.get("dayStartHour", 4))
WEB_DIR = os.path.join(os.path.dirname(__file__), "web")

# ---- optional SaaS billing layer (off unless enabled in config) ----
BILLING = CFG.get("billing", {})
BILLING_ON = bool(BILLING.get("enabled"))
STORE_PATH = os.path.join(os.path.dirname(__file__), BILLING.get("dbPath", "clearpour.db"))
if BILLING_ON:
    store.init(STORE_PATH)
    billing.configure(CFG)

LICENSE_ON = bool(CFG.get("license", {}).get("enabled"))

DEFAULT_THR = {"VoidSale": 50, "Refund": 50, "ItemVoid": 250, "Discount": 250,
               "NoSale": 30, "OutlierX": 2.5, "MinSales": 200}


def thresholds():
    t = dict(DEFAULT_THR)
    t.update({k: float(v) for k, v in CFG.get("flags", {}).items() if k in DEFAULT_THR})
    return t


app = FastAPI(title="Idealpos Inquiry")
app.add_middleware(
    SessionMiddleware,
    secret_key=CFG.get("sessionSecret") or secrets.token_hex(32),
    https_only=bool(CFG.get("httpsOnly", True)),
    same_site="lax",
    max_age=int(CFG.get("sessionHours", 12)) * 3600,
)

_login_attempts = {}   # ip -> [timestamps]


def _rate_ok(ip):
    now = time.time()
    xs = [t for t in _login_attempts.get(ip, []) if now - t < 300]
    _login_attempts[ip] = xs
    return len(xs) < 10


def _require(request):
    u = request.session.get("user")
    if not u:
        raise HTTPException(status_code=401, detail="Not signed in")
    return u


def _require_entitled(request):
    """Like _require, but for SaaS account sessions also checks the subscription.
    Config-user logins (no account_email) and comped accounts always pass;
    this only gates paying/SaaS sessions, and only when billing is enabled."""
    u = _require(request)
    # connector-level licence check against the cloud (with offline grace)
    if LICENSE_ON:
        st = licensemod.state(CFG)
        if not st.get("entitled"):
            raise HTTPException(status_code=402,
                                detail=st.get("reason") or "Subscription inactive.")
    if BILLING_ON:
        email = request.session.get("account_email")
        if email:
            acct = store.get_by_email(STORE_PATH, email)
            if not billing.is_entitled(acct):
                raise HTTPException(status_code=402,
                                    detail="Your trial or subscription isn't active. Please update billing.")
    return u


def _args(request):
    q = request.query_params
    period = q.get("period", "Yesterday")
    venues = [v for v in q.getlist("venue") if v]
    locations = [l for l in q.getlist("location") if l]
    return period, venues, locations


@app.get("/")
def index():
    return FileResponse(os.path.join(WEB_DIR, "index.html"))


@app.get("/api/health")
def health():
    return {"ok": True}


@app.post("/api/login")
async def login(request: Request):
    ip = request.client.host if request.client else "?"
    if not _rate_ok(ip):
        raise HTTPException(status_code=429, detail="Too many attempts. Wait a few minutes.")
    _login_attempts.setdefault(ip, []).append(time.time())
    body = await request.json()
    name = (body.get("username") or "").strip()
    pw = body.get("password") or ""
    for rec in CFG.get("users", []):
        if rec.get("username", "").lower() == name.lower() and verify_password(pw, rec):
            request.session["user"] = rec["username"]
            return {"user": rec["username"]}
    raise HTTPException(status_code=401, detail="Wrong username or password")


@app.post("/api/logout")
def logout(request: Request):
    request.session.clear()
    return {"ok": True}


@app.get("/api/me")
def me(request: Request):
    return {"user": request.session.get("user"),
            "business": CFG.get("businessName", "Idealpos"),
            "askEnabled": bool(CFG.get("ai", {}).get("key"))}


@app.get("/api/license")
def license_state(request: Request):
    # ungated on purpose: the UI needs this to render the "subscription inactive"
    # prompt even when the app is otherwise blocked.
    if not LICENSE_ON:
        return {"enabled": False, "entitled": True}
    st = licensemod.state(CFG)
    st["enabled"] = True
    st["billingUrl"] = CFG.get("license", {}).get("cloudUrl", "")
    st.pop("lastCheckTs", None)
    st.pop("lastGoodTs", None)
    return st


@app.get("/api/venues")
def venues(request: Request):
    _require_entitled(request)
    q = MAP.get("lists", {}).get("venues")
    if not q:
        return {"venues": []}
    try:
        rows, _ = DB.query(q)
        return {"venues": [r.get("Venue") for r in rows if r.get("Venue")]}
    except Exception as e:
        return {"venues": [], "error": str(e)}


@app.get("/api/overview")
def overview(request: Request):
    _require_entitled(request)
    period, v, l = _args(request)
    try:
        return logic.overview(DB, MAP, period, v, l, DAY)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/flags")
def flags(request: Request):
    _require_entitled(request)
    period, v, l = _args(request)
    try:
        return logic.flags(DB, MAP, period, v, l, DAY, thresholds())
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/pos")
def pos_list(request: Request):
    _require_entitled(request)
    return {"active": POS_PROFILE.get("id"), "activeLabel": POS_PROFILE.get("label"),
            "profiles": posmod.list_profiles(os.path.dirname(__file__))}


@app.get("/api/brief")
def brief_route(request: Request):
    _require_entitled(request)
    # the brief defaults to the current week unless the caller asks otherwise
    q = request.query_params
    period = q.get("period", "This week")
    v = [x for x in q.getlist("venue") if x]
    l = [x for x in q.getlist("location") if x]
    try:
        return briefmod.build_brief(DB, MAP, CFG, period, v, l, DAY, thresholds())
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/ask")
async def ask_q(request: Request):
    _require_entitled(request)
    body = await request.json()
    question = (body.get("question") or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="Type a question.")
    period = body.get("period", "Yesterday")
    v = body.get("venues", []) or []
    l = body.get("locations", []) or []
    try:
        return askmod.ask(DB, MAP, CFG, question, period, v, l)
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ---- sign-up + Stripe billing (only meaningful when billing.enabled) ----
@app.get("/signup")
def signup_page():
    return FileResponse(os.path.join(WEB_DIR, "signup.html"))


@app.post("/api/signup")
async def api_signup(request: Request):
    if not BILLING_ON:
        raise HTTPException(status_code=400, detail="Sign-up isn't enabled on this install.")
    body = await request.json()
    email = (body.get("email") or "").strip().lower()
    business = (body.get("business") or "").strip()
    venues_n = int(body.get("venues") or 1)
    if not email or "@" not in email or not business:
        raise HTTPException(status_code=400, detail="Enter your venue name and a valid email.")
    store.create_account(STORE_PATH, email, business, venues_n)
    try:
        url = billing.create_checkout_session(CFG, email, venues_n)
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Payment setup error: {e}")
    if not url:
        raise HTTPException(status_code=500, detail="Billing isn't configured yet.")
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
            # record what we can now; the webhook confirms authoritatively
            fields = {"stripe_customer": getattr(sess, "customer", None)}
            sub = getattr(sess, "subscription", None)
            if sub is not None:
                fields.update({k: v for k, v in billing._sub_fields(sub).items() if v is not None})
            else:
                fields["status"] = "trialing"
            store.update(STORE_PATH, email, **{k: v for k, v in fields.items() if v is not None})
            request.session["account_email"] = email
            request.session["user"] = email
    return RedirectResponse("/")


@app.post("/api/stripe/webhook")
async def stripe_webhook(request: Request):
    payload = await request.body()
    sig = request.headers.get("stripe-signature", "")
    try:
        event = billing.parse_webhook(payload, sig, BILLING.get("webhookSecret"))
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Webhook verification failed: {e}")
    try:
        billing.apply_event(STORE_PATH, event)
    except Exception:
        pass
    return {"received": True}


@app.get("/api/account")
def api_account(request: Request):
    email = request.session.get("account_email")
    if not (BILLING_ON and email):
        return {"account": None}
    acct = store.get_by_email(STORE_PATH, email)
    if not acct:
        return {"account": None}
    return {"account": {"email": acct["email"], "business": acct["business"],
                        "status": acct["status"], "comped": bool(acct["comped"]),
                        "venues": acct["venues"], "trialEnd": acct["trial_end"],
                        "entitled": billing.is_entitled(acct)}}


if __name__ == "__main__":
    host = CFG.get("host", "127.0.0.1")
    port = int(CFG.get("port", 8080))
    print(f"Idealpos web app on http://{host}:{port}  (Ctrl+C to stop)")
    uvicorn.run(app, host=host, port=port)
