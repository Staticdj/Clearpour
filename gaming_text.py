"""
Text parser for Utopia Gaming "Global Eye" daily reports as delivered by the
Microsoft 365 connector (read_resource returns already-extracted PDF text).

Two reports per email:
  * Management Summary  -> venue-level totals
  * Daily Meter Clearance (ranked by House No) -> per-machine lines

Design goal: be robust to column-order quirks in the flattened text. Rather
than trusting header positions, the clearance parser AUTO-DETECTS which numeric
column is which by matching each column's sum across all machine rows to the
known venue totals from the summary (Money In, Money Out, Clearance, Net). If a
column's sum reconciles to a known total, that's the column - no guessing.

Pure stdlib. Returns the same dict shape the pdfplumber parser (gaming_utopia)
produces, so downstream code is identical for either source.
"""
import re
from datetime import datetime

MONEY = re.compile(r'-?\$?[\d,]+\.\d{2}')
MONEYTOK = re.compile(r'^-?[\d,]+\.\d{2}$')      # bare money token (no $)
SERIAL = re.compile(r'^X[A-Z]{1,3}\d{3,}$')      # XAWA26745, XAW943309, XKA053111
DENOM = re.compile(r'^\d+c$', re.I)              # 1c, 2c
HOUSE = re.compile(r'^\d+(?:\.\d+)?$')           # 1, 7, 7.2
DATE = re.compile(r'(\d{2}/\d{2}/\d{4})')


def _money(tok):
    return float(tok.replace('$', '').replace(',', ''))


def _venue(text):
    # venue name is the leading text before "Management Summary" / "Clearances Report"
    m = re.search(r'^(.*?)\s+(?:Management Summary|Clearances Report)', text)
    return m.group(1).strip() if m else None


def _business_date(text):
    # first dd/mm/yyyy is the Start Date -> the trading day
    m = DATE.search(text)
    if not m:
        return None
    return datetime.strptime(m.group(1), '%d/%m/%Y').strftime('%Y-%m-%d')


# ---------------------------------------------------------------- summary ----
def parse_summary_text(text):
    """Venue-level totals from the Management Summary report text."""
    out = {'venue': _venue(text), 'businessDate': _business_date(text)}

    # top block is a multi-column layout, so only the first two values line up
    # reliably with their labels (Turnover, Total Wins); the rest we take from
    # the unambiguous labelled pairs below.
    m = re.search(r'Money Out\b(.*)', text)
    top = MONEY.findall(m.group(1)) if m else []
    out['turnover'] = _money(top[0]) if len(top) > 0 else None
    out['totalWins'] = _money(top[1]) if len(top) > 1 else None

    # gross / net headline: "...Net Profit  0  $0.00  $25,182.23  $25,182.23"
    m = re.search(r'Net Profit\s+(\d+)\s+(' + MONEY.pattern + r')\s+(' + MONEY.pattern +
                  r')\s+(' + MONEY.pattern + r')', text)
    if m:
        out['hits'] = int(m.group(1))
        out['linkJackpotActual'] = _money(m.group(2))
        out['grossProfit'] = _money(m.group(3))
        out['netProfit'] = _money(m.group(4))

    hm = re.search(r'\(([\d.]+)%\s*of\s*Turnover\)', text)
    out['holdPct'] = float(hm.group(1)) if hm else None

    # labelled single values
    def pair(label):
        mm = re.search(re.escape(label) + r'\s+(' + MONEY.pattern + r')', text)
        return _money(mm.group(1)) if mm else None

    out['cashIn'] = pair('Cash In')
    out['ticketIn'] = pair('Ticket In')
    out['ticketOut'] = pair('Ticket Out')
    out['clearance'] = pair('Clearance')
    out['payouts'] = pair('Payouts')
    out['bankingFigure'] = pair('Banking Figure')
    out['unclaimedTickets'] = pair('Unclaimed Tickets')
    # machine-column detection targets: Money In (B) == Cash In total,
    # Money Out (D) == Ticket Out total. Keep cashbox as the cash throughput.
    out['moneyIn'] = out['cashIn']
    out['moneyOut'] = out['ticketOut']
    out['cashbox'] = out['cashIn']
    # "Net Profit   $25,181.30" (Notes + Coins) - the LAST Net Profit money pair
    nb = re.findall(r'Net Profit\s+(' + MONEY.pattern + r')', text)
    out['netBanked'] = _money(nb[-1]) if nb else None
    return out


# -------------------------------------------------------------- clearance ----
def _rows(text):
    """Yield (serial, denom, name, houseNo, [numbers]) per machine line."""
    toks = text.split()
    # restrict to the machine region: from first serial to 'Unclaimed'/'Total'
    starts = [i for i, t in enumerate(toks) if SERIAL.match(t)]
    if not starts:
        return []
    end = len(toks)
    for i in range(starts[0], len(toks)):
        if toks[i] in ('Unclaimed', 'Total', 'Average', 'Total:'):
            end = i
            break
    starts = [i for i in starts if i < end]
    rows = []
    for k, s in enumerate(starts):
        e = starts[k + 1] if k + 1 < len(starts) else end
        seg = toks[s:e]
        serial = seg[0]
        rest = seg[1:]
        denom = rest[0] if rest and DENOM.match(rest[0]) else None
        rest = rest[1:] if denom else rest
        # name tokens run until the first money token; house no is the last
        # non-money token immediately before the numbers.
        ni = next((j for j, t in enumerate(rest) if MONEYTOK.match(t)), len(rest))
        head = rest[:ni]
        nums = [ _money(t) for t in rest[ni:] if MONEYTOK.match(t) ]
        house = head[-1] if head and HOUSE.match(head[-1]) else None
        name = ' '.join(head[:-1]) if house else ' '.join(head)
        rows.append({'serial': serial, 'denom': denom, 'name': name.strip(),
                     'houseNo': house, 'nums': nums})
    return rows


