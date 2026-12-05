"""
Parser for Utopia Gaming Systems PDF reports.

Two report types arrive by email each morning:
  * Management Summary  - venue-level gaming totals for the day
  * Daily Meter Clearance (Clearances ranked by House No) - per-machine net

Turns each into structured data Clearpour can store and display. Text-based
PDFs (not scans), so pdfplumber text extraction is reliable.
"""
import re
import sys
import json

import pdfplumber

MONEY = r'-?\$?[\d,]+\.\d{2}'


def _f(s):
    return float(s.replace('$', '').replace(',', '')) if s else None


def _nums(s):
    return [_f(x) for x in re.findall(MONEY, s)]


def _text(path):
    with pdfplumber.open(path) as pdf:
        return "\n".join((p.extract_text() or "") for p in pdf.pages)


# ---------------------------------------------------------------------------
def parse_management_summary(path):
    t = _text(path)
    out = {"report": "management_summary"}

    m = re.search(r'^(.*?)\n\s*Management Summary', t, re.S)
    out["venue"] = (m.group(1).strip().splitlines()[-1].strip() if m else None)

    dates = re.findall(r'(\d{2}/\d{2}/\d{4})\s*-\s*([\d:]+\s*[AP]M)', t)
    if len(dates) >= 2:
        out["start"] = f"{dates[0][0]} {dates[0][1]}"
        out["end"] = f"{dates[1][0]} {dates[1][1]}"

    def anchor(label):
        m = re.search(re.escape(label) + r'[^\$\n]*?(' + MONEY + r')', t)
        return _f(m.group(1)) if m else None

    out["turnover"] = anchor("Turnover")
    out["totalWins"] = anchor("Total Wins")
    out["cashbox"] = anchor("Cashbox")
    out["cancelCredit"] = anchor("Cancel Credit")
    out["grossProfit"] = anchor("Gross Profit")
    out["netProfit"] = anchor("Net Profit")          # theoretical (turnover - wins - jackpot)
    # the final "Net Profit $x" line is the actual banked net
    allnet = re.findall(r'Net Profit[^\n]*?(' + MONEY + r')', t)
    out["netBanked"] = _f(allnet[-1]) if allnet else None
    out["clearance"] = anchor("Clearance")
    out["payouts"] = anchor("Payouts")
    out["bankingFigure"] = anchor("Banking Figure")
    out["cashIn"] = anchor("Cash In")
    out["ticketIn"] = anchor("Ticket In")
    out["ticketOut"] = anchor("Ticket Out")
    out["unclaimedTickets"] = anchor("Unclaimed Tickets")

    hold = re.search(r'\(([\d.]+)% of Turnover\)', t)
    out["holdPct"] = float(hold.group(1)) if hold else (
        round(100 * out["grossProfit"] / out["turnover"], 1)
        if out.get("grossProfit") and out.get("turnover") else None)
    # derive turnover if the block didn't match but we have gross + hold
    if out.get("turnover") is None and out.get("grossProfit") and out.get("holdPct"):
        out["turnover"] = round(out["grossProfit"] / (out["holdPct"] / 100), 2)
    return out


_DENOM = re.compile(r'^\d+c$', re.I)
_MONEYTOK = re.compile(r'^-?[\d,]+\.\d{2}$')


def _merge_splits(machines):
    """Collapse multiple clearance lines for the same physical machine (same
    serial, e.g. house 7 and 7.2) into one, summing the money. Keeps a true
    count of physical machines while preserving the net total."""
    by = {}
    order = []
    add = ("net", "linkJackpot", "gross", "cashbox", "moneyIn", "moneyOut")
    for m in machines:
        s = m["serial"]
        if s not in by:
            by[s] = dict(m); by[s]["splitLines"] = 1; order.append(s)
        else:
            r = by[s]
            for k in add:
                if k in m:
                    r[k] = round(r.get(k, 0) + m[k], 2)
            r["splitLines"] += 1
            # prefer the whole-number house no as the machine's label
            if "." in r["houseNo"] and "." not in m["houseNo"]:
                r["houseNo"] = m["houseNo"]
    return [by[s] for s in order]


