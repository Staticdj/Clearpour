"""
Transactional email for Clearpour (via Resend).

Sends the welcome email with the licence key when a sign-up completes. This is
the durable copy of the key - the Welcome web page is only shown while the
browser session is alive, so the email is what a customer keeps.

Config (env vars, read into CFG['mail']):
  RESEND_API_KEY   re_...   (from resend.com)
  MAIL_FROM        e.g. "Clearpour <onboarding@clearpour.com.au>"

Guarded: with no API key it no-ops and returns False, so the app never fails a
webhook just because email isn't configured yet. Note: Resend only delivers to
arbitrary addresses once your sending domain is verified; until then it can send
to your own account email via onboarding@resend.dev.
"""
import json

try:
    import requests
except Exception:                      # pragma: no cover
    requests = None

RESEND_URL = "https://api.resend.com/emails"


def _welcome_html(account, key, base):
    business = account.get("business") or "your venue"
    return f"""\
<!DOCTYPE html><html><body style="margin:0;background:#FBF7F1;font-family:Inter,Arial,sans-serif;color:#17110E">
<div style="max-width:520px;margin:0 auto;padding:28px 20px">
  <div style="font-size:20px;font-weight:700;margin-bottom:18px">
    <span style="color:#17110E">Clear</span><span style="color:#C2560F">pour</span>
  </div>
  <div style="background:#fff;border:1px solid #E8E0D5;border-radius:16px;padding:24px;margin-bottom:14px">
    <h1 style="font-size:24px;margin:0 0 6px">Welcome to Clearpour 🎉</h1>
    <p style="color:#6B5E50;margin:0 0 16px">{business} is set up. Your <b>14-day free trial</b> is active — you won't be charged until it ends, and you can cancel anytime before then.</p>
    <div style="font-size:12px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:#C2560F;margin-bottom:8px">Your licence key</div>
    <div style="font-family:Menlo,Consolas,monospace;font-size:14px;background:#1A1410;color:#F6EFE6;border-radius:10px;padding:13px;word-break:break-all">{key}</div>
    <p style="font-size:12.5px;color:#6B5E50;margin:9px 0 0">Keep this safe — your on-site connector uses it to confirm you're a paid account.</p>
  </div>
  <div style="background:#fff;border:1px solid #E8E0D5;border-radius:16px;padding:24px">
    <div style="font-size:12px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;color:#C2560F;margin-bottom:10px">Get connected</div>
    <p style="margin:0 0 10px"><b>1.</b> Install the Clearpour connector on your venue's head-office PC.</p>
    <p style="margin:0 0 10px"><b>2.</b> Enter your licence key above, then your POS server and a read-only login.</p>
    <p style="margin:0"><b>3.</b> Add your managers — they open Clearpour on their phones.</p>
  </div>
  <p style="color:#6B5E50;font-size:12.5px;text-align:center;margin-top:16px">Need a hand? Just reply to this email and we'll help you get connected.</p>
</div></body></html>"""


def send_welcome(cfg, account):
    """Send the welcome + licence-key email. Returns True on success."""
    m = cfg.get("mail", {})
    api, frm = m.get("apiKey"), m.get("from")
    to, key = account.get("email"), account.get("license_key")
    if not (requests and api and frm and to and key):
        return False
    base = (cfg.get("appBaseUrl") or "").rstrip("/")
    body = {"from": frm, "to": [to],
            "subject": "Welcome to Clearpour — your licence key",
            "html": _welcome_html(account, key, base)}
    try:
        r = requests.post(RESEND_URL, timeout=15,
                          headers={"Authorization": "Bearer " + api,
                                   "Content-Type": "application/json"},
                          data=json.dumps(body))
        return r.status_code in (200, 201)
    except Exception:
        return False
