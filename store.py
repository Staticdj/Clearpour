"""
Accounts store for the Clearpour cloud layer - dual mode.

  * Local / dev:  a SQLite file path  (e.g. clearpour.db)
  * Vercel / prod: a Postgres URL (DATABASE_URL, e.g. from Vercel Postgres / Neon)

The "path" argument is either a file path or a connection URL; if it contains
"://" it's treated as Postgres (needs the `psycopg` package). Same function API
either way, so billing.py doesn't care which is behind it.

On Vercel the filesystem is ephemeral, so SQLite there would reset between
invocations - always set DATABASE_URL to a hosted Postgres in production.
"""
import re
import sqlite3
import time
import secrets

DDL = """
CREATE TABLE IF NOT EXISTS accounts (
  email           TEXT PRIMARY KEY,
  business        TEXT,
  venues          INTEGER DEFAULT 1,
  status          TEXT DEFAULT 'new',
  comped          INTEGER DEFAULT 0,
  stripe_customer TEXT,
  stripe_sub      TEXT,
  trial_end       BIGINT DEFAULT 0,
  license_key     TEXT,
  welcomed        INTEGER DEFAULT 0,
  created         BIGINT
)
"""

# One row per venue per trading day (venue-level totals from the Management
# Summary), plus one row per machine per day (from the Daily Meter Clearance).
DDL_GAMING_DAY = """
CREATE TABLE IF NOT EXISTS gaming_day (
  venue          TEXT,
  business_date  TEXT,
  venue_name     TEXT,
  account        TEXT,
  turnover         DOUBLE PRECISION,
  total_wins       DOUBLE PRECISION,
  gross_profit     DOUBLE PRECISION,
  net_profit       DOUBLE PRECISION,
  hold_pct         DOUBLE PRECISION,
  clearance        DOUBLE PRECISION,
  payouts          DOUBLE PRECISION,
  banking_figure   DOUBLE PRECISION,
  net_banked       DOUBLE PRECISION,
  cash_in          DOUBLE PRECISION,
  ticket_in        DOUBLE PRECISION,
  ticket_out       DOUBLE PRECISION,
  machine_count    INTEGER,
  total_net        DOUBLE PRECISION,
  negative_count   INTEGER,
  created          BIGINT,
  PRIMARY KEY (venue, business_date)
)
"""

DDL_GAMING_MACHINE = """
CREATE TABLE IF NOT EXISTS gaming_machine (
  venue          TEXT,
  business_date  TEXT,
  house_no       TEXT,
  serial         TEXT,
  name           TEXT,
  denom          TEXT,
  net            DOUBLE PRECISION,
  money_in       DOUBLE PRECISION,
  money_out      DOUBLE PRECISION,
  clearance      DOUBLE PRECISION,
  split_lines    INTEGER,
  PRIMARY KEY (venue, business_date, house_no)
)
"""


def slugify(name):
    s = re.sub(r'[^a-z0-9]+', '-', (name or '').strip().lower())
    return s.strip('-') or 'venue'


# One row per venue per trading day of POS (till) data, pushed up by the on-site
# connector. `extra` holds JSON (top sellers, busy hours, tenders) for later use.
DDL_POS_DAY = """
CREATE TABLE IF NOT EXISTS pos_day (
  venue          TEXT,
  business_date  TEXT,
  canonical      TEXT,
  venue_name     TEXT,
  account        TEXT,
  sales_inc      DOUBLE PRECISION,
  sales_ex       DOUBLE PRECISION,
  transactions   INTEGER,
  avg_sale       DOUBLE PRECISION,
  gp_pct         DOUBLE PRECISION,
  sales_change   DOUBLE PRECISION,
  txn_change     DOUBLE PRECISION,
  flagged        INTEGER,
  high_flags     INTEGER,
  extra          TEXT,
  created        BIGINT,
  PRIMARY KEY (venue, business_date)
)
"""


# Dashboard users (phone-login). One row per person; `role` is 'admin' or 'user'.
DDL_DASH_USER = """
CREATE TABLE IF NOT EXISTS dash_user (
  mobile   TEXT PRIMARY KEY,
  name     TEXT,
  role     TEXT DEFAULT 'manager',
  venues   TEXT DEFAULT '',
  created  BIGINT
)
"""
# Roles: 'super_admin' (you - all sites, creates owners), 'owner' (own sites,
# adds managers), 'manager' (one site). `venues` is a comma-separated list of
# canonical venue slugs, or '*' for all (super_admin).

