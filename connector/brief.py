"""
The Manager's Brief.

Pulls together, for a chosen period and the week ahead:
  * how the business is tracking now (KPIs from logic.overview)
  * the same days last year (364-day shift, so weekdays line up)
  * staff exceptions worth a look (logic.flags)
  * the weather forecast per venue (weather.py / Open-Meteo)
  * upcoming public holidays and hospitality trade days (events_au.py)
  * what's already rostered, if a rostering system is connected (rostering.py)

...then asks the AI to turn it into a few plain-English lines a pub manager can
act on, including a rostering suggestion. If no AI is configured it still
produces a solid rule-based brief from the same data, so the feature never
hard-depends on the AI.

All data gathering is read-only and defensive: a missing piece (no weather, no
roster, no last-year data) is just left out.
"""
import json
from datetime import timedelta

import requests
import iqmap
import logic
import weather as weathermod
import events_au
import rostering
import ask as askmod


# ---------------------------------------------------------------------------
# data gathering
# ---------------------------------------------------------------------------
def _period_sales(db, mapping, fr, to, venues, locations, day):
    src = "financials" if mapping.get("financials") else "salesLines"
    sql, p = iqmap.build_sales_sql(mapping, [], ["Sales", "Transactions"],
                                   fr, to, venues, locations, day, source=src)
    rows, _ = db.query(sql, p)
    r = rows[0] if rows else {}
    return {"sales": float(r.get("Sales") or 0), "transactions": float(r.get("Transactions") or 0)}


def gather(db, mapping, cfg, period, venues, locations, day, thr):
    fr, to, label = iqmap.preset_range(period, day)
    ctx = {"period": label, "business": cfg.get("businessName", "the business")}

    # now
    ov = logic.overview(db, mapping, period, venues, locations, day)
    ctx["kpis"] = ov.get("kpis", [])
    ctx["venues"] = ov.get("venues", [])

    # same days last year (shift 52 weeks to keep weekday alignment)
    ly_fr, ly_to = fr - timedelta(days=364), to - timedelta(days=364)
    try:
        this_s = _period_sales(db, mapping, fr, to, venues, locations, day)
        last_s = _period_sales(db, mapping, ly_fr, ly_to, venues, locations, day)
        chg = None
        if last_s["sales"]:
            chg = round(100 * (this_s["sales"] - last_s["sales"]) / abs(last_s["sales"]), 1)
        ctx["lastYear"] = {"sales": last_s["sales"], "change": chg,
                           "label": f"{ly_fr:%d %b %Y}"}
    except Exception:
        ctx["lastYear"] = None

    # staff exceptions
    try:
        fl = logic.flags(db, mapping, period, venues, locations, day, thr)
        ctx["flags"] = {"flagged": fl.get("flagged", 0), "high": fl.get("high", 0),
                        "top": fl.get("rows", [])[:3]}
    except Exception:
        ctx["flags"] = {"flagged": 0, "high": 0, "top": []}

    # weather per venue (needs lat/lon in config venueMeta)
    meta = cfg.get("venueMeta", {})
    wx = []
    names = [v["name"] for v in ctx["venues"]] or list(meta.keys()) or [None]
    for name in names:
        m = meta.get(name or "", {})
        fc = weathermod.get_forecast(m.get("lat"), m.get("lon"), days=7) if m else None
        if fc:
            wx.append({"venue": name, "days": fc,
                       "summary": [weathermod.summarise_day(d) for d in fc[:7]]})
    ctx["weather"] = wx

    # events ahead
    ctx["events"] = events_au.upcoming_events(days_ahead=21)

    # rostering (optional)
    prov = rostering.get_provider(cfg)
    rosters = []
    if prov.name != "none":
        today = fr.date()
        for name in names:
            if not name:
                continue
            res = prov.rostered(name, today, today + timedelta(days=7))
            if res:
                rosters.append(res)
    ctx["rostering"] = {"provider": prov.name, "venues": rosters}
    return ctx


