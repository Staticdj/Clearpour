"""
Phone-based login helpers: normalise Australian mobile numbers to E.164,
generate and hash one-time codes, and send them by SMS through Twilio.

The code is never stored in the clear - only an HMAC hash (peppered with
SESSION_SECRET) goes in the database. Twilio credentials come from env vars:
  TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, and one of
  TWILIO_FROM (a Twilio number, e.g. +61...) or TWILIO_MESSAGING_SERVICE_SID.
"""
import base64
import hashlib
import hmac
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

CODE_TTL = 600          # seconds a code is valid (10 min)
MAX_ATTEMPTS = 5        # wrong guesses before a code is dead
RESEND_GAP = 30         # seconds before a new code can be requested


def normalize_mobile(s):
    """Best-effort Australian mobile -> E.164 (+61...). Returns '' if clearly bad."""
    s = (s or "").strip()
    s = re.sub(r"[^\d+]", "", s)
    if not s:
        return ""
    if s.startswith("+"):
        digits = s[1:]
        return "+" + digits if digits.isdigit() else ""
    if s.startswith("0061"):
        return "+" + s[2:]
    if s.startswith("61") and len(s) >= 11:
        return "+" + s
    if s.startswith("0"):
        return "+61" + s[1:]
    if len(s) == 9 and s[0] == "4":     # 4xxxxxxxx without leading 0
        return "+61" + s
    return "+" + s if s.isdigit() else ""


def gen_code():
    return f"{secrets.randbelow(900000) + 100000:06d}"


def hash_code(mobile, code, pepper):
    return hmac.new((pepper or "clearpour").encode(),
                    f"{mobile}:{code}".encode(), hashlib.sha256).hexdigest()


def code_valid(row, mobile, code, pepper):
    """(ok, reason). Does not mutate; caller clears/bumps as needed."""
    if not row:
        return False, "no code"
    if int(row.get("expires") or 0) < int(time.time()):
        return False, "expired"
    if int(row.get("attempts") or 0) >= MAX_ATTEMPTS:
        return False, "too many attempts"
    if not hmac.compare_digest(row.get("code_hash") or "",
                               hash_code(mobile, code, pepper)):
        return False, "wrong code"
    return True, "ok"


def sms_configured(cfg):
    # We send only with an explicit From number (reliable). A Messaging Service
    # is intentionally not used - an empty sender pool silently fails (error 21704).
    t = cfg.get("twilio", {})
    return bool(t.get("sid") and t.get("token") and t.get("from"))


def send_code(cfg, to, code):
    """Send the login code by SMS. Returns (ok, message)."""
    t = cfg.get("twilio", {})
    if not sms_configured(cfg):
        return False, "SMS is not configured yet (Twilio keys missing)."
    body = f"Your Clearpour login code is {code}. It expires in 10 minutes."
    # Always send from the explicit number. We never use MessagingServiceSid:
    # an empty sender pool fails silently with error 21704.
    data = {"To": to, "Body": body, "From": t["from"]}
    url = f"https://api.twilio.com/2010-04-01/Accounts/{t['sid']}/Messages.json"
    req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode())
    auth = base64.b64encode(f"{t['sid']}:{t['token']}".encode()).decode()
    req.add_header("Authorization", "Basic " + auth)
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return (200 <= r.status < 300), f"sent ({r.status})"
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode()[:300]
        except Exception:
            detail = ""
        return False, f"Twilio error {e.code}: {detail}"
    except Exception as e:
        return False, f"Could not reach Twilio: {e}"