# One active login code per mobile (replaced on each request). Code is stored
# only as an HMAC hash; `expires` is a unix time, `attempts` caps guesses.
DDL_LOGIN_CODE = """
CREATE TABLE IF NOT EXISTS login_code (
  mobile    TEXT PRIMARY KEY,
  code_hash TEXT,
  expires   BIGINT,
  attempts  INTEGER DEFAULT 0,
  created   BIGINT
)
"""

# Relay queue: the dashboard enqueues a request (kind=overview/flags/brief/ask/
# venues) and the on-site connector claims it, runs it against the live Idealpos
# DB, and posts the result back. params/result are JSON strings.
DDL_RELAY_JOB = """
CREATE TABLE IF NOT EXISTS relay_job (
  id       TEXT PRIMARY KEY,
  kind     TEXT,
  params   TEXT,
  status   TEXT DEFAULT 'pending',
  result   TEXT,
  error    TEXT,
  created  BIGINT,
  claimed  BIGINT DEFAULT 0,
  done     BIGINT DEFAULT 0
)
"""

# Small key/value for connector heartbeat + capabilities (e.g. askEnabled).
DDL_RELAY_STATE = """
CREATE TABLE IF NOT EXISTS relay_state (
  k        TEXT PRIMARY KEY,
  v        TEXT,
  updated  BIGINT
)
"""

# Simple rate-limit log: one row per hit, counted within a sliding window.
DDL_RATE_EVENT = """
CREATE TABLE IF NOT EXISTS rate_event (
  bucket  TEXT,
  ts      BIGINT
)
"""

# Interest/leads captured from the public "coming soon" page.
DDL_LEAD = """
CREATE TABLE IF NOT EXISTS lead (
  id       TEXT PRIMARY KEY,
  name     TEXT,
  email    TEXT,
  phone    TEXT,
  venue    TEXT,
  note     TEXT,
  created  BIGINT
)
"""

# Venue registry: venues the super-admin declares, so they can be assigned to
# managers and scoped before any POS/gaming data has arrived for them. The
# canonical slug is the key; the display name is what the UI shows.
DDL_VENUE_REG = """
CREATE TABLE IF NOT EXISTS venue_registry (
  canon    TEXT PRIMARY KEY,
  name     TEXT,
  created  BIGINT
)
"""

# Manager-noted events (live band, sport, long weekend, local show) that should
# feed into the Manager's Brief. canon = venue slug, or '' for all venues.
DDL_EVENT_NOTE = """
CREATE TABLE IF NOT EXISTS event_note (
  id       TEXT PRIMARY KEY,
  canon    TEXT,
  date     TEXT,
  title    TEXT,
  note     TEXT,
  created  BIGINT
)
"""


def _is_pg(path):
    return isinstance(path, str) and "://" in path


def _connect(path):
    if _is_pg(path):
        import psycopg
        from psycopg.rows import dict_row
        # connect_timeout caps a hung connection so the serverless function fails
        # fast (surfacing an error) instead of freezing until the platform kills
        # it - which the browser would otherwise see as a stuck request.
        return psycopg.connect(path, row_factory=dict_row, connect_timeout=8), True
    c = sqlite3.connect(path)
    c.row_factory = sqlite3.Row
    return c, False


def _run(path, sql, params=(), fetch=None):
    conn, pg = _connect(path)
    if pg:
        sql = sql.replace("?", "%s")
    try:
        cur = conn.execute(sql, params)
        out = None
        if fetch == "one":
            r = cur.fetchone()
            out = dict(r) if r else None
        elif fetch == "all":
            out = [dict(r) for r in cur.fetchall()]
        conn.commit()
        return out
    finally:
        conn.close()


