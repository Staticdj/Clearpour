"""
Clearpour relay worker - the live bridge.

Runs continuously on the venue/head-office PC. Every couple of seconds it asks
the Clearpour cloud for any pending dashboard requests, runs each one against
the LIVE Idealpos database using the same code the on-site app uses, and posts
the answer back. That's what lets managers see the exact same Brief / Overview /
Flags / Ask screens on their phones, with live data - the computation still
happens here, on-site.

Only a fixed set of operations is ever run (venues/overview/flags/brief/ask);
the cloud never sends SQL. Read-only, like the rest of the connector.

Usage:  clearpour --serve      (or  python relay.py)
"""
import json
import os
import sys
import socket
import time
import urllib.request
import urllib.error
import urllib.parse

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import paths
import pos
import logic
from db import Db

# Adaptive polling. Fast while the dashboard is in use: the cloud says "hot"
# while a dashboard page is open, and we stay fast for a short window after
# serving a job. When idle we back off - idle polling is what costs cloud
# operations - but less during trading hours, so the first page load of the
# day isn't stuck waiting out a long idle interval.
POLL_ACTIVE = 2.5       # a dashboard is open, or we recently served jobs
POLL_IDLE_DAY = 8.0     # idle, during trading hours
POLL_IDLE_NIGHT = 25.0  # idle, overnight
DAY_HOURS = (7, 24)     # trading hours on this PC's clock: 7am to midnight
ACTIVE_WINDOW = 45.0    # stay in fast mode this long after the last job
# Answer what the manager is looking at first; the bell count and the venue
# list refresh can wait behind it.
JOB_ORDER = {"overview": 0, "ask": 0, "brief": 1, "flags": 2, "venues": 3}
ERR_BACKOFF = 15.0
DEFAULT_THR = {"VoidSale": 50, "Refund": 50, "ItemVoid": 250, "Discount": 250,
               "NoSale": 30, "OutlierX": 2.5, "MinSales": 200}


def load_cfg():
    for p in (paths.app_path("config.json"), paths.res_path("config.example.json")):
        if os.path.exists(p):
            with open(p, encoding="utf-8-sig") as f:
                return json.load(f)
    raise SystemExit("No config.json found - run the setup first.")


def thresholds(cfg):
    t = dict(DEFAULT_THR)
    t.update({k: float(v) for k, v in cfg.get("flags", {}).items() if k in DEFAULT_THR})
    return t


def _http(url, token, payload=None, timeout=60):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data,
                                 method="POST" if data is not None else "GET",
                                 headers={"Content-Type": "application/json",
                                          "X-Clearpour-Token": token})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read().decode("utf-8", "replace")
        return r.status, json.loads(body) if body else {}


def poll_delay(hot, since_job, hour):
    """Seconds to wait before the next poll when the last one had no jobs."""
    if hot or since_job < ACTIVE_WINDOW:
        return POLL_ACTIVE
    return POLL_IDLE_DAY if DAY_HOURS[0] <= hour < DAY_HOURS[1] else POLL_IDLE_NIGHT


def order_jobs(jobs):
    """Most-wanted first; otherwise keep the order they were queued in."""
    return sorted(jobs, key=lambda j: JOB_ORDER.get(j.get("kind"), 1))


def run_job(ctx, kind, params):
    """Dispatch one relay job to the live-DB handler. Returns the result dict."""
    db, mapping, cfg, day, thr = ctx
    period = params.get("period", "Yesterday")
    venues = params.get("venues", []) or []
    locs = params.get("locations", []) or []
    if kind == "venues":
        return {"venues": logic.list_venues(db, mapping)}
    if kind == "overview":
        return logic.overview(db, mapping, period, venues, locs, day)
    if kind == "flags":
        return logic.flags(db, mapping, period, venues, locs, day, thr)
    if kind == "brief":
        import brief as briefmod
        extra = {"gaming": params.get("gaming"), "events": params.get("events")}
        return briefmod.build_brief(db, mapping, cfg, period, venues, locs, day, thr, extra=extra)
    if kind == "ask":
        import ask as askmod
        q = (params.get("question") or "").strip()
        if not q:
            return {"error": "No question."}
        return askmod.ask(db, mapping, cfg, q, period, venues, locs)
    return {"error": f"Unknown request type: {kind}"}


def serve(argv=None):
    cfg = load_cfg()
    cloud = cfg.get("cloud") or {}
    base = (cloud.get("pushUrl") or "").rstrip("/")
    token = cloud.get("ingestToken")
    if not base or not token:
        raise SystemExit("Set cloud.pushUrl and cloud.ingestToken in config.json first.")
    mapping, _ = pos.resolve(cfg, paths.res_dir())
    db = Db(cfg["db"])
    try:
        chk = db.check()
        print(f"Relay connected to {chk.get('ServerName')} / {chk.get('DbName')}.")
    except Exception as e:
        raise SystemExit(f"Cannot connect to the Idealpos database: {e}")

    day = int(cfg.get("dayStartHour", 4))
    thr = thresholds(cfg)
    ask_enabled = "1" if (cfg.get("ai") or {}).get("key") else "0"
    ctx = (db, mapping, cfg, day, thr)
    # Token travels in the X-Clearpour-Token header (not the URL), so it never
    # lands in server/proxy access logs. askEnabled is not a secret.
    # The PC name lets the dashboard show which connector answered, and warn
    # when more than one is polling with the same token. Not a secret.
    host = urllib.parse.quote((os.environ.get("COMPUTERNAME") or socket.gethostname() or "")[:64])
    poll_url = f"{base}/api/relay/poll?askEnabled={ask_enabled}&host={host}"
    result_url = f"{base}/api/relay/result"

    # record our PID so stop-relay.bat can stop a hidden (windowless) instance
    pidfile = paths.app_path("relay.pid")
    try:
        with open(pidfile, "w") as f:
            f.write(str(os.getpid()))
    except Exception:
        pidfile = None

    print("Clearpour relay running - serving the cloud dashboard.")
    last_job = 0.0
    try:
        while True:
            try:
                _, data = _http(poll_url, token, timeout=30)
            except Exception as e:
                print(f"  poll error: {e} (retrying in {ERR_BACKOFF:.0f}s)")
                time.sleep(ERR_BACKOFF)
                continue
            jobs = data.get("jobs", []) if isinstance(data, dict) else []
            if not jobs:
                hot = bool(isinstance(data, dict) and data.get("hot"))
                time.sleep(poll_delay(hot, time.time() - last_job,
                                      time.localtime().tm_hour))
                continue
            last_job = time.time()
            for j in order_jobs(jobs):
                jid, kind = j.get("id"), j.get("kind")
                try:
                    result = run_job(ctx, kind, j.get("params") or {})
                    _http(result_url, token, {"id": jid, "result": result})
                    print(f"  served {kind} ({jid})")
                except Exception as e:
                    try:
                        _http(result_url, token, {"id": jid, "error": str(e)[:1000]})
                    except Exception:
                        pass
                    print(f"  {kind} ({jid}) ERROR: {e}")
    finally:
        if pidfile:
            try:
                os.remove(pidfile)
            except Exception:
                pass


if __name__ == "__main__":
    try:
        serve(sys.argv[1:])
    except KeyboardInterrupt:
        pass
