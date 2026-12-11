"""
Builds SQL from the same idealpos-map.json the desktop tool uses, so the web
app and the desktop app ask the database the same questions. Read-only.

pyodbc qmark (?) parameters are used throughout, so literal % and [ ] in the
mapping SQL need no escaping.
"""
import json
import re
from datetime import datetime, date, timedelta

JOIN_ORDER = ["item", "dept", "grp", "clerk", "pos", "loc", "site", "cust"]


def load_mapping(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def _measures(mapping):
    return {m["name"]: m["expr"] for m in mapping.get("measures", [])}


def _dims(mapping):
    return {d["name"]: d for d in mapping.get("dimensions", [])}


def _collect_joins(mapping, needed):
    """Return join SQL strings in a dependency-safe order."""
    joins = mapping.get("joins", {})
    out = []
    for name in JOIN_ORDER:
        if name in needed and name in joins:
            out.append(joins[name])
    return out


# ----------------------------------------------------------------------------
# Trading-day period helpers
# ----------------------------------------------------------------------------
def preset_range(preset, day_start_hour):
    """Return (from_dt, to_dt, label). Window is [from, to) with the trading-day
    hour offset baked into the endpoints, matching the desktop tool."""
    h = int(day_start_hour)
    today = date.today()
    # if it's before the trading-day rollover, 'today' trading day began yesterday
    def win(fd, td):
        return (datetime(fd.year, fd.month, fd.day) + timedelta(hours=h),
                datetime(td.year, td.month, td.day) + timedelta(days=1, hours=h))
    dow = today.weekday()  # Monday=0
    p = preset.lower()
    if p in ("yesterday", ""):
        f = t = today - timedelta(days=1); lbl = "Yesterday"
    elif p == "today":
        f = t = today; lbl = "Today"
    elif p == "this week":
        f = today - timedelta(days=dow); t = today; lbl = "This week"
    elif p == "last week":
        f = today - timedelta(days=dow + 7); t = f + timedelta(days=6); lbl = "Last week"
    elif p == "last 7 days":
        f = today - timedelta(days=7); t = today - timedelta(days=1); lbl = "Last 7 days"
    elif p == "this month":
        f = today.replace(day=1); t = today; lbl = "This month"
    elif p == "last month":
        first_this = today.replace(day=1)
        t = first_this - timedelta(days=1); f = t.replace(day=1); lbl = "Last month"
    elif p == "last 30 days":
        f = today - timedelta(days=30); t = today - timedelta(days=1); lbl = "Last 30 days"
    else:
        f = t = today - timedelta(days=1); lbl = "Yesterday"
    fr, to = win(f, t)
    return fr, to, lbl


def previous_range(from_dt, to_dt):
    """The comparison window for 'vs previous'.

    For day- and week-length windows, compare against the SAME weekdays one week
    earlier (e.g. this Mon-Fri vs last Mon-Fri, or a single day vs the same day
    last week) so the comparison is like-for-like and matches the gaming view.
    For longer windows (this/last month, last 30 days) keep the immediately
    preceding block of equal length.
    """
    span = to_dt - from_dt
    delta = timedelta(days=7) if span <= timedelta(days=8) else span
    return from_dt - delta, to_dt - delta


# ----------------------------------------------------------------------------
# Sales query
# ----------------------------------------------------------------------------
def _time_dim_expr(name, date_col, h):
    c = f"s.{_q(date_col)}"
    return {
        "Trading date": f"CAST(DATEADD(hour, -{h}, {c}) AS date)",
        "Hour of day": f"DATEPART(hour, {c})",
        "Day of week": f"DATENAME(weekday, {c})",
        "Week starting": f"DATEADD(day, -((DATEPART(weekday, {c}) + @@DATEFIRST - 2) % 7), CAST(DATEADD(hour, -{h}, {c}) AS date))",
        "Month": f"CONVERT(char(7), {c}, 126)",
    }.get(name)


def build_sales_sql(mapping, dim_names, measure_names, from_dt, to_dt,
                    venues=None, locations=None, day_start_hour=4, source="salesLines"):
    if source == "financials" and mapping.get("financials"):
        sl = mapping["financials"]
        meas = {m["name"]: m["expr"] for m in sl.get("measures", [])}
    else:
        sl = mapping["salesLines"]
        meas = _measures(mapping)
    table = sl["table"]
    date_col = sl["dateColumn"]
    h = int(day_start_hour)
    dims = _dims(mapping)
    venues = [v for v in (venues or []) if v]
    locations = [l for l in (locations or []) if l]

    select, group, needed = [], [], set()
    for n in dim_names:
        tex = _time_dim_expr(n, date_col, h)
        if tex:
            select.append(f"{tex} AS [{n}]")
            group.append(tex)
            continue
        d = dims.get(n)
        if not d:
            continue
        select.append(f"{d['expr']} AS [{n}]")
        group.append(d["expr"])
        needed.update(d.get("joins", []))
    if not select:
        select.append("N'All' AS [Total]")
    for mn in measure_names:
        if mn in meas:
            select.append(f"{meas[mn]} AS [{mn}]")

    params = [from_dt, to_dt]
    where = [f"s.{_q(date_col)} >= ?", f"s.{_q(date_col)} < ?"]
    if sl.get("filter"):
        where.insert(0, f"({sl['filter']})")
    if venues:
        needed.add("site")
        where.append("st.Description IN (%s)" % ",".join("?" * len(venues)))
        params += venues
    if locations:
        needed.add("loc")
        where.append("lo.Description IN (%s)" % ",".join("?" * len(locations)))
        params += locations

    joins = _collect_joins(mapping, needed)
    sql = "SELECT " + ", ".join(select) + "\nFROM " + table + " s\n" + "\n".join(joins)
    sql += "\nWHERE " + " AND ".join(where)
    if group:
        sql += "\nGROUP BY " + ", ".join(group)
    return sql, params


# ----------------------------------------------------------------------------
# Function events (voids, refunds, discounts, no-sales ...)
# ----------------------------------------------------------------------------
BUCKET_PATTERNS = [
    ("VoidSale", re.compile(r"^void sales", re.I)),
    ("ItemVoid", re.compile(r"^void( mode)?\s*$", re.I)),
    ("Refund", re.compile(r"refund", re.I)),
    ("NoSale", re.compile(r"no ?sale", re.I)),
    ("Discount", re.compile(r"discount|promotion", re.I)),
]


def flag_bucket(name):
    for b, pat in BUCKET_PATTERNS:
        if pat.search(name or ""):
            return b
    return None


def _event_where(ev, from_dt, to_dt, venues, locations):
    params = []
    where = []
    dc = ev.get("dateColumn")
    if ev.get("where"):
        where.append("(" + ev["where"] + ")")
    if dc:
        where.append(f"e.{_q(dc)} >= ?"); where.append(f"e.{_q(dc)} < ?")
        params += [from_dt, to_dt]
    if venues and ev.get("siteExpr"):
        where.append(f"{ev['siteExpr']} IN (%s)" % ",".join("?" * len(venues)))
        params += venues
    if locations and ev.get("locationColumn"):
        where.append(f"{ev['locationColumn']} IN (%s)" % ",".join("?" * len(locations)))
        params += locations
    return (" WHERE " + " AND ".join(where)) if where else "", params


def build_func_sql(mapping, events, dims, from_dt, to_dt, venues=None, locations=None):
    """One UNION-ALL block per event. dims subset of ['Idealpos site','Clerk','Function']."""
    venues = [v for v in (venues or []) if v]
    locations = [l for l in (locations or []) if l]
    parts, params = [], []
    for ev in events:
        sel, grp = [], []
        if "Function" in dims:
            nm = ev["name"].replace("'", "''")
            sel.append(f"CAST(N'{nm}' AS nvarchar(200)) AS [Function]")
        if "Clerk" in dims:
            ck = ev.get("clerkExpr") or (f"e.{_q(ev['clerkColumn'])}" if ev.get("clerkColumn") else None)
            if ck:
                sel.append(f"CAST({ck} AS nvarchar(100)) AS [Clerk]"); grp.append(ck)
            else:
                sel.append("CAST(N'(not mapped)' AS nvarchar(100)) AS [Clerk]")
        if "Idealpos site" in dims and ev.get("siteExpr"):
            sel.append(f"CAST({ev['siteExpr']} AS nvarchar(100)) AS [Idealpos site]"); grp.append(ev["siteExpr"])
        if not sel:
            sel.append("N'All' AS [Total]")
        cnt = f"SUM(CAST(e.{_q(ev['countColumn'])} AS decimal(18,3)))" if not _is_expr(ev.get("countColumn")) else f"SUM(CAST({ev['countColumn']} AS decimal(18,3)))"
        amt = f"SUM(CAST({_colref(ev.get('amountColumn'))} AS decimal(18,2)))"
        sel.append(f"{cnt} AS [Count]")
        sel.append(f"{amt} AS [Amount]")
        frm = f"{ev['table']} e {ev.get('joins','')}"
        w, p = _event_where(ev, from_dt, to_dt, venues, locations)
        block = "SELECT " + ", ".join(sel) + "\nFROM " + frm + w
        if grp:
            block += "\nGROUP BY " + ", ".join(grp)
        parts.append(block); params += p
    return "\nUNION ALL\n".join(parts), params


def build_single_void_sql(mapping, from_dt, to_dt, threshold, venues=None, locations=None):
    """Largest single whole-sale void per clerk, and how many single voids break the limit."""
    venues = [v for v in (venues or []) if v]
    locations = [l for l in (locations or []) if l]
    ev = None
    for e in mapping.get("functionEvents", []):
        if flag_bucket(e["name"]) == "VoidSale":
            ev = e; break
    if not ev or not ev.get("amountColumn"):
        return None, []
    ck = ev.get("clerkExpr") or (f"e.{_q(ev['clerkColumn'])}" if ev.get("clerkColumn") else None)
    if not ck:
        return None, []
    sel, grp = [], []
    if ev.get("siteExpr"):
        sel.append(f"CAST({ev['siteExpr']} AS nvarchar(100)) AS [Idealpos site]"); grp.append(ev["siteExpr"])
    sel.append(f"CAST({ck} AS nvarchar(100)) AS [Clerk]"); grp.append(ck)
    ax = f"ABS(CAST({_colref(ev.get('amountColumn'))} AS decimal(18,2)))"
    params = [threshold]                     # used in the SELECT CASE
    sel.append(f"MAX({ax}) AS [MaxSingleVoid]")
    sel.append(f"SUM(CASE WHEN {ax} >= ? THEN 1 ELSE 0 END) AS [BigVoidCount]")
    frm = f"{ev['table']} e {ev.get('joins','')}"
    w, p = _event_where(ev, from_dt, to_dt, venues, locations)
    params += p
    sql = "SELECT " + ", ".join(sel) + "\nFROM " + frm + w + "\nGROUP BY " + ", ".join(grp)
    return sql, params


# ----------------------------------------------------------------------------
# small helpers
# ----------------------------------------------------------------------------
def _q(name):
    name = (name or "").strip()
    if name.startswith("[") or re.search(r"[().\s]", name):
        return name
    return "[" + name.replace("]", "]]") + "]"


def _is_expr(v):
    return bool(v) and bool(re.search(r"[.\(\s\[]", v))


def _colref(v):
    """A bare column gets the e. alias; an expression (q.Amount, CASE ...) is used as-is."""
    v = (v or "").strip()
    if not v:
        return "NULL"
    if re.search(r"[.\(\s\[]", v):
        return v
    return "e." + _q(v)


# ----------------------------------------------------------------------------
# read-only guard (mirrors the desktop Test-ReadOnlySql) for the Ask feature
# ----------------------------------------------------------------------------
_BAD = re.compile(r"(?i)\b(INSERT|UPDATE|DELETE|MERGE|DROP|ALTER|CREATE|TRUNCATE|EXEC|"
                  r"EXECUTE|GRANT|REVOKE|DENY|BACKUP|RESTORE|DBCC|SHUTDOWN|KILL|RECONFIGURE|"
                  r"INTO|OPENROWSET|OPENQUERY|OPENDATASOURCE|BULK|WAITFOR|USE|SP_\w+|XP_\w+)\b")


def readonly_error(sql):
    s = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    s = re.sub(r"--[^\r\n]*", " ", s)
    s = re.sub(r"N?'(?:[^']|'')*'", "''", s)
    s = s.strip().lstrip(";").strip()
    if not re.match(r"(?i)^(SELECT|WITH)\b", s):
        return "Only SELECT or WITH queries are allowed."
    if re.search(r";\s*\S", s):
        return "Only one statement per query."
    m = _BAD.search(s)
    if m:
        return f"Blocked keyword: {m.group(1)}. This tool is read-only."
    return None


def build_tender_sql(mapping, from_dt, to_dt, venues=None, locations=None):
    """Takings by tender type (FuncSalesAmount by Index, named via FunctionDescriptors)."""
    t = mapping.get("tenders")
    if not t or not t.get("from"):
        return None, []
    venues = [v for v in (venues or []) if v]
    locations = [l for l in (locations or []) if l]
    params = [from_dt, to_dt]
    where = [f"{t['dateColumn']} >= ?", f"{t['dateColumn']} < ?"]
    if t.get("where"):
        where.append(f"({t['where']})")
    if venues and t.get("venueExpr"):
        where.append(f"{t['venueExpr']} IN (%s)" % ",".join("?" * len(venues))); params += venues
    if locations and t.get("locationExpr"):
        where.append(f"{t['locationExpr']} IN (%s)" % ",".join("?" * len(locations))); params += locations
    sql = (f"SELECT {t['nameExpr']} AS [Tender], SUM(CAST({t['amountColumn']} AS decimal(18,2))) AS [Amount], "
           f"COUNT(*) AS [Count]\nFROM {t['from']}\nWHERE " + " AND ".join(where) +
           f"\nGROUP BY {t['nameExpr']}, {t['orderColumn']}\nORDER BY {t['orderColumn']}")
    return sql, params
