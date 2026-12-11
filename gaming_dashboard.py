"""
Server-rendered gaming dashboard for the Clearpour cloud app. Pure string HTML
(no client framework); data is embedded by the /dashboard route so the page
needs no client-side token. Brand: Fraunces display + Inter body, copper/teal.
"""


def _aud(v, nd=0):
    if v is None:
        return "-"
    try:
        v = float(v)
    except (TypeError, ValueError):
        return "-"
    s = f"${abs(v):,.{nd}f}"
    return f"-{s}" if v < 0 else s


_HEAD = """<!doctype html><html lang=en><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<link rel="icon" href="/favicon.svg"><title>Clearpour - Gaming</title>
<link rel=preconnect href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,500;9..144,600&family=Inter:wght@400;500;600&display=swap" rel=stylesheet>
<style>
:root{--ink:#1c1a17;--muted:#6b6459;--line:#e7e1d6;--bg:#faf7f2;--card:#fff;
--copper:#b5631f;--copper-d:#8f4d17;--teal:#15706b;--pos:#15706b;--neg:#b23b2e;--chip:#f1ebe0}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 Inter,system-ui,sans-serif}
.wrap{max-width:960px;margin:0 auto;padding:22px 18px 60px}
h1,h2{font-family:Fraunces,Georgia,serif;font-weight:600;letter-spacing:-.01em;margin:0}
h1{font-size:26px}
.sub{color:var(--muted);margin:2px 0 18px;font-size:14px}
.row{display:flex;flex-wrap:wrap;gap:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px 18px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px;margin:0 0 18px}
.kpi .lab{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
.kpi .val{font-family:Fraunces,serif;font-size:24px;font-weight:600;margin-top:4px}
.kpi .val.pos{color:var(--pos)} .kpi .val.neg{color:var(--neg)}
.sec{margin-top:26px}
.sec h2{font-size:18px;margin-bottom:10px}
table{width:100%;border-collapse:collapse;font-size:14px}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line)}
th{font-size:11px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);font-weight:600}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
.pos{color:var(--pos)} .neg{color:var(--neg)}
.pill{display:inline-block;background:var(--chip);border-radius:999px;padding:3px 10px;font-size:12px;color:var(--copper-d);font-weight:600}
.bar{height:22px;border-radius:5px}
.muted{color:var(--muted)}
.venues{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:16px}
.venues a{text-decoration:none;color:var(--copper-d);background:var(--chip);border-radius:999px;padding:5px 12px;font-size:13px;font-weight:600}
.venues a.on{background:var(--copper);color:#fff}
.brand{display:flex;align-items:center;gap:10px;margin-bottom:4px}
.dot{width:12px;height:12px;border-radius:50%;background:linear-gradient(var(--copper),var(--teal))}
.foot{margin-top:34px;color:var(--muted);font-size:12px}
details.grp{border:1px solid var(--line);border-radius:14px;background:var(--card);margin-top:16px;overflow:hidden}
details.grp>summary{list-style:none;cursor:pointer;padding:15px 16px;font-family:Fraunces,Georgia,serif;
font-weight:600;font-size:19px;display:flex;align-items:center;justify-content:space-between;gap:10px}
details.grp>summary::-webkit-details-marker{display:none}
details.grp>summary::after{content:"\\203A";font-size:22px;color:var(--muted);transition:transform .15s ease;transform:rotate(90deg)}
details.grp[open]>summary::after{transform:rotate(-90deg)}
details.grp>summary .when{font-family:Inter,sans-serif;font-weight:500;font-size:12px;color:var(--muted)}
.grp .body{padding:2px 16px 16px}
.grp .body .sec{margin-top:16px}
.grp .body .kpis{margin:0}
details.sub{border:1px solid var(--line);border-radius:12px;margin-top:14px;overflow:hidden}
details.sub>summary{list-style:none;cursor:pointer;padding:12px 14px;font-weight:600;font-size:14px;
display:flex;align-items:center;justify-content:space-between}
details.sub>summary::-webkit-details-marker{display:none}
details.sub>summary::after{content:"\\203A";font-size:18px;color:var(--muted);transition:transform .15s ease;transform:rotate(90deg)}
details.sub[open]>summary::after{transform:rotate(-90deg)}
.sub .body{padding:0 14px 12px}
.lkh{display:flex;justify-content:space-between;align-items:baseline;margin:16px 0 2px;font-weight:600;font-size:14px}
.lkh:first-child{margin-top:4px}
.lkh .n{color:var(--muted);font-weight:500;font-size:12px}
</style></head><body><div class=wrap>"""


