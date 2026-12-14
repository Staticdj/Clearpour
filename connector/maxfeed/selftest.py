"""
Offline self-test for the MAX feed pipeline - no PC-MID, no network.

Fabricates EGMMeterReading messages, wraps them in the generic Avro envelope
exactly as the MAX API would, then runs them through the real envelope decode,
schema-registry lookup (served from a local cache dir) and meter aggregation,
asserting the per-trading-day venue totals come out as deltas.

Run:  python -m maxfeed.selftest
"""
import io
import json
import os
import tempfile
from datetime import datetime

import fastavro

from maxfeed.registry import SchemaRegistry, ENVELOPE_SCHEMA
from maxfeed.meters import MeterTracker

SAMPLE_READING_SCHEMA = {
    "type": "record",
    "name": "EGMMeterReading",
    "namespace": "com.tattsgroup.gaming.monitoring.egm",
    "fields": [
        {"name": "egmId", "type": "string"},
        {"name": "timestamp", "type": "long"},
        {"name": "turnover", "type": "double"},
        {"name": "totalWins", "type": "double"},
        {"name": "serialNumber", "type": ["null", "string"], "default": None},
        {"name": "machineName", "type": ["null", "string"], "default": None},
        {"name": "denom", "type": ["null", "double"], "default": None},
    ],
}

FP_HEX = "01020304"


def _ms(y, m, d, hh=10):
    return int(datetime(y, m, d, hh, 0, 0).timestamp() * 1000)


def _envelope_bytes(reading):
    payload = io.BytesIO()
    fastavro.schemaless_writer(payload, fastavro.parse_schema(SAMPLE_READING_SCHEMA), reading)
    env = {"content": [
        {"key": 3, "value": bytes.fromhex(FP_HEX)},
        {"key": 0, "value": payload.getvalue()},
    ]}
    out = io.BytesIO()
    fastavro.schemaless_writer(out, fastavro.parse_schema(ENVELOPE_SCHEMA), env)
    return out.getvalue()


def main():
    tmp = tempfile.mkdtemp(prefix="maxfeed_test_")
    cache = os.path.join(tmp, "cache")
    os.makedirs(cache)
    with open(os.path.join(cache, FP_HEX + ".avsc"), "w") as f:
        json.dump(SAMPLE_READING_SCHEMA, f)

    reg = SchemaRegistry("http://unused.local", cache_dir=cache)
    trk = MeterTracker(day_start_hour=4,
                       state_path=os.path.join(tmp, "state.json"))

    # Day 1 (10 Dec): egm A opens 1000/400, closes 1500/600 -> net +300
    #                 egm B opens 500/200,  closes 700/500  -> net -100
    readings = [
        {"egmId": "A", "timestamp": _ms(2026, 12, 10, 6), "turnover": 1000.0,
         "totalWins": 400.0, "serialNumber": "SN-A", "machineName": "Dragon", "denom": 0.01},
        {"egmId": "B", "timestamp": _ms(2026, 12, 10, 6), "turnover": 500.0,
         "totalWins": 200.0, "serialNumber": "SN-B", "machineName": "Buffalo", "denom": 0.02},
        {"egmId": "A", "timestamp": _ms(2026, 12, 10, 22), "turnover": 1500.0,
         "totalWins": 600.0, "serialNumber": "SN-A", "machineName": "Dragon", "denom": 0.01},
        {"egmId": "B", "timestamp": _ms(2026, 12, 10, 22), "turnover": 700.0,
         "totalWins": 500.0, "serialNumber": "SN-B", "machineName": "Buffalo", "denom": 0.02},
        # Day 2 (11 Dec): egm A closes 1800/700. Opening = day-1 close 1500/600
        #                 -> net = (1800-700)-(1500-600) = 1100-900 = +200
        {"egmId": "A", "timestamp": _ms(2026, 12, 11, 20), "turnover": 1800.0,
         "totalWins": 700.0, "serialNumber": "SN-A", "machineName": "Dragon", "denom": 0.01},
        # a non-meter message (no egm id) must be ignored
    ]
    for r in readings:
        msg = reg.decode_message(_envelope_bytes(r))
        trk.update(msg)

    p1 = trk.day_payload("2026-12-10", "Area Hotel", account="golden-crown")
    p2 = trk.day_payload("2026-12-11", "Area Hotel", account="golden-crown")

    ok = True
    def check(label, got, want):
        nonlocal ok
        good = abs(got - want) < 1e-6
        ok = ok and good
        print(f"  [{'PASS' if good else 'FAIL'}] {label}: got {got} want {want}")

    print("Day 1 (2026-12-10):")
    check("total net", p1["totalNet"], 200.0)            # +300 + -100
    check("turnover", p1["summary"]["turnover"], 700.0)   # 500 + 200
    check("total wins", p1["summary"]["totalWins"], 500.0)  # 200 + 300
    check("machine count", p1["machineCount"], 2)
    check("negative machines", p1["negativeCount"], 1)
    netA = next(m["net"] for m in p1["machines"] if m["serial"] == "SN-A")
    check("egm A net", netA, 300.0)

    print("Day 2 (2026-12-11) - opening carried from day-1 close:")
    check("total net", p2["totalNet"], 200.0)
    check("machine count", p2["machineCount"], 1)

    print("Persistence round-trip:")
    trk.save()
    trk2 = MeterTracker(day_start_hour=4, state_path=trk.state_path)
    check("reloaded dates", len(trk2.active_dates()), 2)

    print("RESULT:", "ALL PASS" if ok else "FAILURES")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