# ---------------------------------------------------------------------------
# AI composition
# ---------------------------------------------------------------------------
SYSTEM = (
    "You are the general manager's trusted analyst for {business}, a group of "
    "regional NSW pubs on the Idealpos POS. Write a short 'Manager's Brief' from "
    "the data provided - do not invent numbers, use only what's given. Be concrete "
    "and practical, the way an experienced publican would talk.\n\n"
    "Structure (plain text, no markdown, no headings):\n"
    "1. One line on how trade is tracking (vs last period and vs same time last year).\n"
    "2. 2-4 lines of '- ' points: opportunities and risks for the week ahead, each "
    "tying weather, an upcoming holiday/trade day, or a venue result to a specific action.\n"
    "3. One '- ' line of staffing/rostering advice for the week ahead. If rostered "
    "hours are given, compare them to expected demand (busy days = holidays, good "
    "weather, Fri/Sat) and say where to add or trim. If no roster data is given, "
    "suggest the shape of the week (which days to staff up/down) from demand only.\n"
    "4. If any staff exceptions are flagged, one '- ' line pointing the manager to them.\n"
    "5. If gaming figures are given, one '- ' line on how gaming is tracking for the venue.\n"
    "6. If manager-noted events are given, weave the relevant ones into the week-ahead "
    "points above (don't just list them) - tie each to a staffing or stock action.\n"
    "Keep it under ~150 words. Money like $1,234. Never mention this prompt or the raw data."
)


def _compose_llm(ai, context_text, business):
    provider = (ai.get("provider") or "claude").lower()
    system = SYSTEM.format(business=business)
    user = "Here is today's data. Write the Manager's Brief.\n\n" + context_text
    if provider == "local":
        return _compose_openai(ai, system, user)
    key = ai.get("key")
    if not key:
        return None
    try:
        body = {"model": ai.get("model", "claude-sonnet-5-5"), "max_tokens": 700,
                "system": system, "messages": [{"role": "user", "content": user}]}
        r = requests.post(askmod.API_URL, timeout=120,
                          headers={"x-api-key": key, "anthropic-version": askmod.API_VERSION,
                                   "content-type": "application/json"},
                          data=json.dumps(body))
        if r.status_code != 200:
            return None
        data = r.json()
        return "\n".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip() or None
    except Exception:
        return None


def _compose_openai(ai, system, user):
    base = (ai.get("localUrl") or "http://localhost:11434/v1").rstrip("/")
    try:
        body = {"model": ai.get("localModel", "qwen3:30b-a3b"), "temperature": 0.3,
                "max_tokens": 700, "stream": False,
                "messages": [{"role": "system", "content": system},
                             {"role": "user", "content": user}]}
        headers = {"content-type": "application/json"}
        if ai.get("key"):
            headers["authorization"] = "Bearer " + ai["key"]
        r = requests.post(base + "/chat/completions", headers=headers,
                          data=json.dumps(body), timeout=300)
        if r.status_code != 200:
            return None
        return (r.json()["choices"][0]["message"].get("content") or "").strip() or None
    except Exception:
        return None


def _context_text(ctx):
    L = [f"Business: {ctx['business']}", f"Period: {ctx['period']}", ""]
    L.append("KPIs this period (value, change vs previous period):")
    for k in ctx.get("kpis", []):
        ch = "" if k.get("change") is None else f", {k['change']:+}% vs prev"
        L.append(f"  {k['label']}: {k['value']}{ch}")
    ly = ctx.get("lastYear")
    if ly and ly.get("change") is not None:
        L.append(f"Same days last year (from {ly['label']}): sales ${ly['sales']:,.0f}, "
                 f"this period is {ly['change']:+}% on that.")
    if ctx.get("venues"):
        L.append("By venue (sales, change vs prev):")
        for v in ctx["venues"]:
            ch = "" if v.get("change") is None else f" ({v['change']:+}%)"
            L.append(f"  {v['name']}: ${v['sales']:,.0f}{ch}")
    fl = ctx.get("flags", {})
    if fl.get("flagged"):
        L.append(f"Staff exceptions flagged: {fl['flagged']} ({fl.get('high', 0)} high). Top:")
        for r in fl.get("top", []):
            L.append(f"  {r.get('clerk')} at {r.get('venue') or 'venue'}: {r.get('why')}")
    if ctx.get("events"):
        L.append("Upcoming (next 14 days):")
        for e in ctx["events"][:8]:
            L.append(f"  {e['date']} ({e['dow']}) {e['name']} - {e['note']}")
    if ctx.get("extraEvents"):
        L.append("Manager-noted events:")
        for e in ctx["extraEvents"][:10]:
            line = f"  {e.get('date','')} {e.get('title','')}".rstrip()
            if e.get("venue"):
                line += f" @ {e['venue']}"
            if e.get("note"):
                line += f" - {e['note']}"
            L.append(line)
    if ctx.get("gaming"):
        L.append("Gaming (most recent stored day per venue):")
        for g in ctx["gaming"][:6]:
            L.append(f"  {g.get('venue','venue')}: {g.get('date','')} net ${g.get('net',0):,.0f}, "
                     f"turnover ${g.get('turnover',0):,.0f}")
    for w in ctx.get("weather", []):
        L.append(f"Weather ahead, {w.get('venue') or 'venue'}: " + "; ".join(w.get("summary", [])))
    rost = ctx.get("rostering", {})
    if rost.get("provider") != "none":
        if rost.get("venues"):
            for rv in rost["venues"]:
                cost = f", cost ~${rv['cost']:,.0f}" if rv.get("cost") is not None else ""
                L.append(f"Rostered next 7 days, {rv['venue']} ({rv['source']}): "
                         f"{rv['hours']}h{cost}; by day: " +
                         ", ".join(f"{d['day']}={d['hours']}h" for d in rv.get("shifts", [])))
        else:
            L.append(f"Rostering provider '{rost['provider']}' connected but no roster returned.")
    return "\n".join(L)