def locked_page():
    return _HEAD + """<div class=brand><svg viewBox="0 0 24 24" style="width:15px;height:15px;flex:none;vertical-align:middle" aria-hidden="true"><defs><linearGradient id="cpg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#b5631f"/><stop offset="1" stop-color="#15706b"/></linearGradient></defs><path d="M6 4H18L16.4 20.2A1.6 1.6 0 0 1 14.8 21.6H9.2A1.6 1.6 0 0 1 7.6 20.2Z" fill="url(#cpg)"/><path d="M6.3 8H17.7" stroke="#fff" stroke-opacity=".55" stroke-width="1.4"/><path d="M8.2 6L7.7 19" stroke="#fff" stroke-opacity=".3" stroke-width="1" stroke-linecap="round"/></svg><h1>Clearpour</h1></div>
<p class=sub>Gaming dashboard</p>
<div class=card><b>Access needed.</b><p class=muted>Sign in to your Clearpour account,
or open this page with your operator key.</p></div></div></body></html>"""


def _trend_svg(days, valkey=None):
    """Simple bar trend, oldest->newest (left->right)."""
    rows = list(reversed(days))  # store returns newest first
    def _v(d):
        if valkey:
            return d.get(valkey) or 0
        return d.get("total_net") or d.get("gross_profit") or 0
    vals = [(d["business_date"], _v(d)) for d in rows]
    if not vals:
        return "<p class=muted>No history yet.</p>"
    hi = max(abs(v) for _, v in vals) or 1
    W, H, gap = 900, 150, 4
    n = len(vals)
    bw = max(6, (W - (n - 1) * gap) / n)
    mid = H / 2
    bars = []
    for i, (_, v) in enumerate(vals):
        x = i * (bw + gap)
        h = (abs(v) / hi) * (H / 2 - 6)
        y = mid - h if v >= 0 else mid
        col = "#15706b" if v >= 0 else "#b23b2e"
        bars.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{h:.1f}" rx="2" fill="{col}"/>')
    axis = f'<line x1="0" y1="{mid}" x2="{W}" y2="{mid}" stroke="#d8d0c4" stroke-width="1"/>'
    first, last = vals[0][0], vals[-1][0]
    return (f'<svg viewBox="0 0 {W} {H+22}" width="100%" preserveAspectRatio="none" '
            f'style="max-height:170px">{axis}{"".join(bars)}'
            f'<text x="0" y="{H+16}" font-size="12" fill="#6b6459">{first}</text>'
            f'<text x="{W}" y="{H+16}" font-size="12" fill="#6b6459" text-anchor="end">{last}</text></svg>')


_LINK_CODES = ("DL", "DC", "ML", "PC")
_LINK_NAMES = {"THUNDER EMPIRE": "Thunder Empire", "MIGHTY GENIE": "Mighty Genie",
               "SUPER GRAND": "Super Grand", "FIRE MOUNTAIN": "Fire Mountain",
               "FHASJACKPOTS": "FHASJackpots"}


