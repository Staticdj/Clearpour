"""
Offline self-test for the Manager's Brief. No SQL Server, no network, no AI.

It mocks the two already-tested pieces (the SQL layer via logic.overview/flags and
_period_sales, and the weather HTTP call) and exercises everything new: event
assembly, weather summarising, rostering summary, context building, and the
rule-based brief. Run: python3 selftest_brief.py
"""
import datetime
import brief
import rostering
import weather as weathermod


# ---- mock the SQL-backed pieces -------------------------------------------
def fake_overview(db, mapping, period, venues, locations, day):
    return {
        "kpis": [
            {"label": "Sales (inc GST)", "value": "$18,420", "change": 6.2, "upGood": True},
            {"label": "Transactions", "value": "1,204", "change": 3.1, "upGood": True},
            {"label": "Average sale", "value": "$15.30", "change": 3.0, "upGood": True},
            {"label": "Gross profit %", "value": "61.4%", "change": -0.8, "upGood": True},
        ],
        "venues": [
            {"name": "Area Hotel", "sales": 11230.0, "change": 8.4},
            {"name": "Hotel Leeton", "sales": 7190.0, "change": 2.1},
        ],
    }


def fake_flags(db, mapping, period, venues, locations, day, thr):
    return {"flagged": 2, "high": 1, "rows": [
        {"clerk": "Jamie", "venue": "Area Hotel", "why": "A sale of $140 voided in full; Refunds 3x the venue average"},
        {"clerk": "Sam", "venue": "Hotel Leeton", "why": "No-sales 41 (limit 30)"},
    ]}


def fake_period_sales(db, mapping, fr, to, venues, locations, day):
    # this-period vs last-year: pick by year
    return {"sales": 18420.0 if fr.year == 2026 else 16950.0, "transactions": 1204}


def fake_forecast(lat, lon, days=7, tz=None, timeout=None):
    base = datetime.date(2026, 12, 4)
    sample = [
        (2, 29.0, 15.0, 0.0, 10), (1, 33.0, 18.0, 0.0, 5), (80, 24.0, 16.0, 6.0, 70),
        (3, 22.0, 14.0, 1.0, 30), (0, 31.0, 17.0, 0.0, 5), (1, 34.0, 19.0, 0.0, 5),
        (95, 23.0, 16.0, 14.0, 85),
    ]
    out = []
    for i, (code, mx, mn, rain, prob) in enumerate(sample):
        out.append({"date": (base + datetime.timedelta(days=i)).isoformat(),
                    "max": mx, "min": mn, "rainMm": rain, "rainProb": prob,
                    "code": code, "desc": weathermod.describe_code(code)})
    return out


brief.logic.overview = fake_overview
brief.logic.flags = fake_flags
brief._period_sales = fake_period_sales
brief.weathermod.get_forecast = fake_forecast


CFG = {
    "businessName": "Golden Crown Hotels",
    "venueMeta": {"Area Hotel": {"lat": -34.29, "lon": 146.05},
                  "Hotel Leeton": {"lat": -34.56, "lon": 146.40}},
    "ai": {"provider": "claude", "key": ""},      # no key -> rule-based path
    "rostering": {"provider": "none"},
}
THR = {"VoidSale": 50, "Refund": 50, "ItemVoid": 250, "Discount": 250,
       "NoSale": 30, "OutlierX": 2.5, "MinSales": 200}


class DummyMapping(dict):
    pass


def run():
    import iqmap
    # patch preset_range so we don't need a real 'period' round-trip to be meaningful
    mapping = {"financials": {"x": 1}}  # truthy so _period_sales picks financials path (not used, mocked)
    out = brief.build_brief(db=None, mapping=mapping, cfg=CFG, period="this week",
                            venues=[], locations=[], day=4, thr=THR)
    print("=== source:", out["source"], "| period:", out["period"], "===\n")
    print(out["brief"])
    print("\n=== weather summary (Area Hotel) ===")
    print("\n".join(out["weather"][0]["summary"]))
    print("\n=== events ahead ===")
    for e in out["events"][:6]:
        print(f"{e['date']} {e['dow']} {e['name']}")

    print("\n=== rostering summary test (Tanda flatten) ===")
    sample = [{"rosters": [{"shifts": [
        {"start": 1765000000, "finish": 1765028800, "cost": 420.0},
        {"start": 1765086400, "finish": 1765115200, "cost": 400.0},
    ]}]}][0]
    shifts = rostering.TandaProvider._shifts_from_tanda(sample)
    res = rostering._summarise_shifts(shifts, "Area Hotel",
                                      datetime.date(2026, 12, 4), datetime.date(2026, 12, 11), "Tanda")
    print(res)

    print("\n=== Roubler GraphQL parse test (mock) ===")
    test_roubler()


def test_roubler():
    """Mock the OAuth token + GraphQL POST and check we filter by location and total."""
    prov = rostering.RoublerProvider({"clientId": "x", "clientSecret": "y",
                                      "companyId": "c1", "venueMap": {"Area Hotel": "10"}})
    prov._access_token = lambda: "fake-access"      # skip the real OAuth round-trip

    class FakeResp:
        status_code = 200
        def json(self):
            return {"data": {"shifts": [
                {"startTime": "2026-12-04T17:00:00Z", "hours": 6.0, "cost": 210.0,
                 "location": {"id": "10", "name": "Area Hotel"}},
                {"startTime": "2026-12-05T17:00:00Z", "hours": 8.0, "cost": 300.0,
                 "location": {"id": "10", "name": "Area Hotel"}},
                {"startTime": "2026-12-05T17:00:00Z", "hours": 5.0, "cost": 180.0,
                 "location": {"id": "11", "name": "Hotel Leeton"}},   # other venue - filtered out
            ]}}

    orig = rostering.requests
    class FakeReq:
        @staticmethod
        def post(*a, **k):
            return FakeResp()
    rostering.requests = FakeReq
    try:
        res = prov.rostered("Area Hotel", datetime.date(2026, 12, 4), datetime.date(2026, 12, 11))
    finally:
        rostering.requests = orig
    print(res)
    assert res["hours"] == 14.0 and res["cost"] == 510.0, "Roubler filter/total wrong"
    print("Roubler parse OK (filtered to Area Hotel: 14.0h, $510)")


if __name__ == "__main__":
    run()
