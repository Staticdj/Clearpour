"""
Server-rendered gaming page for the Clearpour cloud app. Styled to match the
main dashboard (app.html): dark sticky header, light cards, KPI grid. Gaming
data only - POS lives on the main dashboard. Data is embedded by the /gaming
route, so the page needs no client-side token.
"""
import json


def _aud(v, nd=0):
    if v is None:
        return "-"
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "-"
    s = f"${abs(v):,.{nd}f}"
    return f"-{s}" if v < 0 else s


def _date(iso):
    """'2026-12-09' -> '09/12/2026'. Returns the input unchanged if unparseable."""
    try:
        y, m, d = str(iso).split("-")
        return f"{d}/{m}/{y}"
    except Exception:
        return iso or "-"


_MARK = ('<svg viewBox="0 0 24 24" style="width:17px;height:17px;flex:none" aria-hidden="true">'
         '<defs><linearGradient id="cpg" x1="0" y1="0" x2="0" y2="1">'
         '<stop offset="0" stop-color="#b5631f"/><stop offset="1" stop-color="#15706b"/></linearGradient></defs>'
         '<path d="M6 4H18L16.4 20.2A1.6 1.6 0 0 1 14.8 21.6H9.2A1.6 1.6 0 0 1 7.6 20.2Z" fill="url(#cpg)"/>'
         '<path d="M6.3 8H17.7" stroke="#fff" stroke-opacity=".55" stroke-width="1.4"/>'
         '<path d="M8.2 6L7.7 19" stroke="#fff" stroke-opacity=".3" stroke-width="1" stroke-linecap="round"/></svg>')

_HEAD = """<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<link rel="icon" href="/favicon.svg"><title>Clearpour - Gaming</title>
<style>
:root{--bg:#F3F4F6;--card:#fff;--ink:#111827;--mut:#6B7280;--line:#E5E7EB;
--green:#15803D;--red:#B91C1C;--copper:#b5631f}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 -apple-system,Segoe UI,Roboto,sans-serif}
header{position:sticky;top:0;background:#111827;color:#fff;padding:10px 14px;z-index:10}
.hrow{display:flex;align-items:center;justify-content:space-between;gap:10px;max-width:760px;margin:0 auto}
.brand{display:flex;align-items:center;gap:8px}
.brand .nm{font-weight:600;font-size:17px}
.hright{display:flex;align-items:center;gap:8px}
.hlink{background:#374151;color:#fff;border:0;border-radius:8px;padding:6px 10px;font-size:12px;text-decoration:none}
.sub{max-width:760px;margin:9px auto 0;color:#D1D5DB;font-size:12.5px}
.sub b{color:#fff;font-weight:600}
.filters{display:flex;gap:8px;overflow-x:auto;-webkit-overflow-scrolling:touch;max-width:760px;margin:10px auto 0;padding-bottom:2px}
.filters a{background:#1F2937;color:#fff;border:1px solid #374151;border-radius:8px;padding:7px 11px;font-size:13px;white-space:nowrap;text-decoration:none}
.filters a.on{background:var(--copper);border-color:var(--copper)}
main{max-width:760px;margin:0 auto;padding:12px 12px 70px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:14px;margin-bottom:12px}
.h2{font-weight:600;font-size:15px;margin:0 0 2px}
.sub2{color:var(--mut);font-size:12px;margin-bottom:10px}
.daypick{display:flex;align-items:center;gap:10px;padding:12px 14px}
.daypick label{font-size:13px;font-weight:600;color:var(--mut)}
.daypick select{flex:1;max-width:220px;padding:9px 10px;border:1px solid var(--line);border-radius:9px;font:inherit;background:var(--card)}
.briefgrid{display:grid;grid-template-columns:1fr 1fr 1fr;gap:10px}
.briefc{border:1px solid var(--line);border-radius:10px;padding:10px}
.briefc .bl{font-size:12px;color:var(--mut);font-weight:600}
.briefc .bv{font-size:18px;font-weight:600;margin:2px 0}
.briefc .bs{font-size:11px;color:var(--mut)}
.btot{margin-top:10px;font-size:13px;color:var(--mut)}
.bnote{margin-top:8px;font-size:12px;color:var(--mut)}
.kpis{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-bottom:12px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px}
.kpi .l{color:var(--mut);font-size:12px}
.kpi .v{font-size:22px;font-weight:600;margin-top:3px}
.v.pos{color:var(--green)}.v.neg{color:var(--red)}
.pos{color:var(--green)}.neg{color:var(--red)}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:6px 5px;border-bottom:1px solid var(--line);text-align:right}
th:first-child,td:first-child,th:nth-child(2),td:nth-child(2){text-align:left}
th{color:var(--mut);font-weight:500;font-size:11px}
tr:last-child td{border-bottom:0}
details{margin-top:6px}
summary{color:var(--mut);font-size:13px;cursor:pointer;font-weight:600}
.lkh{display:flex;justify-content:space-between;align-items:baseline;margin:14px 0 2px;font-weight:600;font-size:13px}
.lkh .n{color:var(--mut);font-weight:500;font-size:11px}
.foot{color:var(--mut);font-size:12px;margin-top:18px;text-align:center}
.foot a{color:var(--copper)}
</style></head><body>"""