def _detect_col(rows, target, tol=0.05):
    """Index of the number column whose sum across rows == target."""
    if target is None:
        return None
    width = min(len(r['nums']) for r in rows) if rows else 0
    for j in range(width):
        if abs(sum(r['nums'][j] for r in rows) - target) <= tol:
            return j
    return None


def _merge_splits(machines):
    """Collapse multiple clearance lines with the same serial (e.g. house 7 and
    7.2) into one physical machine, summing money fields."""
    by_serial = {}
    order = []
    for m in machines:
        key = m['serial']
        if key not in by_serial:
            by_serial[key] = dict(m)
            by_serial[key]['splitLines'] = 1
            order.append(key)
        else:
            tgt = by_serial[key]
            for f in ('net', 'moneyIn', 'moneyOut', 'clearance', 'gross'):
                if tgt.get(f) is not None and m.get(f) is not None:
                    tgt[f] += m[f]
            tgt['splitLines'] += 1
            # prefer the whole-number house no as the machine's label
            if m['houseNo'] and '.' not in str(m['houseNo']):
                tgt['houseNo'] = m['houseNo']
    return [by_serial[k] for k in order]


def parse_clearance_text(text, summary):
    """Per-machine lines. `summary` (from parse_summary_text) supplies the known
    totals used to auto-identify the money columns."""
    rows = _rows(text)
    if not rows:
        return {'machines': [], 'machineCount': 0, 'rowCount': 0, 'totalNet': 0.0}

    col_net = _detect_col(rows, summary.get('grossProfit'))      # venue gross == machine net sum
    col_in = _detect_col(rows, summary.get('moneyIn'))
    col_out = _detect_col(rows, summary.get('moneyOut'))
    col_clr = _detect_col(rows, summary.get('clearance'))

    machines = []
    for r in rows:
        nums = r['nums']
        def val(j):
            return nums[j] if (j is not None and j < len(nums)) else None
        machines.append({
            'houseNo': r['houseNo'], 'serial': r['serial'], 'name': r['name'],
            'denom': r['denom'],
            'net': val(col_net), 'moneyIn': val(col_in),
            'moneyOut': val(col_out), 'clearance': val(col_clr),
        })

    rowCount = len(machines)
    physical = _merge_splits(machines)
    total_net = round(sum(m['net'] for m in physical if m['net'] is not None), 2)
    ranked = sorted([m for m in physical if m['net'] is not None],
                    key=lambda m: m['net'], reverse=True)
    return {
        'venue': summary.get('venue'),
        'businessDate': summary.get('businessDate'),
        'machines': physical,
        'machineCount': len(physical),
        'rowCount': rowCount,
        'totalNet': total_net,
        'negativeCount': sum(1 for m in physical if (m['net'] or 0) < 0),
        'columns': {'net': col_net, 'moneyIn': col_in, 'moneyOut': col_out,
                    'clearance': col_clr},
        'top': ranked[:5],
        'bottom': list(reversed(ranked[-5:])),
    }


def parse_email(summary_text, clearance_text):
    """Full ingest payload from the two report texts of one email."""
    summary = parse_summary_text(summary_text)
    clearance = parse_clearance_text(clearance_text, summary)
    return {
        'venue': summary.get('venue'),
        'businessDate': summary.get('businessDate'),
        'summary': summary,
        'machines': clearance['machines'],
        'machineCount': clearance['machineCount'],
        'totalNet': clearance['totalNet'],
        'reconciles': (summary.get('grossProfit') is not None
                       and abs(clearance['totalNet'] - summary['grossProfit']) <= 0.05),
        '_clearance': clearance,
    }


if __name__ == '__main__':
    import json
    import sys
    base = sys.argv[1] if len(sys.argv) > 1 else '.'
    s = open(f'{base}/summary_20261204.txt').read()
    c = open(f'{base}/clearance_20261204.txt').read()
    pay = parse_email(s, c)
    cl = pay['_clearance']
    print('venue        :', pay['venue'])
    print('business date:', pay['businessDate'])
    print('summary gross:', pay['summary']['grossProfit'])
    print('turnover     :', pay['summary']['turnover'], ' hold%:', pay['summary']['holdPct'])
    print('banking fig  :', pay['summary']['bankingFigure'])
    print('columns      :', cl['columns'])
    print('rows / phys  :', cl['rowCount'], '/', pay['machineCount'])
    print('total net    :', pay['totalNet'], ' reconciles:', pay['reconciles'])
    print('negative     :', cl['negativeCount'])
    print('top 3        :', [(m['houseNo'], m['name'], m['net']) for m in cl['top'][:3]])
    print('bottom 3     :', [(m['houseNo'], m['name'], m['net']) for m in cl['bottom'][:3]])
    m7 = [m for m in pay['machines'] if m['serial'] == 'XAW943308']
    if m7:
        print('machine 7    :', m7[0]['houseNo'], m7[0]['name'], 'net', m7[0]['net'],
              'from', m7[0].get('splitLines'), 'lines')
