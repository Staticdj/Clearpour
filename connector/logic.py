"""
Overview and Flags, built on the mapping-driven SQL in iqmap and the read-only Db.
Mirrors the desktop tool's Overview dashboard and Flags-to-review page.
"""
import statistics
import iqmap


def _has_venues(mapping):
    return any(d["name"] == "Idealpos site" for d in mapping.get("dimensions", []))


def _one(rows, col, default=0.0):
    if not rows:
        return default
    v = rows[0].get(col)
    return float(v) if v is not None else default


def _flag_events(mapping):
    return [e for e in mapping.get("functionEvents", []) if iqmap.flag_bucket(e["name"])]


# ----------------------------------------------------------------------------
# Overview
# ----------------------------------------------------------------------------
def overview(db, mapping, period, venues, locations, day_start_hour):
    fr, to, label = iqmap.preset_range(period, day_start_hour)
    pf, pt = iqmap.previous_range(fr, to)
    hasv = _has_venues(mapping)
    out = {"period": label}

    fin = bool(mapping.get("financials"))

    def sales(dims, measures, a, b, source="salesLines"):
        sql, p = iqmap.build_sales_sql(mapping, dims, measures, a, b, venues, locations, day_start_hour, source=source)
        rows, _ = db.query(sql, p)
        return rows

    def money(dims, measures, a, b):
        return sales(dims, measures, a, b, source=("financials" if fin else "salesLines"))

    # headline, current vs previous (Idealpos's own per-transaction figures when available)
    M = ["Sales", "Transactions", "Sales ex tax", "GP"] if fin else ["Sales", "Transactions", "Qty", "Sales ex tax", "GP"]
    cur = money([], M, fr, to)
    prev = money([], M, pf, pt)
    c = {k: _one(cur, k) for k in M}
    pv = {k: _one(prev, k) for k in M}
    avg = c["Sales"] / c["Transactions"] if c["Transactions"] else 0
    pavg = pv["Sales"] / pv["Transactions"] if pv["Transactions"] else 0
    gp = 100 * c["GP"] / c["Sales ex tax"] if c["Sales ex tax"] else 0
    pgp = 100 * pv["GP"] / pv["Sales ex tax"] if pv["Sales ex tax"] else 0
    out["kpis"] = [
        _kpi("Sales (inc GST)", c["Sales"], pv["Sales"], money=True, up_good=True),
        _kpi("Transactions", c["Transactions"], pv["Transactions"], up_good=True),
        _kpi("Average sale", avg, pavg, money=True, up_good=True),
        _kpi("Gross profit %", gp, pgp, pct=True, up_good=True),
    ]

    # venues
    if hasv:
        vc = money(["Idealpos site"], ["Sales"], fr, to)
        vp = {r["Idealpos site"]: float(r.get("Sales") or 0) for r in money(["Idealpos site"], ["Sales"], pf, pt)}
        vlist = []
        for r in vc:
            name = r.get("Idealpos site") or "(none)"
            s = float(r.get("Sales") or 0)
            vlist.append({"name": name, "sales": s, "change": _chg(s, vp.get(name))})
        vlist.sort(key=lambda x: -x["sales"])
        out["venues"] = vlist

    # busy hours
    hrows = money(["Hour of day"], ["Sales"], fr, to)
    out["hours"] = sorted(
        [{"hour": int(r["Hour of day"]), "sales": float(r.get("Sales") or 0)}
         for r in hrows if r.get("Hour of day") is not None],
        key=lambda x: x["hour"])

    # top sellers
    irows = sales(["Stock item", "Description"], ["Qty", "Sales", "Sales ex tax", "GP"], fr, to)
    for r in irows:
        ex = float(r.get("Sales ex tax") or 0)
        r["GP %"] = round(100 * float(r.get("GP") or 0) / ex, 1) if ex else None
    irows.sort(key=lambda r: -(float(r.get("Sales") or 0)))
    out["items"] = irows[:10]

    # category breakdown: Food vs Beverage (Idealpos's own flag), with groups
    crows = sales(["Sales category", "Group"], ["Sales", "Sales ex tax", "GP"], fr, to)
    pcat = {(r.get("Sales category") or "Other"): float(r.get("Sales") or 0)
            for r in sales(["Sales category"], ["Sales"], pf, pt)}
    cats = {}
    for r in crows:
        cat = r.get("Sales category") or "Other"
        grp = r.get("Group") or "(none)"
        s = float(r.get("Sales") or 0)
        d = cats.setdefault(cat, {"name": cat, "sales": 0.0, "ex": 0.0, "gp": 0.0, "groups": {}})
        d["sales"] += s
        d["ex"] += float(r.get("Sales ex tax") or 0)
        d["gp"] += float(r.get("GP") or 0)
        d["groups"][grp] = d["groups"].get(grp, 0.0) + s
    order = {"Food": 0, "Beverage": 1, "Other": 2}
    clist = []
    for d in sorted(cats.values(), key=lambda x: order.get(x["name"], 9)):
        groups = sorted(({"name": k, "sales": round(v, 2)} for k, v in d["groups"].items()),
                        key=lambda x: -x["sales"])
        clist.append({"name": d["name"], "sales": round(d["sales"], 2),
                      "gpPct": round(100 * d["gp"] / d["ex"], 1) if d["ex"] else None,
                      "change": _chg(d["sales"], pcat.get(d["name"])),
                      "groups": groups})
    out["categories"] = clist

    # takings by tender
    tsql, tp = iqmap.build_tender_sql(mapping, fr, to, venues, locations)
    if tsql:
        trows, _ = db.query(tsql, tp)
        tlist = [{"name": r.get("Tender") or "?", "amount": float(r.get("Amount") or 0), "count": int(r.get("Count") or 0)}
                 for r in trows if float(r.get("Amount") or 0) != 0]
        tlist.sort(key=lambda x: -x["amount"])
        out["tenders"] = tlist
        out["tenderTotal"] = round(sum(x["amount"] for x in tlist), 2)

    # function tiles + watch list
    evs = _flag_events(mapping)
    if evs:
        tiles, watch = _functions(db, mapping, evs, fr, to, pf, pt, venues, locations)
        out["funcTiles"] = tiles
        out["watch"] = watch
    return out


