"""
Turn the live stream of cumulative EGM meter readings into a per-trading-day
venue summary in the exact shape the Clearpour cloud ingest expects.

EGM meters are cumulative (lifetime) counters, so "net for the trading day" is a
delta: today's latest reading minus the day's opening reading. The opening is the
previous trading day's closing reading when we have it (so the connector having
started mid-day doesn't distort the figure), otherwise the first reading seen
today. State is persisted to JSON so a restart keeps the day's opening.

Which fields of EGMMeterReading are turnover / wins / etc. is schema-specific and
comes from MAX's API docs - it's configured, not hard-coded (see FIELDS below and
the maxApi.meters block in config.json). Net per machine is a direct net meter if
one is configured, otherwise turnover - wins.
"""
import json
import os
from datetime import datetime, timedelta

# Default field-name candidates. Override via maxApi.meters in config.json once
# the real EGMMeterReading_v1 schema is confirmed in the interop lab.
FIELDS = {
    "egm_id": ["egmId", "egmID", "egm_id", "machineId", "serialNumber", "serial"],
    "timestamp": ["timestamp", "eventTime", "meterTime", "readTime", "time"],
    "turnover": ["turnover", "turnOver", "totalTurnover", "coinIn", "amountPlayed"],
    "wins": ["wins", "totalWins", "amountWon", "payouts", "coinOut"],
    "net": ["net", "netProfit", "profit"],
    "money_in": ["moneyIn", "cashIn", "noteIn", "amountIn"],
    "money_out": ["moneyOut", "cashOut", "amountOut"],
    "denom": ["denom", "denomination"],
    "name": ["name", "machineName", "gameName"],
    "serial": ["serialNumber", "serial", "sn"],
    "house_no": ["houseNo", "houseNumber", "egmId"],
}


def _pick(d, names):
    for n in names:
        if n in d and d[n] is not None:
            return d[n]
    return None


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


class MeterTracker:
    def __init__(self, day_start_hour=4, field_map=None, state_path=None):
        self.day_start = int(day_start_hour)
        self.fields = {**FIELDS, **(field_map or {})}
        self.state_path = state_path
        # readings[egm][date] = {"first": {...}, "last": {...}, "meta": {...}}
        self.readings = {}
        self._load()

    # -- field helpers -----------------------------------------------------
    def _f(self, reading, key):
        return _pick(reading, self.fields[key])

    def trading_date(self, reading, now=None):
        ts = self._f(reading, "timestamp")
        dt = None
        if isinstance(ts, (int, float)):
            secs = ts / 1000.0 if ts > 1e11 else float(ts)
            dt = datetime.fromtimestamp(secs)
        elif isinstance(ts, str):
            try:
                dt = datetime.fromisoformat(ts.replace("Z", "+00:00")).replace(tzinfo=None)
            except ValueError:
                dt = None
        if dt is None:
            dt = now or datetime.now()
        return (dt - timedelta(hours=self.day_start)).strftime("%Y-%m-%d")

    def _meter_snapshot(self, reading):
        return {
            "turnover": _num(self._f(reading, "turnover")),
            "wins": _num(self._f(reading, "wins")),
            "net": _num(self._f(reading, "net")),
            "money_in": _num(self._f(reading, "money_in")),
            "money_out": _num(self._f(reading, "money_out")),
        }

    def _net_of(self, snap):
        if snap.get("net") is not None:
            return snap["net"]
        to, wn = snap.get("turnover"), snap.get("wins")
        if to is not None and wn is not None:
            return to - wn
        return None

    # -- ingest a reading --------------------------------------------------
    def update(self, reading, now=None):
        egm = self._f(reading, "egm_id")
        if egm is None:
            return None
        egm = str(egm)
        date = self.trading_date(reading, now=now)
        snap = self._meter_snapshot(reading)
        meta = {
            "houseNo": self._f(reading, "house_no") or egm,
            "serial": self._f(reading, "serial"),
            "name": self._f(reading, "name"),
            "denom": _num(self._f(reading, "denom")),
        }
        per = self.readings.setdefault(egm, {})
        if date not in per:
            per[date] = {"first": snap, "last": snap, "meta": meta}
        else:
            per[date]["last"] = snap
            per[date]["meta"] = meta
        return egm, date

    def _opening(self, egm, date):
        """Previous trading day's close if known, else first reading today."""
        per = self.readings.get(egm, {})
        prior = sorted(d for d in per if d < date)
        if prior:
            return per[prior[-1]]["last"]
        return per.get(date, {}).get("first")

    # -- build the cloud ingest payload for one venue-day ------------------
    def day_payload(self, date, venue_name, account=None):
        machines, total_net = [], 0.0
        neg = 0
        turnover_sum = wins_sum = 0.0
        have_turnover = have_wins = False
        for egm, per in self.readings.items():
            if date not in per:
                continue
            last = per[date]["last"]
            opening = self._opening(egm, date) or per[date]["first"]
            net_last, net_open = self._net_of(last), self._net_of(opening)
            net = None
            if net_last is not None and net_open is not None:
                net = round(net_last - net_open, 2)
                total_net += net
                if net < 0:
                    neg += 1
            for k, acc in (("turnover", "t"), ("wins", "w")):
                a, b = last.get(k), opening.get(k)
                if a is not None and b is not None:
                    if acc == "t":
                        turnover_sum += a - b
                        have_turnover = True
                    else:
                        wins_sum += a - b
                        have_wins = True
            m = per[date]["meta"]
            mi, mo = last.get("money_in"), opening.get("money_in")
            money_in = round(mi - mo, 2) if mi is not None and mo is not None else None
            moo, mob = last.get("money_out"), opening.get("money_out")
            money_out = round(moo - mob, 2) if moo is not None and mob is not None else None
            machines.append({
                "houseNo": m.get("houseNo"), "serial": m.get("serial"),
                "name": m.get("name"), "denom": m.get("denom"), "net": net,
                "moneyIn": money_in, "moneyOut": money_out, "clearance": None,
            })
        summary = {}
        if have_turnover:
            summary["turnover"] = round(turnover_sum, 2)
        if have_wins:
            summary["totalWins"] = round(wins_sum, 2)
        summary["grossProfit"] = round(total_net, 2)
        summary["netProfit"] = round(total_net, 2)
        return {
            "venue": venue_name, "businessDate": date, "account": account,
            "summary": summary, "machines": machines,
            "machineCount": len(machines), "totalNet": round(total_net, 2),
            "negativeCount": neg,
        }

    def active_dates(self):
        dates = set()
        for per in self.readings.values():
            dates.update(per.keys())
        return sorted(dates)

    # -- persistence -------------------------------------------------------
    def save(self):
        if not self.state_path:
            return
        tmp = self.state_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.readings, f)
        os.replace(tmp, self.state_path)

    def _load(self):
        if self.state_path and os.path.exists(self.state_path):
            try:
                with open(self.state_path, encoding="utf-8") as f:
                    self.readings = json.load(f)
            except Exception:
                self.readings = {}

    def prune(self, keep_dates=10):
        """Keep only the most recent N trading dates per EGM."""
        for egm, per in list(self.readings.items()):
            if len(per) > keep_dates:
                for d in sorted(per)[:-keep_dates]:
                    per.pop(d, None)
