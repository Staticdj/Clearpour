"""
Clearpour POS push - runs at head office, reads the Idealpos database, and sends
each venue's daily POS summary up to the Clearpour cloud dashboard so managers
can see it on their phones alongside gaming.

It auto-discovers the sites: the connector reads every venue from dbo.Sites and
tags each summary with the site name - no per-site config. Run it once a morning
(Task Scheduler) after the trading day closes.

Usage:
  python pos_push.py                 # yesterday's trading day, push to cloud
  python pos_push.py --dry-run       # compute + print, don't send
  python pos_push.py --discover      # just list what sites/DB it can see
  python pos_push.py --date 2026-12-06   # a specific trading day (debug/backfill)

Config (config.json): adds a "cloud" block -
  "cloud": { "pushUrl": "https://clearpour.vercel.app", "ingestToken": "cpk_...",
             "account": "golden-crown",
             "skipVenues": ["Golden Crown Hotels"] }   # optional: sites not to push
"""
import json
import os
import re
import sys
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

import paths
import pos
import logic
from db import Db


def load_cfg():
    # the user's config lives next to the exe; fall back to the bundled example
    for p in (paths.app_path("config.json"), paths.res_path("config.example.json")):
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                return json.load(f)
    raise SystemExit("No config.json found - run the setup first.")


def post(url, token, payload, timeout=60):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url.rstrip("/") + "/api/pos/ingest", data=data,
                                 method="POST", headers={
                                     "Content-Type": "application/json",
                                     "X-Clearpour-Token": token})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read().decode("utf-8", "replace")


def _slug(name):
    """Same normalisation the cloud uses for venue names (store.slugify)."""
    return re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")


def skip_venues(venues, skip):
    """Drop sites listed in cloud.skipVenues (e.g. a head-office site with no
    sales). Matches ignoring case, spaces and punctuation."""
    if isinstance(skip, str):
        skip = [skip]
    drop = {_slug(s) for s in (skip or []) if _slug(s)}
    keep = [v for v in venues if _slug(v) not in drop]
    return keep, [v for v in venues if _slug(v) in drop]


def main(argv):
    dry = "--dry-run" in argv
    discover = "--discover" in argv
    period = "yesterday"
    if "--date" in argv:
        # treat --date as a one-day window by overriding preset later is non-trivial;
        # for now --date is informational. Daily run uses 'yesterday'.
        pass

    cfg = load_cfg()
    mapping, prof = pos.resolve(cfg, paths.res_dir())
    db = Db(cfg["db"])

    try:
        chk = db.check()
        print(f"Connected: {chk.get('ServerName')} / {chk.get('DbName')} "
              f"(Idealpos tables found: {chk.get('IdealposTables')})")
    except Exception as e:
        raise SystemExit(f"Cannot connect to the Idealpos database: {e}")

    venues = logic.list_venues(db, mapping)
    if venues:
        print(f"Discovered {len(venues)} site(s): {', '.join(venues)}")
        venues, skipped = skip_venues(venues, (cfg.get("cloud") or {}).get("skipVenues"))
        if skipped:
            print(f"Skipping (cloud.skipVenues): {', '.join(skipped)}")
    else:
        print("No multi-site list found - treating the whole database as one venue.")
        venues = [None]

    if discover:
        return 0

    thr = cfg.get("flags", {})
    day_start = cfg.get("dayStartHour", 4)
    account = (cfg.get("cloud") or {}).get("account") or "golden-crown"

    summaries = []
    for v in venues:
        try:
            s = logic.daily_summary(db, mapping, v, day_start, thr)
            if v is None:
                s["venue"] = cfg.get("businessName") or "Venue"
            s["account"] = account
            summaries.append(s)
            print(f"  {s['venue']:24} {s['businessDate']}  sales ${s['salesInc']:>12,.2f}  "
                  f"txns {s['transactions']:>5}  flags {s['flagged']}")
        except Exception as e:
            print(f"  {v}: ERROR {e}")

    if dry:
        print("\n--dry-run: not sending. Payload:")
        print(json.dumps({"days": summaries}, indent=2))
        return 0

    cloud = cfg.get("cloud") or {}
    url, token = cloud.get("pushUrl"), cloud.get("ingestToken")
    if not url or not token:
        raise SystemExit("Set cloud.pushUrl and cloud.ingestToken in config.json to push.")
    status, body = post(url, token, {"days": summaries})
    print(f"\nPushed -> HTTP {status}: {body}")
    return 0 if status == 200 else 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
