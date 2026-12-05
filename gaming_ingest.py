"""
Shared gaming ingest helpers: normalise parsed report data into the store,
whichever source it came from.

  * JSON route  (/api/gaming/ingest)      - feeder already parsed to camelCase dicts
  * PDF  route  (/api/gaming/ingest-pdf)  - raw PDFs parsed here with gaming_utopia

Both land in the same gaming_day / gaming_machine tables via store.py.
"""
import os
import re
import tempfile
from datetime import datetime

import store


def business_date(s):
    """'04/12/2026 06:00:01 AM' or '04/12/2026 - 06:00:01 AM' -> '2026-12-04'."""
    if not s:
        return None
    m = re.search(r'(\d{2})/(\d{2})/(\d{4})', s)
    if not m:
        return None
    d, mo, y = m.groups()
    try:
        return datetime(int(y), int(mo), int(d)).strftime('%Y-%m-%d')
    except ValueError:
        return None


def day_row(summary, machine_count, total_net, negative_count, venue_name, account):
    """Build the gaming_day column dict from a summary dict (camelCase keys)."""
    return {
        "venue_name": venue_name,
        "account": account or None,
        "turnover": summary.get("turnover"), "total_wins": summary.get("totalWins"),
        "gross_profit": summary.get("grossProfit"), "net_profit": summary.get("netProfit"),
        "hold_pct": summary.get("holdPct"), "clearance": summary.get("clearance"),
        "payouts": summary.get("payouts"), "banking_figure": summary.get("bankingFigure"),
        "net_banked": summary.get("netBanked"), "cash_in": summary.get("cashIn"),
        "ticket_in": summary.get("ticketIn"), "ticket_out": summary.get("ticketOut"),
        "machine_count": machine_count, "total_net": total_net,
        "negative_count": negative_count,
    }


def store_day(db, venue_name, bdate, summary, machines, machine_count,
              total_net, negative_count, account=None):
    venue = store.slugify(venue_name)
    row = day_row(summary, machine_count, total_net, negative_count, venue_name, account)
    store.gaming_upsert_day(db, venue, bdate, row)
    store.gaming_replace_machines(db, venue, bdate, machines)
    gross = summary.get("grossProfit")
    reconciles = (gross is not None and total_net is not None
                  and abs(total_net - gross) <= 0.05)
    return {"venue": venue, "businessDate": bdate, "machineCount": machine_count,
            "totalNet": total_net, "reconciles": reconciles}


def ingest_pdfs(db, summary_bytes, clearance_bytes, account=None, venue_hint=None):
    """Parse the two report PDFs (bytes) with the pdfplumber parser and store."""
    import gaming_utopia as g
    tmp = tempfile.mkdtemp(prefix="cpgame_")
    sp = os.path.join(tmp, "summary.pdf")
    cp = os.path.join(tmp, "clearance.pdf")
    with open(sp, "wb") as f:
        f.write(summary_bytes)
    with open(cp, "wb") as f:
        f.write(clearance_bytes)
    summ = g.parse_management_summary(sp)
    clr = g.parse_clearance(cp)
    venue_name = (venue_hint or summ.get("venue") or "").strip()
    bdate = business_date(summ.get("start"))
    if not venue_name or not bdate:
        raise ValueError(f"could not resolve venue/date (venue={venue_name!r}, date={bdate!r})")
    return store_day(db, venue_name, bdate, summ, clr["machines"],
                     clr["machineCount"], clr["totalNet"], clr["negativeCount"], account)


# attachment filename -> which report
def classify(filename):
    n = (filename or "").lower()
    if "managesumm" in n or "summ" in n:
        return "summary"
    if "clrnce" in n or "clearance" in n or "meter" in n:
        return "clearance"
    return None