def init(path):
    _run(path, DDL)
    _run(path, DDL_GAMING_DAY)
    _run(path, DDL_GAMING_MACHINE)
    _run(path, DDL_POS_DAY)
    _run(path, DDL_DASH_USER)
    _run(path, DDL_LOGIN_CODE)
    _run(path, DDL_RELAY_JOB)
    _run(path, DDL_RELAY_STATE)
    _run(path, DDL_RATE_EVENT)
    _run(path, DDL_LEAD)
    _run(path, DDL_VENUE_REG)
    _run(path, DDL_EVENT_NOTE)
    # lightweight migration for tables created before 'welcomed' existed
    try:
        _run(path, "ALTER TABLE accounts ADD COLUMN welcomed INTEGER DEFAULT 0")
    except Exception:
        pass
    # roles/scoping migration: add venues column, promote legacy 'admin' to
    # super_admin (all sites), and give any pre-existing user all sites so the
    # change is non-breaking.
    try:
        _run(path, "ALTER TABLE dash_user ADD COLUMN venues TEXT DEFAULT ''")
    except Exception:
        pass
    try:
        _run(path, "ALTER TABLE dash_user ADD COLUMN last_seen BIGINT DEFAULT 0")
    except Exception:
        pass
    try:
        _run(path, "UPDATE dash_user SET role='super_admin', venues='*' WHERE role='admin'")
        _run(path, "UPDATE dash_user SET venues='*' WHERE (venues IS NULL OR venues='') AND role='super_admin'")
    except Exception:
        pass


# ----------------------------------------------------- dashboard users ----
def user_seed_admin(path, mobile, name="Owner"):
    """Create the super-admin (you) if absent. Never downgrades an existing row."""
    if not mobile or user_get(path, mobile):
        return
    _run(path, "INSERT INTO dash_user(mobile,name,role,venues,created) VALUES(?,?,?,?,?)",
         (mobile, name, "super_admin", "*", int(time.time())))


def _norm_venues(role, venues):
    if role == "super_admin":
        return "*"
    if isinstance(venues, (list, tuple, set)):
        return ",".join(sorted({str(v).strip() for v in venues if str(v).strip()}))
    return (venues or "").strip()


def user_add(path, mobile, name, role="manager", venues=""):
    v = _norm_venues(role, venues)
    if user_get(path, mobile):
        _run(path, "UPDATE dash_user SET name=?, role=?, venues=? WHERE mobile=?",
             (name, role, v, mobile))
    else:
        _run(path, "INSERT INTO dash_user(mobile,name,role,venues,created) VALUES(?,?,?,?,?)",
             (mobile, name, role, v, int(time.time())))
    return user_get(path, mobile)


def user_get(path, mobile):
    if not mobile:
        return None
    return _run(path, "SELECT * FROM dash_user WHERE mobile=?", (mobile,), fetch="one")


def user_touch(path, mobile, ts=None):
    """Record that a user was just active (presence/last-seen)."""
    if not mobile:
        return
    _run(path, "UPDATE dash_user SET last_seen=? WHERE mobile=?",
         (int(ts if ts is not None else time.time()), mobile))


def user_delete(path, mobile):
    _run(path, "DELETE FROM dash_user WHERE mobile=?", (mobile,))


def users_list(path):
    return _run(path, "SELECT * FROM dash_user ORDER BY "
                      "CASE role WHEN 'super_admin' THEN 0 WHEN 'owner' THEN 1 ELSE 2 END, name",
                fetch="all") or []


# -------------------------------------------------------- login codes ----
def code_set(path, mobile, code_hash, expires):
    now = int(time.time())
    if _run(path, "SELECT mobile FROM login_code WHERE mobile=?", (mobile,), fetch="one"):
        _run(path, "UPDATE login_code SET code_hash=?, expires=?, attempts=0, created=? "
                   "WHERE mobile=?", (code_hash, expires, now, mobile))
    else:
        _run(path, "INSERT INTO login_code(mobile,code_hash,expires,attempts,created) "
                   "VALUES(?,?,?,0,?)", (mobile, code_hash, expires, now))


def code_get(path, mobile):
    return _run(path, "SELECT * FROM login_code WHERE mobile=?", (mobile,), fetch="one")


def code_bump(path, mobile):
    _run(path, "UPDATE login_code SET attempts=attempts+1 WHERE mobile=?", (mobile,))


def code_clear(path, mobile):
    _run(path, "DELETE FROM login_code WHERE mobile=?", (mobile,))


