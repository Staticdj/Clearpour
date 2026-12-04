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


def _is_pg(path):
    return isinstance(path, str) and "://" in path


def _connect(path):
    if _is_pg(path):
        import psycopg
        from psycopg.rows import dict_row
        return psycopg.connect(path, row_factory=dict_row), True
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
    # lightweight migration for tables created before 'welcomed' existed
    try:
        _run(path, "ALTER TABLE accounts ADD COLUMN welcomed INTEGER DEFAULT 0")
    except Exception:
        pass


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