def _clean_name(blob_tokens):
    """Return (name, denom). The denom ('1c') is sometimes a clean token and
    sometimes glued into a long name by the PDF layout; handle both."""
    denom = None
    kept = []
    for tk in blob_tokens:
        if _DENOM.match(tk):
            denom = tk
        else:
            kept.append(tk)
    name = " ".join(kept)
    if denom is None and name:
        # denom glued into a word, e.g. "Diamo1ncds" -> "Diamonds" + "1c".
        # remove the first digit, then the first 'c' after it.
        m = re.search(r'\d', name)
        if m:
            i = m.start(); d = name[i]
            s = name[:i] + name[i + 1:]
            j = s.lower().find('c', i)
            if j != -1:
                s = s[:j] + s[j + 1:]
            name, denom = s.strip(), d + "c"
    # machine names carry no digits; strip any residual glued-number artifacts
    name = re.sub(r'\s+', ' ', re.sub(r'[\d.]+', '', name)).strip()
    return name, (denom or "")


def parse_clearance(path):
    """Parse the per-machine clearance using word coordinates (robust to the
    denom column overlapping long machine names in flat text extraction)."""
    out = {"report": "clearance", "machines": []}
    with pdfplumber.open(path) as pdf:
        page = pdf.pages[0]
        words = page.extract_words(use_text_flow=False, keep_blank_chars=False)
        full = page.extract_text() or ""

    m = re.search(r'ranked by House No\s*\n(.*?)\n', full)
    out["venue"] = m.group(1).strip() if m else None

    # group words into rows by vertical position
    rows = {}
    for w in words:
        rows.setdefault(round(w["top"] / 3.0), []).append(w)

    for key in sorted(rows):
        toks = [w["text"] for w in sorted(rows[key], key=lambda w: w["x0"])]
        if len(toks) < 5 or not re.match(r'^\d+(?:\.\d+)?$', toks[0]):
            continue
        if not re.match(r'^[A-Z0-9]{5,}$', toks[1]):          # serial
            continue
        # numbers start at the first clean money token after the serial
        ns = next((i for i, tk in enumerate(toks[2:], 2) if _MONEYTOK.match(tk)), None)
        if ns is None:
            continue
        nums = [_f(tk) for tk in toks[ns:] if _MONEYTOK.match(tk)]
        if len(nums) < 3:
            continue
        name, denom = _clean_name(toks[2:ns])
        rec = {"houseNo": toks[0], "serial": toks[1], "name": name, "denom": denom,
               "net": nums[-1], "linkJackpot": nums[-2], "gross": nums[-3]}
        if len(nums) >= 14:            # only trust per-column money on full rows
            rec["cashbox"] = nums[0]
            rec["moneyIn"] = nums[2]
            rec["moneyOut"] = nums[7]
        out["machines"].append(rec)

    out["rowCount"] = len(out["machines"])
    out["machines"] = _merge_splits(out["machines"])
    ms = out["machines"]
    out["machineCount"] = len(ms)
    out["totalNet"] = round(sum(m["net"] for m in ms), 2)
    out["negativeCount"] = sum(1 for m in ms if m["net"] < 0)
    out["top"] = sorted(ms, key=lambda m: m["net"], reverse=True)[:5]
    out["bottom"] = sorted(ms, key=lambda m: m["net"])[:5]
    return out


if __name__ == "__main__":
    result = {}
    for p in sys.argv[1:]:
        low = p.lower()
        if "clr" in low or "clear" in low or "mtr" in low:
            result["clearance"] = parse_clearance(p)
        else:
            result["summary"] = parse_management_summary(p)
    print(json.dumps(result, indent=2))