def create_account(path, email, business, venues=1, comped=False):
    email = email.strip().lower()
    existing = get_by_email(path, email)
    if existing:
        return existing
    key = "cp_" + secrets.token_hex(16)   # per-install licence key the connector uses
    _run(path, "INSERT INTO accounts(email,business,venues,status,comped,license_key,created) "
               "VALUES(?,?,?,?,?,?,?)",
         (email, business, int(venues), "comped" if comped else "new",
          1 if comped else 0, key, int(time.time())))
    return get_by_email(path, email)


def get_by_license(path, key):
    if not key:
        return None
    return _run(path, "SELECT * FROM accounts WHERE license_key=?", (key,), fetch="one")


def get_by_email(path, email):
    if not email:
        return None
    return _run(path, "SELECT * FROM accounts WHERE email=?", (email.strip().lower(),), fetch="one")


def get_by_customer(path, customer):
    return _run(path, "SELECT * FROM accounts WHERE stripe_customer=?", (customer,), fetch="one")


def get_by_subscription(path, sub):
    return _run(path, "SELECT * FROM accounts WHERE stripe_sub=?", (sub,), fetch="one")


def update(path, email, **fields):
    if not fields:
        return get_by_email(path, email)
    cols = ", ".join(f"{k}=?" for k in fields)
    vals = list(fields.values()) + [email.strip().lower()]
    _run(path, f"UPDATE accounts SET {cols} WHERE email=?", vals)
    return get_by_email(path, email)


def mark_comped(path, email):
    return update(path, email, comped=1, status="comped")


def list_accounts(path):
    return _run(path, "SELECT * FROM accounts ORDER BY created DESC", fetch="all") or []


# ----------------------------------------------------------------- gaming ----
_DAY_COLS = ("venue", "business_date", "venue_name", "account", "turnover",
             "total_wins", "gross_profit", "net_profit", "hold_pct", "clearance",
             "payouts", "banking_figure", "net_banked", "cash_in", "ticket_in",
             "ticket_out", "machine_count", "total_net", "negative_count", "created")


def gaming_upsert_day(path, venue, business_date, row):
    """Insert or replace one venue-day. `row` is a dict keyed by the day columns
    (minus venue/business_date/created, which are supplied here)."""
    data = {"venue": venue, "business_date": business_date,
            "created": int(time.time())}
    for c in _DAY_COLS:
        if c not in data:
            data[c] = row.get(c)
    cols = ", ".join(_DAY_COLS)
    ph = ", ".join("?" for _ in _DAY_COLS)
    updates = ", ".join(f"{c}=EXCLUDED.{c}" for c in _DAY_COLS
                        if c not in ("venue", "business_date"))
    sql = (f"INSERT INTO gaming_day ({cols}) VALUES ({ph}) "
           f"ON CONFLICT (venue, business_date) DO UPDATE SET {updates}")
    _run(path, sql, tuple(data[c] for c in _DAY_COLS))


def gaming_replace_machines(path, venue, business_date, machines):
    """Delete and re-insert all machine rows for a venue-day (idempotent)."""
    conn, pg = _connect(path)
    q = (lambda s: s.replace("?", "%s")) if pg else (lambda s: s)
    try:
        conn.execute(q("DELETE FROM gaming_machine WHERE venue=? AND business_date=?"),
                     (venue, business_date))
        ins = q("INSERT INTO gaming_machine (venue,business_date,house_no,serial,name,"
                "denom,net,money_in,money_out,clearance,split_lines) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)")
        for m in machines:
            conn.execute(ins, (venue, business_date, str(m.get("houseNo")),
                               m.get("serial"), m.get("name"), m.get("denom"),
                               m.get("net"), m.get("moneyIn"), m.get("moneyOut"),
                               m.get("clearance"), m.get("splitLines", 1)))
        conn.commit()
    finally:
        conn.close()


def gaming_days(path, venue=None, limit=60):
    if venue:
        return _run(path, "SELECT * FROM gaming_day WHERE venue=? "
                          "ORDER BY business_date DESC LIMIT ?", (venue, limit),
                    fetch="all") or []
    return _run(path, "SELECT * FROM gaming_day ORDER BY business_date DESC LIMIT ?",
                (limit,), fetch="all") or []


def gaming_day(path, venue, business_date):
    return _run(path, "SELECT * FROM gaming_day WHERE venue=? AND business_date=?",
                (venue, business_date), fetch="one")