def _link_of(name):
    """The jackpot link a machine belongs to, from its name (DL/DC/ML/PC tag, or
    a known link prefix)."""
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
    """[(link, [machines sorted by net], net_subtotal)] sorted by subtotal desc."""
    groups = {}
    for m in machines:
        groups.setdefault(_link_of(m.get("name")), []).append(m)
    out = []
    for lk, ms in groups.items():
        net = round(sum((x.get("net") or 0) for x in ms), 2)
        out.append((lk, sorted(ms, key=lambda x: (x.get("net") or 0), reverse=True), net))
    out.sort(key=lambda g: g[2], reverse=True)
    return out


def _machine_rows(machines, cls=""):
    out = []
    for m in machines:
        net = m.get("net")
        c = "pos" if (net or 0) >= 0 else "neg"
        out.append(f"<tr><td>{m.get('house_no','')}</td><td>{(m.get('name') or '').title()}</td>"
                   f"<td class=num>{_aud(m.get('money_in'))}</td>"
                   f"<td class='num {c}'>{_aud(net, 2)}</td></tr>")
    return "".join(out)


def _pct(v, nd=1):
    if v is None:
        return "-"
    try:
        return f"{float(v):.{nd}f}%"
    except (TypeError, ValueError):
        return "-"


def _chg(v):
    """Small coloured change indicator, e.g. '▲ 6.2%'."""
    if v is None:
        return ""
    try:
        v = float(v)
    except (TypeError, ValueError):
        return ""
    arrow = "▲" if v >= 0 else "▼"
    cls = "pos" if v >= 0 else "neg"
    return f' <span class="{cls}" style="font-size:12px">{arrow} {abs(v):.1f}%</span>'


def _pos_section(h, pos_latest, pos_days):
    p = pos_latest
    h.append('<details class=grp open><summary>Point of sale'
             f'<span class=when>Trading day {p["business_date"]}</span></summary><div class=body>')
    h.append('<div class=kpis>')
    def kpi(lab, val, extra=""):
        return (f'<div class="card kpi"><div class=lab>{lab}</div>'
                f'<div class="val">{val}{extra}</div></div>')
    h.append(kpi("Sales (inc GST)", _aud(p.get("sales_inc")), _chg(p.get("sales_change"))))
    h.append(kpi("Transactions", f'{(p.get("transactions") or 0):,}', _chg(p.get("txn_change"))))
    h.append(kpi("Average sale", _aud(p.get("avg_sale"), 2)))
    h.append(kpi("Gross profit", _pct(p.get("gp_pct"))))
    fl = p.get("flagged") or 0
    h.append(kpi("Staff flags to review", str(fl)))
    h.append('</div>')
    if len([d for d in pos_days if (d.get("sales_inc") or 0)]) > 1:
        h.append('<details class=sub open><summary>Sales - last 30 days</summary>'
                 '<div class=body>' + _trend_svg(pos_days, "sales_inc") + '</div></details>')
    h.append('</div></details>')