def _functions(db, mapping, evs, fr, to, pf, pt, venues, locations):
    # Overview focuses on voids, refunds and no-sales (not every discount sub-type)
    key = [e for e in evs if iqmap.flag_bucket(e["name"]) in ("VoidSale", "ItemVoid", "Refund", "NoSale")]
    if not key:
        return [], []

    def q(a, b, dims):
        sql, p = iqmap.build_func_sql(mapping, key, dims, a, b, venues, locations)
        rows, _ = db.query(sql, p)
        return rows
    cur = q(fr, to, ["Function"])
    prev = q(pf, pt, ["Function"])
    curm = {r["Function"]: r for r in cur}
    prevm = {r["Function"]: r for r in prev}
    tiles = []
    import re as _re
    for e in key:
        n = e["name"]
        cc = float((curm.get(n) or {}).get("Count") or 0)
        ca = abs(float((curm.get(n) or {}).get("Amount") or 0))
        pc = float((prevm.get(n) or {}).get("Count") or 0)
        # 'Void sales' / 'Void mode' only earn a tile when they've actually been used
        if _re.match(r"(?i)^void (sales|mode)", n) and cc == 0 and pc == 0:
            continue
        money = not _re.search(r"(?i)no ?sale", n)
        tiles.append({"name": n, "count": cc, "amount": ca, "prevCount": pc,
                      "value": _money(ca) if money else f"{int(cc):,}", "money": money})
    # watch list: clerk x function
    wrows = q(fr, to, ["Clerk", "Function"])
    byc = {}
    for r in wrows:
        clk = r.get("Clerk") or "(unknown)"
        d = byc.setdefault(clk, {"clerk": clk, "total": 0.0, "amount": 0.0})
        d[r["Function"]] = d.get(r["Function"], 0) + float(r.get("Count") or 0)
        d["total"] += float(r.get("Count") or 0)
        d["amount"] += abs(float(r.get("Amount") or 0))
    watch = sorted(byc.values(), key=lambda x: -x["total"])[:12]
    return tiles, watch