def gaming_machines(path, venue, business_date):
    return _run(path, "SELECT * FROM gaming_machine WHERE venue=? AND business_date=? "
                      "ORDER BY net DESC", (venue, business_date), fetch="all") or []


def gaming_venues(path):
    return _run(path, "SELECT venue, MAX(venue_name) AS venue_name, "
                      "COUNT(*) AS days, MAX(business_date) AS latest "
                      "FROM gaming_day GROUP BY venue ORDER BY venue", fetch="all") or []


# -------------------------------------------------------------------- pos ----
_POS_COLS = ("venue", "business_date", "canonical", "venue_name", "account",
             "sales_inc", "sales_ex", "transactions", "avg_sale", "gp_pct",
             "sales_change", "txn_change", "flagged", "high_flags", "extra", "created")


def pos_upsert_day(path, venue, business_date, row):
    data = {"venue": venue, "business_date": business_date, "created": int(time.time())}
    for c in _POS_COLS:
        if c not in data:
            data[c] = row.get(c)
    cols = ", ".join(_POS_COLS)
    ph = ", ".join("?" for _ in _POS_COLS)
    updates = ", ".join(f"{c}=EXCLUDED.{c}" for c in _POS_COLS
                        if c not in ("venue", "business_date"))
    sql = (f"INSERT INTO pos_day ({cols}) VALUES ({ph}) "
           f"ON CONFLICT (venue, business_date) DO UPDATE SET {updates}")
    _run(path, sql, tuple(data[c] for c in _POS_COLS))


def pos_days(path, venue=None, limit=60):
    if venue:
        return _run(path, "SELECT * FROM pos_day WHERE venue=? "
                          "ORDER BY business_date DESC LIMIT ?", (venue, limit),
                    fetch="all") or []
    return _run(path, "SELECT * FROM pos_day ORDER BY business_date DESC LIMIT ?",
                (limit,), fetch="all") or []


def pos_days_by_canonical(path, canonical, limit=60):
    return _run(path, "SELECT * FROM pos_day WHERE canonical=? "
                      "ORDER BY business_date DESC LIMIT ?", (canonical, limit),
                fetch="all") or []


def pos_venues(path):
    return _run(path, "SELECT venue, canonical, MAX(venue_name) AS venue_name, "
                      "COUNT(*) AS days, MAX(business_date) AS latest "
                      "FROM pos_day GROUP BY venue, canonical ORDER BY venue",
                fetch="all") or []


# ------------------------------------------------------------ relay queue ----
def relay_enqueue(path, job_id, kind, params_json):
    _run(path, "INSERT INTO relay_job(id,kind,params,status,created) "
               "VALUES(?,?,?,'pending',?)",
         (job_id, kind, params_json, int(time.time())))


def relay_claim(path, limit=10, reclaim_after=60):
    """Return pending jobs not already claimed (or whose claim has gone stale,
    so a crashed run is retried) and mark them claimed now."""
    now = int(time.time())
    rows = _run(path, "SELECT * FROM relay_job WHERE status='pending' "
                      "AND (claimed=0 OR claimed < ?) ORDER BY created LIMIT ?",
                (now - int(reclaim_after), int(limit)), fetch="all") or []
    for r in rows:
        _run(path, "UPDATE relay_job SET claimed=? WHERE id=?", (now, r["id"]))
    return rows


def relay_result(path, job_id, result=None, error=None):
    if error is not None:
        _run(path, "UPDATE relay_job SET status='error', error=?, done=? WHERE id=?",
             (str(error)[:4000], int(time.time()), job_id))
    else:
        _run(path, "UPDATE relay_job SET status='done', result=?, done=? WHERE id=?",
             (result, int(time.time()), job_id))


def relay_get(path, job_id):
    return _run(path, "SELECT * FROM relay_job WHERE id=?", (job_id,), fetch="one")


def relay_cleanup(path, older_than_secs=900):
    _run(path, "DELETE FROM relay_job WHERE created < ?",
         (int(time.time()) - int(older_than_secs),))