def _header(sel_name, period_line, venues_html, admin, key):
    links = ['<a class=hlink href="/dashboard">&larr; Dashboard</a>']
    if admin:
        links.append('<a class=hlink href="/users">Users</a>')
    if not key:
        links.append('<a class=hlink href="/logout">Sign out</a>')
    return (f'<header><div class=hrow><div class=brand>{_MARK}<span class=nm>Clearpour</span></div>'
            f'<div class=hright>{"".join(links)}</div></div>'
            f'<div class=sub>{period_line}</div>{venues_html}</header>')


def locked_page():
    return (_HEAD + _header("", "Gaming", "", False, "")
            + '<main><div class=card><b>Access needed.</b>'
              '<p class=sub2 style="margin-top:6px">Sign in to your Clearpour account to view this page.</p>'
              '</div></main></body></html>')


def _trend_svg(days, valkey=None):
    """Simple bar trend, oldest->newest (left->right)."""
    rows = list(reversed(days))  # store returns newest first
    def _v(d):
        if valkey:
            return d.get(valkey) or 0
        return d.get("total_net") or d.get("gross_profit") or 0
    vals = [(d["business_date"], _v(d)) for d in rows]
    if not vals:
        return "<p class=sub2>No history yet.</p>"
    hi = max(abs(v) for _, v in vals) or 1
    W, H, gap = 900, 150, 4
    n = len(vals)
    bw = max(6, (W - (n - 1) * gap) / n)
    mid = H / 2
    bars = []
    for i, (_, v) in enumerate(vals):
        x = i * (bw + gap)
        hgt = (abs(v) / hi) * (H / 2 - 6)
        y = mid - hgt if v >= 0 else mid
        col = "#15803D" if v >= 0 else "#B91C1C"
        bars.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{hgt:.1f}" rx="2" fill="{col}"/>')
    axis = f'<line x1="0" y1="{mid}" x2="{W}" y2="{mid}" stroke="#E5E7EB" stroke-width="1"/>'
    first, last = _date(vals[0][0]), _date(vals[-1][0])
    return (f'<svg viewBox="0 0 {W} {H+22}" width="100%" preserveAspectRatio="none" '
            f'style="max-height:150px">{axis}{"".join(bars)}'
            f'<text x="0" y="{H+16}" font-size="12" fill="#6B7280">{first}</text>'
            f'<text x="{W}" y="{H+16}" font-size="12" fill="#6B7280" text-anchor="end">{last}</text></svg>')


_LINK_CODES = ("DL", "DC", "ML", "PC")
_LINK_NAMES = {"THUNDER EMPIRE": "Thunder Empire", "MIGHTY GENIE": "Mighty Genie",
               "SUPER GRAND": "Super Grand", "FIRE MOUNTAIN": "Fire Mountain",
               "FHASJACKPOTS": "FHASJackpots"}


