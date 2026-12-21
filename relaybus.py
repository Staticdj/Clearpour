"""
Relay queue + connector heartbeat, backed by Redis when available.

The on-site connector polls the cloud constantly, so this coordination traffic
is high-frequency and ephemeral - a poor fit for Postgres, whose per-operation
quota it exhausts. When an Upstash/Vercel-KV Redis is configured (via the usual
REST env vars) we keep the relay queue and heartbeat there instead; Postgres is
left for the durable venue data. With no Redis configured we fall back to the
existing Postgres-backed functions in store.py, so nothing breaks before the
integration is added.

Redis access is over the Upstash REST API (plain HTTPS, no driver, no held
connection) which suits Vercel's serverless functions. All Redis calls are
best-effort: a failure degrades gracefully (the dashboard shows the connector
as unreachable and the client retries) rather than 500-ing a request.

Keys:
  cp:relay:hb          JSON {"v": caps_json, "updated": ts}   - connector heartbeat
  cp:relay:hosts       hash  connector id -> JSON {name, ip, updated} - who is polling
  cp:relay:q           list of pending job ids (LPUSH in, RPOP out = FIFO)
  cp:relay:job:<id>    JSON job record, TTL'd so nothing lingers
  cp:relay:viewing     set while a dashboard is open (TTL'd), so the connector
                       polls fast instead of idling
  cp:cache:<hash>      a finished overview/flags answer, reused for identical
                       requests for a short while (TTL'd)
"""
import json
import os
import time
import urllib.request

import store

HB_KEY = "cp:relay:hb"
HOSTS_KEY = "cp:relay:hosts"
Q_KEY = "cp:relay:q"
JOB_PREFIX = "cp:relay:job:"
JOB_TTL = 900        # seconds a pending job lives before it's abandoned
RESULT_TTL = 300     # seconds a finished result waits for the dashboard to fetch
VIEW_KEY = "cp:relay:viewing"
VIEW_TTL = 60        # a dashboard pings every 20s, so this outlives a couple of missed pings
CACHE_PREFIX = "cp:cache:"


def _creds():
    url = (os.environ.get("KV_REST_API_URL")
           or os.environ.get("UPSTASH_REDIS_REST_URL"))
    tok = (os.environ.get("KV_REST_API_TOKEN")
           or os.environ.get("UPSTASH_REDIS_REST_TOKEN"))
    if url and tok:
        return url.rstrip("/"), tok
    return None


def using_redis():
    return _creds() is not None