# ----------------------------------------------------------------------------
# Flags
# ----------------------------------------------------------------------------
def daily_summary(db, mapping, venue, day_start_hour, thr, period="yesterday"):
    """Raw per-venue daily POS summary for pushing to the Clearpour cloud.
    Compares the trading day against the same weekday a week earlier. `venue` is
    an Idealpos site name, or None to treat the whole database as one site."""
    import datetime as _dt
    fr, to, label = iqmap.preset_range(period, day_start_hour)
    pf, pt = fr - _dt.timedelta(days=7), to - _dt.timedelta(days=7)
    fin = bool(mapping.get("financials"))
    source = "financials" if fin else "salesLines"
    M = ["Sales", "Transactions", "Sales ex tax", "GP"] if fin else \
        ["Sales", "Transactions", "Qty", "Sales ex tax", "GP"]
    vfilter = [venue] if venue else None

    def headline(a, b):
        sql, p = iqmap.build_sales_sql(mapping, [], M, a, b, vfilter, None,
                                       day_start_hour, source=source)
        rows, _ = db.query(sql, p)
        return {k: _one(rows, k) for k in M}

    c, pv = headline(fr, to), headline(pf, pt)
    sales, txns = c["Sales"], c["Transactions"]
    avg = sales / txns if txns else 0.0
    gp = 100 * c["GP"] / c["Sales ex tax"] if c["Sales ex tax"] else 0.0

    def chg(cur, prev):
        return round(100 * (cur - prev) / prev, 1) if prev else None

    fl = flags(db, mapping, period, vfilter, None, day_start_hour, thr)

    # Food/Beverage split from sales lines, stored so the cloud "day brief" can
    # show Bar (Beverage) vs Food per day without a live connector round-trip.
    def _cat_agg(a, b):
        sql, p = iqmap.build_sales_sql(mapping, ["Sales category"],
                                       ["Sales", "Sales ex tax", "GP"], a, b,
                                       vfilter, None, day_start_hour, source="salesLines")
        rows, _ = db.query(sql, p)
        out = {}
        for r in rows:
            nm = r.get("Sales category") or "Other"
            d = out.setdefault(nm, {"sales": 0.0, "ex": 0.0, "gp": 0.0})
            d["sales"] += float(r.get("Sales") or 0)
            d["ex"] += float(r.get("Sales ex tax") or 0)
            d["gp"] += float(r.get("GP") or 0)
        return out
    try:
        cnow, cprev = _cat_agg(fr, to), _cat_agg(pf, pt)
        order = {"Food": 0, "Beverage": 1, "Other": 2}
        categories = [{"name": n, "sales": round(cnow[n]["sales"], 2),
                       "gpPct": round(100 * cnow[n]["gp"] / cnow[n]["ex"], 1) if cnow[n]["ex"] else None,
                       "change": chg(cnow[n]["sales"], (cprev.get(n) or {}).get("sales"))}
                      for n in sorted(cnow, key=lambda x: order.get(x, 9))]
    except Exception:
        categories = []

    return {
        "venue": venue, "businessDate": fr.date().isoformat(),
        "salesInc": round(sales, 2), "salesEx": round(c["Sales ex tax"], 2),
        "transactions": int(txns), "avgSale": round(avg, 2), "gpPct": round(gp, 1),
        "salesChange": chg(sales, pv["Sales"]), "txnChange": chg(txns, pv["Transactions"]),
        "flagged": fl.get("flagged", 0), "highFlags": fl.get("high", 0),
        "extra": {"categories": categories},
    }


def list_venues(db, mapping):
    """Idealpos site names from the mapping's venue lookup (dbo.Sites)."""
    vq = (mapping.get("lists") or {}).get("venues")
    if not vq:
        return []
    rows, _ = db.query(vq)
    return [r.get("Venue") for r in rows if r.get("Venue")]


def flags(db, mapping, period, venues, locations, day_start_hour, thr):
    fr, to, label = iqmap.preset_range(period, day_start_hour)
    hasv = _has_venues(mapping)
    vdim = ["Idealpos site"] if hasv else []
    evs = _flag_events(mapping)
    if not evs:
        return {"period": label, "rows": [], "flagged": 0, "clerks": 0,
                "note": "No void/refund/discount events in the mapping."}

    fsql, fp = iqmap.build_func_sql(mapping, evs, vdim + ["Clerk", "Function"], fr, to, venues, locations)
    frows, _ = db.query(fsql, fp)
    src = "financials" if mapping.get("financials") else "salesLines"
    ssql, sp = iqmap.build_sales_sql(mapping, vdim + ["Clerk"], ["Sales"], fr, to, venues, locations, day_start_hour, source=src)
    srows, _ = db.query(ssql, sp)
    vsql, vp = iqmap.build_single_void_sql(mapping, fr, to, thr["VoidSale"], venues, locations)
    vrows = []
    if vsql:
        vrows, _ = db.query(vsql, vp)

    rows, flagged, total = _compute_flags(frows, srows, vrows, thr, hasv)
    high = sum(1 for r in rows if r["level"] == "High")
    return {"period": label, "rows": rows, "flagged": flagged, "clerks": total,
            "high": high, "multiVen": hasv and len({r.get("venue") for r in rows}) > 1}


def _vkey(r, hasv):
    return (r.get("Idealpos site") or "" if hasv else "", r.get("Clerk") or "")


