"""
Rostering providers (Tanda, Roubler) for the Manager's Brief.

The brief wants two things from a rostering system:
  1. What's ALREADY rostered for the days ahead (hours + wage cost per venue), so
     the AI can compare the planned roster against forecast demand and say
     "you've rostered light for Melbourne Cup" or "Tuesday looks over-staffed".
  2. (future) write a suggested roster back - deliberately NOT built yet; we only
     read. Writing staff shifts is a high-trust action and belongs behind an
     explicit opt-in, not an AI brief.

Design: a small provider interface so the product can support several systems.
Pick the provider in config: rostering.provider = "none" | "tanda" | "roubler".

HONEST STATUS
-------------
Tanda and Roubler are real, credentialed APIs (OAuth2 / token). You can't hit
them without the customer first creating an API app in their account and granting
access - there's no way to hard-code that. So:
  * TandaProvider implements the real OAuth2 bearer-token call shape and the
    roster read. Give it a token (or client creds) in config and it works.
  * RoublerProvider is scaffolded the same way; confirm Roubler's exact roster
    endpoint from their developer docs when you onboard your first Roubler site.
  * NullProvider (the default) returns nothing, so the brief runs fine with no
    rostering system connected and just skips the staffing comparison.
Everything is defensive: any failure returns None and the brief carries on.
"""
import os
import json
import base64
from datetime import date, datetime, timedelta

try:
    import requests
except Exception:                      # pragma: no cover
    requests = None


# ---------------------------------------------------------------------------
class RosterResult(dict):
    """{'venue', 'from', 'to', 'hours', 'cost', 'shifts':[{day,hours,staff}], 'source'}"""


class BaseProvider:
    name = "none"

    def rostered(self, venue, fr, to):
        """Return a RosterResult for a venue over [fr, to] dates, or None."""
        return None


class NullProvider(BaseProvider):
    name = "none"


# ---------------------------------------------------------------------------
class TandaProvider(BaseProvider):
    """
    Tanda API v2 (https://my.tanda.co). OAuth2 bearer token.

    config.rostering.tanda = {
        "token": "<access_token>",            # simplest: a long-lived token
        "base": "https://my.tanda.co",         # or your region's host
        "venueMap": {"Area Hotel": 1234}       # our venue name -> Tanda location id
    }
    If you use the full OAuth code flow, store the refreshed access_token into
    "token" out of band; this reader only needs a valid bearer token.
    """
    name = "tanda"

    def __init__(self, conf):
        self.conf = conf or {}
        self.base = (self.conf.get("base") or "https://my.tanda.co").rstrip("/")
        self.token = self.conf.get("token")
        self.venue_map = self.conf.get("venueMap", {})

    def _get(self, path, params, timeout=20):
        if requests is None or not self.token:
            return None
        try:
            r = requests.get(self.base + path,
                             headers={"Authorization": "Bearer " + self.token,
                                      "Accept": "application/json"},
                             params=params, timeout=timeout)
            if r.status_code != 200:
                return None
            return r.json()
        except Exception:
            return None

    def rostered(self, venue, fr, to):
        loc = self.venue_map.get(venue)
        # Tanda rosters endpoint: /api/v2/rosters?show_costs=true&from=epoch&to=epoch
        params = {"from": int(_as_dt(fr).timestamp()),
                  "to": int(_as_dt(to).timestamp()), "show_costs": "true"}
        if loc:
            params["location_id"] = loc
        data = self._get("/api/v2/rosters", params)
        if not data:
            return None
        return _summarise_shifts(self._shifts_from_tanda(data), venue, fr, to, "Tanda")

    @staticmethod
    def _shifts_from_tanda(data):
        """Flatten Tanda's roster payload into [{date, hours, cost}]. Shapes vary by
        account, so read defensively and skip anything we don't recognise."""
        shifts = []
        rosters = data if isinstance(data, list) else data.get("rosters", [])
        for roster in rosters or []:
            for s in (roster.get("schedules") or roster.get("shifts") or []):
                start = s.get("start")
                finish = s.get("finish") or s.get("end")
                if not (start and finish):
                    continue
                hours = max(0.0, (float(finish) - float(start)) / 3600.0)
                cost = s.get("cost") or s.get("total_cost")
                day = _epoch_day(start)
                shifts.append({"date": day, "hours": round(hours, 2),
                               "cost": float(cost) if cost is not None else None})
        return shifts