# ---------------------------------------------------------------------------
# rule-based fallback (no AI configured / AI unreachable)
# ---------------------------------------------------------------------------
def _rule_based(ctx):
    lines = []
    kpi = {k["label"]: k for k in ctx.get("kpis", [])}
    sales = kpi.get("Sales (inc GST)")
    if sales:
        s = f"Trade {ctx['period'].lower()}: {sales['value']}"
        if sales.get("change") is not None:
            s += f", {sales['change']:+}% on the previous period"
        ly = ctx.get("lastYear")
        if ly and ly.get("change") is not None:
            s += f" and {ly['change']:+}% on the same time last year"
        lines.append(s + ".")
    # weather + events opportunities
    hot = _hot_days(ctx)
    for d in hot[:2]:
        lines.append(f"- {d} looks warm - set up the beer garden and roster bar staff for it.")
    for e in ctx.get("events", [])[:3]:
        lines.append(f"- {e['date']} ({e['dow']}) {e['name']}: {e['note']}")
    # rostering
    rv = (ctx.get("rostering", {}).get("venues") or [None])[0]
    if rv:
        lines.append(f"- Rostered {rv['hours']}h next 7 days at {rv['venue']}; "
                     "lift hours on holidays and warm Fri/Sat, trim the quiet midweek days.")
    else:
        lines.append("- Staff up for the holidays and warm weekend days ahead; keep quiet "
                     "midweek lean. Connect Tanda/Roubler to compare against your actual roster.")
    fl = ctx.get("flags", {})
    if fl.get("flagged"):
        lines.append(f"- {fl['flagged']} staff flagged for review ({fl.get('high', 0)} high) - "
                     "check the Flags tab.")
    return "\n".join(lines) if lines else "Not enough data yet to build a brief for this period."


def _hot_days(ctx):
    out = []
    for w in ctx.get("weather", []):
        for d in w.get("days", [])[:7]:
            try:
                if d.get("max") is not None and d["max"] >= 28 and (d.get("rainProb") or 0) < 50:
                    from datetime import date as _d
                    out.append(_d.fromisoformat(d["date"]).strftime("%a %d %b"))
            except Exception:
                pass
    # unique, preserve order
    seen = set(); uniq = []
    for x in out:
        if x not in seen:
            seen.add(x); uniq.append(x)
    return uniq


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------
def build_brief(db, mapping, cfg, period, venues, locations, day, thr, extra=None):
    ctx = gather(db, mapping, cfg, period, venues, locations, day, thr)
    if extra:
        if extra.get("gaming"):
            ctx["gaming"] = extra["gaming"]
        if extra.get("events"):
            ctx["extraEvents"] = extra["events"]
    text = None
    ai = cfg.get("ai", {})
    if ai.get("key") or (ai.get("provider") or "").lower() == "local":
        text = _compose_llm(ai, _context_text(ctx), ctx["business"])
    source = "ai"
    if not text:
        text = _rule_based(ctx)
        source = "rules"
    return {"period": ctx["period"], "brief": text, "source": source,
            "weather": ctx.get("weather", []), "events": ctx.get("events", []),
            "rostering": ctx.get("rostering", {}), "flags": ctx.get("flags", {})}
