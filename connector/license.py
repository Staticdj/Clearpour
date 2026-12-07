"""
On-site licence check.

The connector periodically asks the Clearpour cloud "is this install still a paid
customer?" using its licence key. The answer is cached so:
  * we hit the network at most once per checkEveryHours;
  * a cloud outage or dropped internet does NOT instantly lock out a paying
    venue - the last good "entitled" answer is honoured for graceHours;
  * a definite "not entitled" from the cloud blocks immediately.

state(cfg) returns {entitled, status, reason, stale, business}. The server uses
`entitled` to gate the app; the UI uses the rest to prompt the customer.

Disabled (license.enabled=false) => always entitled, so a single-venue/internal
install runs with no phone-home.
"""
import os
import json
import time

try:
    import requests
except Exception:                       # pragma: no cover
    requests = None

CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "license_state.json")


def _load():
    try:
        with open(CACHE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _save(d):
    try:
        with open(CACHE, "w", encoding="utf-8") as f:
            json.dump(d, f)
    except Exception:
        pass


def _remote_check(lc):
    """Ask the cloud. Returns the parsed dict, or None on any network/HTTP error."""
    if requests is None:
        return None
    url = (lc.get("cloudUrl") or "").rstrip("/") + "/api/entitlement"
    try:
        r = requests.get(url, params={"key": lc.get("key", "")}, timeout=12)
        if r.status_code != 200:
            return None
        d = r.json()
        return {"entitled": bool(d.get("entitled")), "status": d.get("status"),
                "business": d.get("business"), "trialEnd": d.get("trialEnd"),
                "reason": d.get("reason")}
    except Exception:
        return None


def state(cfg):
    lc = cfg.get("license", {})
    if not lc.get("enabled"):
        return {"entitled": True, "status": "unlicensed-mode", "stale": False, "reason": ""}
    if not (lc.get("cloudUrl") and lc.get("key")):
        return {"entitled": False, "stale": False,
                "reason": "No licence configured. Set license.cloudUrl and license.key."}

    now = time.time()
    interval = float(lc.get("checkEveryHours", 6)) * 3600
    grace = float(lc.get("graceHours", 72)) * 3600
    cache = _load()

    live = None
    if not cache or (now - cache.get("lastCheckTs", 0)) >= interval:
        live = _remote_check(lc)
        if live is not None:
            cache = dict(cache or {})
            cache.update(live)
            cache["lastCheckTs"] = now
            if live.get("entitled"):
                cache["lastGoodTs"] = now
            _save(cache)

    # 1. we just got a definitive live answer
    if live is not None:
        return {**live, "stale": False}
    # 2. no live answer this call, but cache is still fresh
    if cache and (now - cache.get("lastCheckTs", 0)) < interval:
        return {**cache, "stale": False}
    # 3. cloud unreachable and cache stale -> honour last "entitled" within grace
    if cache and cache.get("entitled") and (now - cache.get("lastGoodTs", 0)) < grace:
        return {**cache, "entitled": True, "stale": True,
                "reason": "Couldn't reach Clearpour; using last verified status."}
    # 4. can't verify and grace used up
    return {"entitled": False, "stale": True,
            "business": (cache or {}).get("business"),
            "reason": "Couldn't verify your subscription. Check this PC's internet connection."}