def _compute_flags(frows, srows, vrows, thr, hasv):
    clerks = {}

    def mk(ven, clk):
        k = (ven, clk)
        if k not in clerks:
            clerks[k] = dict(venue=ven, clerk=clk, Sales=0.0, VoidSale=0.0, ItemVoid=0.0,
                             Refund=0.0, Discount=0.0, NoSale=0.0)
        return clerks[k]

    for r in srows:
        clk = r.get("Clerk")
        if not clk:
            continue
        mk(r.get("Idealpos site") or "", clk)["Sales"] += float(r.get("Sales") or 0)
    for r in frows:
        clk = r.get("Clerk")
        if not clk:
            continue
        b = iqmap.flag_bucket(r.get("Function", ""))
        if not b:
            continue
        c = mk(r.get("Idealpos site") or "", clk)
        cnt = float(r.get("Count") or 0); amt = abs(float(r.get("Amount") or 0))
        if b == "VoidSale":
            c["VoidSale"] += amt
        elif b == "ItemVoid":
            c["ItemVoid"] += amt
        elif b == "Refund":
            c["Refund"] += amt
        elif b == "Discount":
            c["Discount"] += amt
        elif b == "NoSale":
            c["NoSale"] += cnt
    vlook = {}
    for r in vrows:
        k = (r.get("Idealpos site") or "", r.get("Clerk") or "")
        mx = float(r.get("MaxSingleVoid") or 0); bg = float(r.get("BigVoidCount") or 0)
        cur = vlook.get(k)
        if not cur:
            vlook[k] = {"max": mx, "big": bg}
        else:
            cur["max"] = max(cur["max"], mx); cur["big"] += bg

    # per-venue medians (per $1000 sales)
    byv = {}
    for c in clerks.values():
        byv.setdefault(c["venue"], []).append(c)
    med = {}
    for v, cs in byv.items():
        elig = [c for c in cs if c["Sales"] >= thr["MinSales"]]
        med[v] = {}
        for f in ("ItemVoid", "Refund", "Discount", "NoSale"):
            rates = [1000 * c[f] / c["Sales"] for c in elig if c["Sales"] >= 1]
            med[v][f] = statistics.median(rates) if rates else 0

    rows = []
    flagged = 0
    labels = {"ItemVoid": "Item voids", "Refund": "Refunds", "Discount": "Discounts", "NoSale": "No-sales"}
    for c in clerks.values():
        reasons = []
        score = 0.0
        vk = vlook.get((c["venue"], c["clerk"]))
        if vk and vk["big"] >= 1 and thr["VoidSale"] > 0:
            if vk["big"] == 1:
                reasons.append(f"A sale of {_money(vk['max'])} voided in full (over {_money(thr['VoidSale'])})")
            else:
                reasons.append(f"{int(vk['big'])} sales voided in full over {_money(thr['VoidSale'])} (largest {_money(vk['max'])})")
            score += vk["max"] / max(thr["VoidSale"], 1) + vk["big"]
        for f, lim, money in (("Refund", thr["Refund"], True), ("ItemVoid", thr["ItemVoid"], True),
                              ("Discount", thr["Discount"], True), ("NoSale", thr["NoSale"], False)):
            if lim > 0 and c[f] >= lim:
                reasons.append(f"{labels[f]} {_money(c[f]) if money else int(c[f])} (limit {_money(lim) if money else int(lim)})")
                score += c[f] / lim
        if c["Sales"] >= thr["MinSales"]:
            m = med[c["venue"]]
            for f in ("ItemVoid", "Refund", "Discount", "NoSale"):
                rate = 1000 * c[f] / c["Sales"] if c["Sales"] >= 1 else 0
                if m[f] > 0 and rate >= thr["OutlierX"] * m[f] and c[f] > 0:
                    x = round(rate / m[f], 1)
                    reasons.append(f"{labels[f]} {x}x the venue average")
                    score += x
        if not reasons:
            continue
        flagged += 1
        rows.append({
            "venue": c["venue"], "clerk": c["clerk"], "sales": round(c["Sales"], 2),
            "voidSales": round(c["VoidSale"], 2), "itemVoids": round(c["ItemVoid"], 2),
            "refunds": round(c["Refund"], 2), "discounts": round(c["Discount"], 2),
            "noSales": int(c["NoSale"]), "why": "; ".join(reasons),
            "level": "High" if len(reasons) >= 2 else "Medium", "score": round(score, 2),
        })
    rows.sort(key=lambda r: -r["score"])
    return rows, flagged, len(clerks)


# ----------------------------------------------------------------------------
# formatting helpers
# ----------------------------------------------------------------------------
def _money(v):
    return "${:,.2f}".format(v or 0)


def _chg(cur, prev):
    if not prev:
        return None
    return round(100 * (cur - prev) / abs(prev), 1)


def _kpi(label, cur, prev, money=False, pct=False, up_good=True):
    if pct:
        val = "{:.1f}%".format(cur)
    elif money:
        val = _money(cur)
    else:
        val = "{:,.0f}".format(cur)
    return {"label": label, "value": val, "change": _chg(cur, prev), "upGood": up_good}
