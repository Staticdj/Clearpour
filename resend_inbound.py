"""
Resend inbound email handling for the gaming feed.

Flow: the Utopia "Global Eye" daily email is auto-forwarded (Outlook rule) to a
Resend receiving address. Resend parses it and POSTs an `email.received` webhook
to /api/resend/inbound. This module verifies the Svix signature, pulls the two
report PDFs (ManageSumm + DlyMtrClrnce) from their temporary download URLs, and
hands them to gaming_ingest for parsing + storage.

Signature verification is Svix's scheme, implemented with stdlib (no svix dep):
  signed = f"{svix_id}.{svix_timestamp}.{raw_body}"
  sig    = base64( HMAC_SHA256( key = b64decode(secret after 'whsec_'), signed ) )
  the svix-signature header is space-separated "v1,<b64sig>" entries; match any.
"""
import base64
import hashlib
import hmac
import json
import time
import urllib.request

# Identify this client honestly. urllib's default User-Agent is rejected by
# Resend's API edge; a descriptive app UA is the standard, correct thing to send.
UA = "Clearpour-Connector/1.0 (+https://clearpour.vercel.app)"


def verify_svix(secret, headers, raw_body, tolerance=300):
    """Return True if the webhook signature is valid. `headers` is a case-
    insensitive-ish dict-like; we read the svix-* headers."""
    if not secret:
        return False
    svix_id = headers.get("svix-id") or headers.get("webhook-id")
    svix_ts = headers.get("svix-timestamp") or headers.get("webhook-timestamp")
    svix_sig = headers.get("svix-signature") or headers.get("webhook-signature")
    if not (svix_id and svix_ts and svix_sig):
        return False
    try:
        if abs(time.time() - int(svix_ts)) > tolerance:
            return False
    except (TypeError, ValueError):
        return False
    key = secret.split("_", 1)[1] if "_" in secret else secret
    try:
        key_bytes = base64.b64decode(key)
    except Exception:
        key_bytes = key.encode()
    signed = f"{svix_id}.{svix_ts}.{raw_body}".encode()
    expected = base64.b64encode(hmac.new(key_bytes, signed, hashlib.sha256).digest()).decode()
    for part in svix_sig.split():
        # each is "v1,<signature>"
        _, _, sig = part.partition(",")
        if sig and hmac.compare_digest(sig, expected):
            return True
    return False


# fields an attachment object might carry a download URL under
_URL_FIELDS = ("content_url", "download_url", "url", "href", "contentUrl", "downloadUrl")
_NAME_FIELDS = ("filename", "name", "fileName")


def _attachments(payload):
    """Find the attachments list wherever Resend puts it in the payload."""
    data = payload.get("data") or {}
    for holder in (data, data.get("email") or {}, payload):
        atts = holder.get("attachments")
        if isinstance(atts, list) and atts:
            return atts
    return []


def _att_name(a):
    for f in _NAME_FIELDS:
        if a.get(f):
            return a[f]
    return ""


def _att_url(a):
    for f in _URL_FIELDS:
        if a.get(f):
            return a[f]
    return None


def download(url, timeout=30, max_bytes=8_000_000):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(max_bytes)


def email_id(payload):
    """The received email's id, needed to call the attachments API."""
    data = payload.get("data") or {}
    for cand in (data.get("email") or {}, data):
        if isinstance(cand, dict) and cand.get("id"):
            return cand["id"]
    return data.get("email_id")


def fetch_attachments_api(eid, api_key, classify, timeout=30):
    """Resend webhooks carry attachment metadata only; call the Attachments API
    (GET /emails/receiving/{id}/attachments) for the signed download URLs, then
    download the two report PDFs. Returns {'summary': bytes, 'clearance': bytes}."""
    url = f"https://api.resend.com/emails/receiving/{eid}/attachments"
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {api_key}", "Accept": "application/json",
        "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = json.loads(r.read().decode("utf-8", "replace"))
    items = body.get("data") or body.get("attachments") or []
    out = {}
    for a in items:
        kind = classify(a.get("filename") or a.get("name"))
        durl = a.get("download_url") or a.get("url") or a.get("href")
        if kind and durl and kind not in out:
            try:
                out[kind] = download(durl)
            except Exception as e:
                out[f"_err_{kind}"] = str(e)
    return out


def extract_pdfs(payload, classify):
    """Return {'summary': bytes, 'clearance': bytes} downloaded from the
    attachment URLs, using `classify(filename) -> 'summary'|'clearance'|None`."""
    out = {}
    for a in _attachments(payload):
        name = _att_name(a)
        kind = classify(name)
        url = _att_url(a)
        if kind and url and kind not in out:
            try:
                out[kind] = download(url)
            except Exception as e:
                out[f"_err_{kind}"] = f"{name}: {e}"
    return out


def summarize_payload(payload):
    """Compact description for logging (no attachment bytes)."""
    data = payload.get("data") or {}
    email = data.get("email") or data
    atts = _attachments(payload)
    return {
        "type": payload.get("type"),
        "email_id": email_id(payload),
        "from": email.get("from"),
        "to": email.get("to"),
        "subject": email.get("subject"),
        "attachment_count": len(atts),
        "attachment_names": [_att_name(a) for a in atts],
        "attachment_keys": sorted({k for a in atts for k in a.keys()}),
    }