def _post(path_suffix, payload):
    creds = _creds()
    if not creds:
        raise RuntimeError("no redis")
    base, tok = creds
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(base + path_suffix, data=data, method="POST",
                                 headers={"Authorization": "Bearer " + tok,
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode("utf-8", "replace") or "null")


def _cmd(*args):
    """Run a single Redis command, return its result (or raise)."""
    out = _post("", [str(a) for a in args])
    return (out or {}).get("result")


def _pipe(cmds):
    """Run several commands in one round-trip."""
    return _post("/pipeline", [[str(a) for a in c] for c in cmds])


def _jobkey(jid):
    return JOB_PREFIX + str(jid)


# --------------------------------------------------------------- heartbeat ----
def heartbeat(path, caps_json, host=None):
    """host: {"id", "name", "ip"} for the polling connector, so the dashboard
    can tell when more than one connector is answering (they share a token).

    Returns True when a dashboard is open right now (see mark_viewing), so the
    connector knows to keep polling fast. Read in the same round-trip."""
    now = int(time.time())
    hinfo = None
    if host and host.get("id"):
        hinfo = json.dumps({"name": host.get("name") or "", "ip": host.get("ip") or "",
                            "updated": now})
    if not using_redis():
        store.relay_heartbeat(path, caps_json)
        if hinfo:
            try:
                store.relay_host_seen(path, host["id"], hinfo)
            except Exception:
                pass
        try:
            v = store.state_get(path, "viewing")
            return bool(v) and now - int(v) < VIEW_TTL
        except Exception:
            return False
    cmds = [["SET", HB_KEY, json.dumps({"v": caps_json, "updated": now})]]
    if hinfo:
        cmds.append(["HSET", HOSTS_KEY, host["id"], hinfo])
    cmds.append(["EXISTS", VIEW_KEY])
    try:
        out = _pipe(cmds) or []
        return bool((out[-1] or {}).get("result"))
    except Exception:
        return False   # best-effort: a missed heartbeat just blips "offline"


def mark_viewing(path):
    """A dashboard is open: tell the connector (via its next poll) to poll fast."""
    if not using_redis():
        try:
            store.state_set(path, "viewing", str(int(time.time())))
        except Exception:
            pass
        return
    try:
        _cmd("SET", VIEW_KEY, "1", "EX", VIEW_TTL)
    except Exception:
        pass


# ------------------------------------------------------------ answer cache ----
# Only with Redis: in the Postgres fallback a cache would cost more database
# operations than it saves.
def cache_get(path, key):
    if not using_redis():
        return None
    try:
        return _cmd("GET", CACHE_PREFIX + key)
    except Exception:
        return None


def cache_set(path, key, value_json, ttl):
    if not using_redis():
        return
    try:
        _cmd("SET", CACHE_PREFIX + key, value_json, "EX", int(ttl))
    except Exception:
        pass


def hosts(path, fresh_secs):
    """Connectors seen polling in the last fresh_secs: [{name, ip, updated}]."""
    since = int(time.time()) - int(fresh_secs)
    out = []
    if not using_redis():
        try:
            rows = store.relay_hosts(path, since)
        except Exception:
            return []
        for r in rows:
            try:
                d = json.loads(r.get("v") or "{}")
            except Exception:
                d = {}
            d["updated"] = int(r.get("updated") or 0)
            out.append(d)
        return out
    try:
        flat = _cmd("HGETALL", HOSTS_KEY) or []
    except Exception:
        return []
    if isinstance(flat, dict):
        vals = list(flat.values())
    else:
        vals = flat[1::2]
    stale = []
    for k, v in zip(flat[0::2] if isinstance(flat, list) else flat.keys(), vals):
        try:
            d = json.loads(v)
        except Exception:
            continue
        if int(d.get("updated") or 0) >= since:
            out.append(d)
        elif int(d.get("updated") or 0) < since - 86400:
            stale.append(k)
    if stale:
        try:
            _cmd("HDEL", HOSTS_KEY, *stale)   # forget connectors gone > a day
        except Exception:
            pass
    return out


def last_seen(path):
    if not using_redis():
        return store.relay_last_seen(path)
    try:
        v = _cmd("GET", HB_KEY)
        return json.loads(v) if v else None
    except Exception:
        return None


# ------------------------------------------------------------------- queue ----
def enqueue(path, jid, kind, params_json):
    if not using_redis():
        return store.relay_enqueue(path, jid, kind, params_json)
    body = json.dumps({"id": jid, "kind": kind, "params": params_json,
                       "status": "pending", "created": int(time.time())})
    try:
        _pipe([["SET", _jobkey(jid), body, "EX", JOB_TTL],
               ["LPUSH", Q_KEY, jid]])
    except Exception:
        pass        # dashboard will time out and let the user retry


def claim(path, limit=10):
    if not using_redis():
        return store.relay_claim(path, limit=limit)
    try:
        ids = _cmd("RPOP", Q_KEY, int(limit))
    except Exception:
        return []
    if not ids:
        return []
    if isinstance(ids, str):
        ids = [ids]
    try:
        vals = _cmd("MGET", *[_jobkey(i) for i in ids])
    except Exception:
        return []
    jobs = []
    for v in (vals or []):
        if not v:
            continue
        try:
            d = json.loads(v)
        except Exception:
            continue
        jobs.append({"id": d.get("id"), "kind": d.get("kind"),
                     "params": d.get("params") or "{}"})
    return jobs


def result(path, jid, result=None, error=None):
    """Store a job's answer. Returns the job record ({kind, params, ...}) when
    it's known, so the caller can cache the answer; None otherwise."""
    if not using_redis():
        store.relay_result(path, jid, result=result, error=error)
        return None
    try:
        cur = _cmd("GET", _jobkey(jid))
        d = json.loads(cur) if cur else {"id": jid}
    except Exception:
        d = {"id": jid}
    if error is not None:
        d["status"] = "error"
        d["error"] = str(error)[:4000]
    else:
        d["status"] = "done"
        d["result"] = result
    d["done"] = int(time.time())
    try:
        _cmd("SET", _jobkey(jid), json.dumps(d), "EX", RESULT_TTL)
    except Exception:
        pass
    return d


def get(path, jid):
    if not using_redis():
        return store.relay_get(path, jid)
    try:
        v = _cmd("GET", _jobkey(jid))
    except Exception:
        return None
    if not v:
        return None
    try:
        d = json.loads(v)
    except Exception:
        return None
    return {"status": d.get("status"), "result": d.get("result"),
            "error": d.get("error")}


def cleanup(path):
    # Redis entries carry TTLs, so there's nothing to sweep. Fall through to the
    # Postgres sweeper only when Redis isn't in use.
    if not using_redis():
        return store.relay_cleanup(path)
