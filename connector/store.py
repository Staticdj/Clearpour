"""
Clearpour's own accounts store (SQLite).

This is Clearpour's data about its CUSTOMERS and their subscriptions - entirely
separate from the read-only POS database each customer connects. SQLite needs no
server and is plenty for an accounts table; swap for Postgres later if you scale.

An account row:
  email            - the signup email (unique key)
  business         - venue / group name
  venues           - number of venues (Stripe quantity)
  status           - new | trialing | active | past_due | canceled | comped
  comped           - 1 for Golden Crown and any internal/free account
  stripe_customer  - Stripe customer id
  stripe_sub       - Stripe subscription id
  trial_end        - unix seconds when the trial ends (0 if none)
  created          - unix seconds
"""
import os
import time
import sqlite3
import threading

_lock = threading.Lock()

DDL = """
CREATE TABLE IF NOT EXISTS accounts (
  email           TEXT PRIMARY KEY,
  business        TEXT,
  venues          INTEGER DEFAULT 1,
  status          TEXT DEFAULT 'new',
  comped          INTEGER DEFAULT 0,
  stripe_customer TEXT,
  stripe_sub      TEXT,
  trial_end       INTEGER DEFAULT 0,
  created         INTEGER
);
"""


def _conn(path):
    c = sqlite3.connect(path)
    c.row_factory = sqlite3.Row
    return c


def init(path):
    with _lock, _conn(path) as c:
        c.execute(DDL)


def _row(r):
    return dict(r) if r else None


def create_account(path, email, business, venues=1, comped=False):
    email = email.strip().lower()
    with _lock, _conn(path) as c:
        existing = c.execute("SELECT * FROM accounts WHERE email=?", (email,)).fetchone()
        if existing:
            return _row(existing)
        c.execute("INSERT INTO accounts(email,business,venues,status,comped,created) "
                  "VALUES(?,?,?,?,?,?)",
                  (email, business, int(venues), "comped" if comped else "new",
                   1 if comped else 0, int(time.time())))
        return _row(c.execute("SELECT * FROM accounts WHERE email=?", (email,)).fetchone())


def get_by_email(path, email):
    if not email:
        return None
    with _lock, _conn(path) as c:
        return _row(c.execute("SELECT * FROM accounts WHERE email=?", (email.strip().lower(),)).fetchone())


def get_by_customer(path, customer):
    with _lock, _conn(path) as c:
        return _row(c.execute("SELECT * FROM accounts WHERE stripe_customer=?", (customer,)).fetchone())


def get_by_subscription(path, sub):
    with _lock, _conn(path) as c:
        return _row(c.execute("SELECT * FROM accounts WHERE stripe_sub=?", (sub,)).fetchone())


def update(path, email, **fields):
    if not fields:
        return get_by_email(path, email)
    cols = ", ".join(f"{k}=?" for k in fields)
    vals = list(fields.values()) + [email.strip().lower()]
    with _lock, _conn(path) as c:
        c.execute(f"UPDATE accounts SET {cols} WHERE email=?", vals)
        return _row(c.execute("SELECT * FROM accounts WHERE email=?", (email.strip().lower(),)).fetchone())


def mark_comped(path, email):
    return update(path, email, comped=1, status="comped")


def list_accounts(path):
    with _lock, _conn(path) as c:
        return [dict(r) for r in c.execute("SELECT * FROM accounts ORDER BY created DESC").fetchall()]