# ---------------------------------------------------------------------------
# GraphQL "Roster" query by employee - omit employeeId to get all staff, and this
# form includes `cost` (the location-only form doesn't). We filter to each venue's
# location after fetching. Source: developer.roubler.com/shifts.
ROUBLER_SHIFTS_QUERY = """
query Roster($startTime: DateTime!, $endTime: DateTime!, $published: Boolean) {
  shifts(startTime: $startTime, endTime: $endTime, published: $published) {
    id startTime endTime hours cost published
    employee { id fullName }
    location { id name }
  }
}
""".strip()


class RoublerProvider(BaseProvider):
    """
    Roubler - what Golden Crown uses across all venues.

    Roubler's API is GraphQL, secured with OAuth 2.0 (authorization-code flow only;
    client-credentials is NOT supported), so you connect it ONCE with
    roubler_connect.py to get a refresh token, then this reader swaps that refresh
    token for a 1-hour access token on each run. Refresh tokens are single-use and
    rotate, so the new one is saved back to the token file every time.

    config.rostering.roubler = {
        "clientId": "...", "clientSecret": "...",
        "companyId": "...",              # from the `viewer` query (see connect helper)
        "env": "prod",                   # prod | staging
        "region": "au",                  # au | eu
        "tokenFile": "roubler_token.json",  # where the rotating refresh token lives
        "venueMap": {                    # our venue name -> Roubler location id or name
            "Area Hotel": "123", "Hotel Leeton": "124", ...
        }
    }
    (clientId/clientSecret/companyId come from Roubler when you register the app;
     the first refresh token is written by roubler_connect.py.)
    """
    name = "roubler"

    def __init__(self, conf):
        self.conf = conf or {}
        self.env = (self.conf.get("env") or "prod").lower()
        self.region = (self.conf.get("region") or "au").lower()
        self.company_id = self.conf.get("companyId")
        self.venue_map = self.conf.get("venueMap", {})
        self._access = None

    # -- endpoints --
    def oidc_domain(self):
        return "oidc.staging.roubler.net" if self.env == "staging" else "oidc.roubler.com"

    def graphql_url(self):
        host = "staging.roubler.net" if self.env == "staging" else "roubler.com"
        return f"https://graphql.{self.region}.{host}/graphql"

    def token_file(self):
        tf = self.conf.get("tokenFile", "roubler_token.json")
        if not os.path.isabs(tf):
            # app dir (next to the .exe when frozen) - NOT __file__, which in the
            # one-file build is a temp dir wiped on exit, losing the rotated token.
            import paths
            tf = paths.app_path(tf)
        return tf

    # -- refresh token storage (single-use, so we must persist the rotation) --
    def _load_refresh(self):
        tf = self.token_file()
        if os.path.exists(tf):
            try:
                with open(tf, "r", encoding="utf-8") as f:
                    return (json.load(f) or {}).get("refresh_token")
            except Exception:
                pass
        return self.conf.get("refreshToken")      # seed from config on first run

    def _save_refresh(self, token):
        try:
            with open(self.token_file(), "w", encoding="utf-8") as f:
                json.dump({"refresh_token": token, "saved": datetime.utcnow().isoformat()}, f)
        except Exception:
            pass

    # -- OAuth2: refresh_token grant --
    def _access_token(self):
        if self._access or requests is None:
            return self._access
        rt = self._load_refresh()
        cid, sec = self.conf.get("clientId"), self.conf.get("clientSecret")
        if not (rt and cid and sec):
            return None
        basic = base64.b64encode(f"{cid}:{sec}".encode()).decode()
        try:
            r = requests.post(f"https://{self.oidc_domain()}/oauth2/token",
                              headers={"Authorization": "Basic " + basic,
                                       "Content-Type": "application/x-www-form-urlencoded"},
                              data={"grant_type": "refresh_token", "refresh_token": rt,
                                    "scope": "offline_access"},
                              timeout=20)
            if r.status_code != 200:
                return None
            tok = r.json()
        except Exception:
            return None
        if tok.get("refresh_token"):      # rotated - persist the new one
            self._save_refresh(tok["refresh_token"])
        self._access = tok.get("access_token")
        return self._access

    # -- GraphQL roster read --
    def rostered(self, venue, fr, to):
        token = self._access_token()
        if not token:
            return None
        variables = {
            "startTime": _iso(_as_dt(fr)),
            "endTime": _iso(_as_dt(to) + timedelta(days=1) - timedelta(seconds=1)),
            "published": True,
        }
        headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
        if self.company_id:
            headers["X-Company-ID"] = str(self.company_id)
        try:
            r = requests.post(self.graphql_url(), headers=headers,
                              data=json.dumps({"query": ROUBLER_SHIFTS_QUERY, "variables": variables}),
                              timeout=30)
            if r.status_code != 200:
                return None
            payload = r.json()
        except Exception:
            return None
        allshifts = (((payload or {}).get("data") or {}).get("shifts")) or []
        want = str(self.venue_map.get(venue, "")).strip().lower()
        shifts = []
        for s in allshifts:
            loc = s.get("location") or {}
            locid = str(loc.get("id") or "").lower()
            locname = str(loc.get("name") or "").lower()
            # keep this shift if it belongs to the mapped venue (by id or name),
            # or keep everything when no mapping is set for this venue
            if want and want not in (locid, locname):
                continue
            start = s.get("startTime")
            day = str(start)[:10] if start else None
            shifts.append({"date": day,
                           "hours": float(s.get("hours") or 0),
                           "cost": (float(s["cost"]) if s.get("cost") is not None else None)})
        return _summarise_shifts(shifts, venue, fr, to, "Roubler")