def relay_heartbeat(path, caps_json):
    # Single UPSERT (one DB operation) instead of SELECT-then-INSERT/UPDATE. The
    # connector hits this on every poll, so halving its op count matters for the
    # cloud database's operation quota. ON CONFLICT works on both SQLite (>=3.24)
    # and Postgres; `k` is the primary key of relay_state.
    now = int(time.time())
    _run(path, "INSERT INTO relay_state(k,v,updated) VALUES('connector',?,?) "
               "ON CONFLICT(k) DO UPDATE SET v=excluded.v, updated=excluded.updated",
         (caps_json, now))


def relay_host_seen(path, cid, info_json):
    """One row per connector (relay_state k='connector:<id>'): lets the
    dashboard see when more than one connector is answering. One UPSERT."""
    _run(path, "INSERT INTO relay_state(k,v,updated) VALUES(?,?,?) "
               "ON CONFLICT(k) DO UPDATE SET v=excluded.v, updated=excluded.updated",
         ("connector:" + cid, info_json, int(time.time())))


def relay_hosts(path, since_ts):
    return _run(path, "SELECT k, v, updated FROM relay_state "
                      "WHERE k LIKE 'connector:%' AND updated >= ?",
                (int(since_ts),), fetch="all") or []


def relay_last_seen(path):
    return _run(path, "SELECT v, updated FROM relay_state WHERE k='connector'", fetch="one")


def state_set(path, k, v):
    """Generic small key/value in relay_state (one UPSERT)."""
    _run(path, "INSERT INTO relay_state(k,v,updated) VALUES(?,?,?) "
               "ON CONFLICT(k) DO UPDATE SET v=excluded.v, updated=excluded.updated",
         (k, v, int(time.time())))


def state_get(path, k):
    row = _run(path, "SELECT v FROM relay_state WHERE k=?", (k,), fetch="one")
    return (row or {}).get("v")


# ------------------------------------------------------------ rate limit ----
def rate_allow(path, bucket, limit, window_secs):
    """Record a hit and return True if the number of hits for `bucket` within the
    last `window_secs` is within `limit`. Sliding window, DB-backed (works across
    serverless instances)."""
    now = int(time.time())
    _run(path, "DELETE FROM rate_event WHERE ts < ?", (now - int(window_secs),))
    _run(path, "INSERT INTO rate_event(bucket,ts) VALUES(?,?)", (bucket, now))
    row = _run(path, "SELECT COUNT(*) AS n FROM rate_event WHERE bucket=? AND ts >= ?",
               (bucket, now - int(window_secs)), fetch="one")
    return int((row or {}).get("n", 0)) <= int(limit)


# ----------------------------------------------------------------- leads ----
def lead_add(path, lead_id, name, email, phone="", venue="", note=""):
    _run(path, "INSERT INTO lead(id,name,email,phone,venue,note,created) "
               "VALUES(?,?,?,?,?,?,?)",
         (lead_id, name, email, phone, venue, note, int(time.time())))


def leads_list(path, limit=500):
    return _run(path, "SELECT * FROM lead ORDER BY created DESC LIMIT ?",
                (int(limit),), fetch="all") or []


# --------------------------------------------------------- venue registry ----
def venue_register(path, canon, name):
    """Add/update a declared venue (idempotent on canonical slug)."""
    now = int(time.time())
    _run(path, "INSERT INTO venue_registry(canon,name,created) VALUES(?,?,?) "
               "ON CONFLICT(canon) DO UPDATE SET name=excluded.name",
         (canon, name, now))


def venues_registered(path):
    return _run(path, "SELECT canon, name FROM venue_registry ORDER BY name",
                fetch="all") or []


def venue_unregister(path, canon):
    _run(path, "DELETE FROM venue_registry WHERE canon=?", (canon,))


# ------------------------------------------------- manager-noted events ----
def event_add(path, eid, canon, date, title, note=""):
    _run(path, "INSERT INTO event_note(id,canon,date,title,note,created) "
               "VALUES(?,?,?,?,?,?)",
         (eid, canon or "", date, title, note or "", int(time.time())))


def events_list(path, limit=200):
    return _run(path, "SELECT * FROM event_note ORDER BY date LIMIT ?",
                (int(limit),), fetch="all") or []


def event_get(path, eid):
    return _run(path, "SELECT * FROM event_note WHERE id=?", (eid,), fetch="one")


def event_delete(path, eid):
    _run(path, "DELETE FROM event_note WHERE id=?", (eid,))