def render(canon_venues, selected, pos_latest, pos_days, gaming_latest, gaming_days, machines, key="", admin=False):
    h = [_HEAD]
    h.append('<div class=brand><svg viewBox="0 0 24 24" style="width:15px;height:15px;flex:none;vertical-align:middle" aria-hidden="true"><defs><linearGradient id="cpg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#b5631f"/><stop offset="1" stop-color="#15706b"/></linearGradient></defs><path d="M6 4H18L16.4 20.2A1.6 1.6 0 0 1 14.8 21.6H9.2A1.6 1.6 0 0 1 7.6 20.2Z" fill="url(#cpg)"/><path d="M6.3 8H17.7" stroke="#fff" stroke-opacity=".55" stroke-width="1.4"/><path d="M8.2 6L7.7 19" stroke="#fff" stroke-opacity=".3" stroke-width="1" stroke-linecap="round"/></svg><h1>Clearpour</h1></div>')
    sel_name = next((v["name"] for v in canon_venues if v["canonical"] == selected), selected or "Venue")
    h.append(f'<p class=sub>{sel_name}</p>')
    links = ['<a href="/dashboard" style="color:#8f4d17;font-weight:600">&larr; Dashboard</a>']
    if admin:
        links.append('<a href="/users" style="color:#8f4d17;font-weight:600">Manage users</a>')
    h.append('<p class=sub style="margin-top:-6px">' + ' &middot; '.join(links) + '</p>')

    if len(canon_venues) > 1:
        chips = []
        for v in canon_venues:
            on = "on" if v["canonical"] == selected else ""
            qs = f'?venue={v["canonical"]}' + (f'&key={key}' if key else "")
            chips.append(f'<a class="{on}" href="{qs}">{v["name"]}</a>')
        h.append('<div class=venues>' + "".join(chips) + '</div>')

    if not pos_latest and not gaming_latest:
        h.append('<div class=card>No data yet for this venue. POS data appears once the '
                 'on-site connector runs; gaming appears after the first daily report.</div>'
                 '</div></body></html>')
        return "".join(h)

    if pos_latest:
        _pos_section(h, pos_latest, pos_days)

    if not gaming_latest:
        h.append('<p class=foot>Clearpour'
                 + ('' if key else ' &middot; <a href="/logout" style="color:#8f4d17">Sign out</a>')
                 + '</p></div></body></html>')
        return "".join(h)

    # ---- gaming section ----
    latest, days = gaming_latest, gaming_days
    ld = latest
    gp = ld.get("gross_profit")
    h.append('<details class=grp open><summary>Gaming'
             f'<span class=when>Trading day {ld["business_date"]}</span></summary><div class=body>')
    h.append('<div class=kpis>')
    def kpi(lab, val, cls=""):
        return f'<div class="card kpi"><div class=lab>{lab}</div><div class="val {cls}">{val}</div></div>'
    gcls = "pos" if (gp or 0) >= 0 else "neg"
    h.append(kpi("Net gaming profit", _aud(gp), gcls))
    h.append(kpi("Turnover", _aud(ld.get("turnover"))))
    h.append(kpi("Hold %", f'{ld.get("hold_pct","-")}%' if ld.get("hold_pct") is not None else "-"))
    h.append(kpi("Banking figure", _aud(ld.get("banking_figure"), 2)))
    h.append(kpi("Machines", f'{ld.get("machine_count","-")}'))
    h.append(kpi("Machines at a loss", f'{ld.get("negative_count","-")}',
                 "neg" if (ld.get("negative_count") or 0) else ""))
    h.append('</div>')

    _hdr = '<tr><th>House</th><th>Machine</th><th class=num>Money in</th><th class=num>Net</th></tr>'
    h.append('<details class=sub open><summary>Net profit - last 30 days</summary>'
             '<div class=body>' + _trend_svg(days) + '</div></details>')

    top = machines[:5]
    bottom = list(reversed(machines[-5:])) if len(machines) > 5 else []
    h.append('<details class=sub open><summary>Top performers</summary><div class=body><table>'
             + _hdr + _machine_rows(top) + '</table></div></details>')
    if bottom:
        h.append('<details class=sub open><summary>Underperformers</summary><div class=body><table>'
                 + _hdr + _machine_rows(bottom) + '</table></div></details>')

    h.append(f'<details class=sub><summary>Machines by link ({len(machines)})</summary><div class=body>')
    for lk, ms, net in _by_link(machines):
        c = "pos" if net >= 0 else "neg"
        h.append(f'<div class=lkh><span>{lk} <span class=n>&middot; {len(ms)}</span></span>'
                 f'<span class="{c}">{_aud(net, 2)}</span></div>')
        h.append('<table>' + _hdr + _machine_rows(ms) + '</table>')
    h.append('</div></details>')

    h.append('</div></details>')  # close gaming group

    h.append('<p class=foot>Clearpour - gaming data from Utopia Global Eye daily reports. '
             'Figures reconcile to the venue Management Summary.'
             + ('' if key else ' &middot; <a href="/logout" style="color:#8f4d17">Sign out</a>')
             + '</p>')
    h.append('</div></body></html>')
    return "".join(h)