# ---------------------------------------------------------------------------
PROVIDERS = {"none": NullProvider, "tanda": TandaProvider, "roubler": RoublerProvider}


def get_provider(cfg):
    r = (cfg.get("rostering") or {})
    name = (r.get("provider") or "none").lower()
    cls = PROVIDERS.get(name, NullProvider)
    if cls is NullProvider:
        return NullProvider()
    return cls(r.get(name) or {})


# ---------------------------------------------------------------------------
# shared helpers
# ---------------------------------------------------------------------------
def _as_dt(x):
    from datetime import datetime
    if isinstance(x, datetime):
        return x
    if isinstance(x, date):
        return datetime(x.year, x.month, x.day)
    return x


def _iso(dt):
    """ISO 8601 for Roubler DateTime! args, e.g. 2026-12-04T00:00:00Z."""
    from datetime import datetime as _dt
    if isinstance(dt, _dt):
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    return str(dt)


def _epoch_day(epoch):
    from datetime import datetime
    try:
        return datetime.fromtimestamp(float(epoch)).date().isoformat()
    except Exception:
        return None


def _summarise_shifts(shifts, venue, fr, to, source):
    if shifts is None:
        return None
    by_day = {}
    total_hours = 0.0
    total_cost = 0.0
    have_cost = False
    for s in shifts:
        d = s.get("date")
        h = float(s.get("hours") or 0)
        total_hours += h
        by_day.setdefault(d, {"day": d, "hours": 0.0, "shifts": 0})
        by_day[d]["hours"] += h
        by_day[d]["shifts"] += 1
        if s.get("cost") is not None:
            total_cost += float(s["cost"]); have_cost = True
    days = sorted(by_day.values(), key=lambda x: (x["day"] or ""))
    for d in days:
        d["hours"] = round(d["hours"], 1)
    return RosterResult(venue=venue, source=source,
                        hours=round(total_hours, 1),
                        cost=round(total_cost, 2) if have_cost else None,
                        shifts=days)
