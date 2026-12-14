"""
One-off: copy the old Prisma Postgres data into the current (Neon) store.

Runs inside Vercel (only there are both connection strings available). Copies
durable tables only; ephemeral ones (login codes, relay queue/state, rate
events) are skipped. Rows already in the destination win: inserts use
ON CONFLICT DO NOTHING on each table's primary key, so anything created on
the new database since the switch is never overwritten. Safe to re-run.
"""
import os
import re

TABLES = ["accounts", "dash_user", "venue_registry", "event_note", "lead",
          "pos_day", "gaming_day", "gaming_machine"]

# Env vars that pointed at the Prisma database before the Neon switch.
SOURCE_VARS = ["DATABASE_URL", "POSTGRES_URL", "DATABASE_URL_POOLED"]


def _host(url):
    m = re.search(r"@([^/:?]+)", url or "")
    return m.group(1) if m else "?"


def _source_url():
    for k in SOURCE_VARS:
        v = (os.environ.get(k) or "").strip()
        if v.startswith(("postgres://", "postgresql://")) and "prisma" in _host(v):
            return k, v
    return None, None


def _cols(cur, table):
    cur.execute("SELECT column_name FROM information_schema.columns "
                "WHERE table_schema='public' AND table_name=%s", (table,))
    return [r[0] for r in cur.fetchall()]


def _count(cur, table):
    cur.execute(f'SELECT COUNT(*) FROM "{table}"')
    return cur.fetchone()[0]


def run(dest_url, dry=True):
    import psycopg
    out = {"dry": dry, "tables": {}}
    var, src_url = _source_url()
    if not src_url:
        return {**out, "error": "No Prisma connection string found in " + ", ".join(SOURCE_VARS)}
    out["source"] = f"{var} @ {_host(src_url)}"
    out["dest"] = _host(dest_url)
    if _host(src_url) == _host(dest_url):
        return {**out, "error": "Source and destination are the same database."}
    try:
        src = psycopg.connect(src_url, connect_timeout=10)
    except Exception as e:
        return {**out, "error": f"Can't connect to the old Prisma database: {e}"[:600]}
    dst = psycopg.connect(dest_url, connect_timeout=10)
    try:
        with src.cursor() as sc, dst.cursor() as dc:
            for t in TABLES:
                info = {}
                scols = _cols(sc, t)
                dcols = _cols(dc, t)
                if not scols:
                    info["note"] = "not in source"
                    out["tables"][t] = info
                    continue
                cols = [c for c in scols if c in dcols]
                info["sourceRows"] = _count(sc, t)
                info["destBefore"] = _count(dc, t)
                if not dry and info["sourceRows"]:
                    collist = ", ".join(f'"{c}"' for c in cols)
                    sc.execute(f'SELECT {collist} FROM "{t}"')
                    rows = sc.fetchall()
                    ph = ", ".join(["%s"] * len(cols))
                    dc.executemany(f'INSERT INTO "{t}" ({collist}) VALUES ({ph}) '
                                   f"ON CONFLICT DO NOTHING", rows)
                    dst.commit()
                    info["destAfter"] = _count(dc, t)
                    info["inserted"] = info["destAfter"] - info["destBefore"]
                missing = [c for c in scols if c not in dcols]
                if missing:
                    info["droppedColumns"] = missing
                out["tables"][t] = info
    finally:
        src.close()
        dst.close()
    return out