def _link_of(name):
    up = (name or "").upper().strip()
    toks = up.split()
    if toks:
        if toks[0] in _LINK_CODES:
            return toks[0]
        if toks[-1] in _LINK_CODES:
            return toks[-1]
    for key, disp in _LINK_NAMES.items():
        if up.startswith(key):
            return disp
    return "Other"


def _by_link(machines):
    groups = {}
    for m in machines:
        groups.setdefault(_link_of(m.get("name")), []).append(m)
    out = []
    for lk, ms in groups.items():
        net = round(sum((x.get("net") or 0) for x in ms), 2)
        out.append((lk, sorted(ms, key=lambda x: (x.get("net") or 0), reverse=True), net))
    out.sort(key=lambda g: g[2], reverse=True)
    return out


def _machine_rows(machines):
    out = []
    for m in machines:
        net = m.get("net")
        c = "pos" if (net or 0) >= 0 else "neg"
        out.append(f"<tr><td>{m.get('house_no','')}</td><td>{(m.get('name') or '').title()}</td>"
                   f"<td>{_aud(m.get('money_in'))}</td>"
                   f"<td class='{c}'>{_aud(net, 2)}</td></tr>")
    return "".join(out)


def _day_brief(venue_name, date_iso, gaming, pos_days):
    """Structured Bar / Food / Gaming summary for one trading day. Bar+Food come
    from the matching POS day's stored category split; Gaming from the gaming row."""
    date = _date(date_iso)
    pm = next((d for d in (pos_days or []) if d.get("business_date") == date_iso), None)
    cats = {}
    if pm and pm.get("extra"):
        try:
            ex = pm["extra"]
            ex = json.loads(ex) if isinstance(ex, str) else ex
            for c in (ex.get("categories") or []):
                cats[c.get("name")] = c
        except Exception:
            cats = {}

    def gpsub(c):
        g, ch = c.get("gpPct"), c.get("change")
        s = f'GP {g}%' if g is not None else ''
        if ch is not None:
            s += (' &middot; ' if s else '') + f'{"+" if ch >= 0 else ""}{ch}% vs last wk'
        return s or '&nbsp;'

    def chip(label, val, sub):
        return (f'<div class=briefc><div class=bl>{label}</div>'
                f'<div class=bv>{val}</div><div class=bs>{sub}</div></div>')

    bar, food = cats.get("Beverage"), cats.get("Food")
    chips = []
    if bar:
        chips.append(chip("Bar", _aud(bar.get("sales")), gpsub(bar)))
    if food:
        chips.append(chip("Food", _aud(food.get("sales")), gpsub(food)))
    chips.append(chip("Gaming", _aud(gaming.get("gross_profit")),
                      f'turnover {_aud(gaming.get("turnover"))}'))

    total = ''
    if pm:
        total = (f'<div class=btot>Total POS sales {_aud(pm.get("sales_inc"))} '
                 f'&middot; {pm.get("transactions") or "-"} txns'
                 + (f' &middot; GP {pm.get("gp_pct")}%' if pm.get("gp_pct") is not None else '')
                 + '</div>')
    note = ''
    if not bar and not food:
        note = ('<div class=bnote>Bar/Food split isn\'t recorded for this day yet - it '
                'starts saving from the next daily push.</div>' if pm
                else '<div class=bnote>No POS data recorded for this day.</div>')
    return ('<div class=card><div class=h2>Day brief</div>'
            f'<div class=sub2>{date} &middot; {venue_name}</div>'
            '<div class=briefgrid>' + ''.join(chips) + '</div>' + total + note + '</div>')


def render(canon_venues, selected, pos_latest, pos_days, gaming_latest, gaming_days, machines, key="", admin=False):
    sel_name = next((v["name"] for v in canon_venues if v["canonical"] == selected), selected or "Venue")

    venues_html = ""
    if len(canon_venues) > 1:
        chips = []
        for v in canon_venues:
            on = "on" if v["canonical"] == selected else ""
            qs = f'?venue={v["canonical"]}' + (f'&key={key}' if key else "")
            chips.append(f'<a class="{on}" href="{qs}">{v["name"]}</a>')
        venues_html = '<div class=filters>' + "".join(chips) + '</div>'

    latest, days = gaming_latest, gaming_days
    if not latest:
        period_line = f'<b>{sel_name}</b> &middot; Gaming'
        return (_HEAD + _header(sel_name, period_line, venues_html, admin, key)
                + '<main><div class=card>No gaming data yet for this venue. '
                  'It appears after the first daily Utopia report is received.</div>'
                  '</main></body></html>')

    period_line = f'<b>{sel_name}</b> &middot; Gaming &middot; Trading day {_date(latest["business_date"])}'
    h = [_HEAD, _header(sel_name, period_line, venues_html, admin, key), '<main>']

    # trading-day picker: jump to any day already in the database
    cur = latest["business_date"]
    if len(days) > 1:
        opts = "".join(
            f'<option value="{d["business_date"]}"'
            + (' selected' if d["business_date"] == cur else '') + '>'
            + _date(d["business_date"]) + '</option>'
            for d in days)
        h.append('<div class="card daypick"><label for=gdate>Trading day</label>'
                 f'<select id=gdate onchange="location.href=\'/gaming?venue={selected}&date=\'+this.value">'
                 f'{opts}</select></div>')

    # Day brief: Bar + Food (from the matching POS day) + Gaming, for this date
    h.append(_day_brief(sel_name, cur, latest, pos_days))

    gp = latest.get("gross_profit")
    gcls = "pos" if (gp or 0) >= 0 else "neg"
    nloss = latest.get("negative_count")
    def kpi(lab, val, cls=""):
        return f'<div class="kpi"><div class=l>{lab}</div><div class="v {cls}">{val}</div></div>'
    h.append('<div class=kpis>')
    h.append(kpi("Net gaming profit", _aud(gp), gcls))
    h.append(kpi("Turnover", _aud(latest.get("turnover"))))
    h.append(kpi("Hold %", f'{latest.get("hold_pct")}%' if latest.get("hold_pct") is not None else "-"))
    h.append(kpi("Banking figure", _aud(latest.get("banking_figure"), 2)))
    h.append(kpi("Machines", f'{latest.get("machine_count","-")}'))
    h.append(kpi("Machines at a loss", f'{nloss if nloss is not None else "-"}', "neg" if (nloss or 0) else ""))
    h.append('</div>')

    hdr = '<tr><th>House</th><th>Machine</th><th>Money in</th><th>Net</th></tr>'
    h.append('<div class=card><div class=h2>Net profit trend</div>'
             '<div class=sub2>Last 30 days</div>' + _trend_svg(days) + '</div>')

    top = machines[:5]
    bottom = list(reversed(machines[-5:])) if len(machines) > 5 else []
    h.append('<div class=card><div class=h2>Top performers</div><table>'
             + hdr + _machine_rows(top) + '</table></div>')
    if bottom:
        h.append('<div class=card><div class=h2>Underperformers</div><table>'
                 + hdr + _machine_rows(bottom) + '</table></div>')

    h.append(f'<div class=card><details><summary>Machines by link ({len(machines)})</summary>')
    for lk, ms, net in _by_link(machines):
        c = "pos" if net >= 0 else "neg"
        h.append(f'<div class=lkh><span>{lk} <span class=n>&middot; {len(ms)}</span></span>'
                 f'<span class="{c}">{_aud(net, 2)}</span></div>')
        h.append('<table>' + hdr + _machine_rows(ms) + '</table>')
    h.append('</details></div>')

    h.append('<p class=foot>Gaming data from Utopia Global Eye daily reports, '
             'reconciled to the venue Management Summary.</p>')
    h.append('</main></body></html>')
    return "".join(h)
