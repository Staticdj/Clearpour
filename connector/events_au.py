"""
Australian / NSW events calendar for the Manager's Brief.

Pure Python, no network, no dependencies. Everything is computed for any year,
so it keeps working with no maintenance. Two kinds of thing live here:

  * Public holidays (NSW)       - trade drivers AND staffing/penalty-rate days
  * Hospitality "trade days"    - Halloween, Melbourne Cup, Mother's Day, NYE...
    (not days off, but days that move takings and need rostering)

upcoming_events(ref_date, days_ahead) is what the brief calls: it returns the
events in the window ahead, each with a short note on what it means for a pub.

School-holiday and grand-final dates are approximate and flagged as such - the
exact dates shift year to year, so treat them as a heads-up, not gospel.
"""
from datetime import date, timedelta


# ---------------------------------------------------------------------------
# date helpers
# ---------------------------------------------------------------------------
def _easter_sunday(year):
    """Western (Gregorian) Easter - Anonymous Gregorian algorithm."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _nth_weekday(year, month, weekday, n):
    """n-th weekday of a month. weekday: Mon=0..Sun=6. n=1 is first."""
    d = date(year, month, 1)
    shift = (weekday - d.weekday()) % 7
    return d + timedelta(days=shift + 7 * (n - 1))


def _observed(d):
    """If a holiday lands on a weekend, NSW shifts the public holiday forward."""
    if d.weekday() == 5:      # Saturday -> Monday
        return d + timedelta(days=2)
    if d.weekday() == 6:      # Sunday -> Monday
        return d + timedelta(days=1)
    return d


# ---------------------------------------------------------------------------
# NSW public holidays for a given year  ->  {date: name}
# ---------------------------------------------------------------------------
def nsw_public_holidays(year):
    easter = _easter_sunday(year)
    good_friday = easter - timedelta(days=2)
    easter_sat = easter - timedelta(days=1)
    easter_mon = easter + timedelta(days=1)

    hols = {
        date(year, 1, 1): "New Year's Day",
        date(year, 1, 26): "Australia Day",
        good_friday: "Good Friday",
        easter_sat: "Easter Saturday",
        easter: "Easter Sunday",
        easter_mon: "Easter Monday",
        date(year, 4, 25): "ANZAC Day",
        _nth_weekday(year, 6, 0, 2): "King's Birthday",      # 2nd Mon June (NSW)
        _nth_weekday(year, 10, 0, 1): "Labour Day",          # 1st Mon Oct (NSW)
        date(year, 12, 25): "Christmas Day",
        date(year, 12, 26): "Boxing Day",
    }
    # add the "observed" extra day for the fixed-date ones that fell on a weekend
    out = {}
    for d, name in hols.items():
        out[d] = name
        if name in ("New Year's Day", "Australia Day", "Christmas Day", "Boxing Day"):
            obs = _observed(d)
            if obs != d:
                out[obs] = name + " (observed)"
    return out


# ---------------------------------------------------------------------------
# Hospitality "trade days" for a given year  ->  list of (date, name, note)
# ---------------------------------------------------------------------------
def hospitality_days(year):
    easter = _easter_sunday(year)
    days = [
        (date(year, 2, 14), "Valentine's Day", "Couples dining - push a set menu / bookings."),
        (_nth_weekday(year, 5, 6, 2), "Mother's Day", "Biggest lunch of the year - take bookings early, roster the kitchen up."),
        (_nth_weekday(year, 9, 6, 1), "Father's Day", "Strong lunch/dinner - sport on the screens helps."),
        (date(year, 10, 31), "Halloween", "Themed night / promo opportunity, esp. if it's a Fri/Sat."),
        (_nth_weekday(year, 11, 1, 2), "Melbourne Cup", "Huge midweek day for pubs - lunch, sweeps, race screens. Roster up."),
        (date(year, 12, 24), "Christmas Eve", "Busy drinks night, then quiet - watch staffing."),
        (date(year, 12, 31), "New Year's Eve", "Peak night - max roster, consider a function/ticketed event."),
        (easter - timedelta(days=2), "Good Friday (trade)", "Trading restrictions may apply - check what you can serve."),
        # approximate sport finals (dates shift yearly)
        (_nth_weekday(year, 9, 5, 4), "AFL Grand Final (approx)", "Big screens day - confirm the real date."),
        (_nth_weekday(year, 10, 6, 1), "NRL Grand Final (approx)", "Big screens day - confirm the real date."),
    ]
    return days


# ---------------------------------------------------------------------------
# NSW school holidays (approximate windows) -> list of (start, end, name)
# Exact dates vary; these are typical and flagged approximate in the note.
# ---------------------------------------------------------------------------
def nsw_school_holidays(year):
    return [
        (date(year, 1, 1), date(year, 1, 28), "Summer school holidays"),
        (_nth_weekday(year, 4, 5, 2), _nth_weekday(year, 4, 5, 2) + timedelta(days=15), "Autumn school holidays"),
        (_nth_weekday(year, 7, 5, 1), _nth_weekday(year, 7, 5, 1) + timedelta(days=15), "Winter school holidays"),
        (_nth_weekday(year, 9, 5, 4), _nth_weekday(year, 9, 5, 4) + timedelta(days=15), "Spring school holidays"),
        (date(year, 12, 20), date(year, 12, 31), "Summer school holidays"),
    ]


# ---------------------------------------------------------------------------
# What the brief asks for: events in the window ahead
# ---------------------------------------------------------------------------
def upcoming_events(ref_date=None, days_ahead=14):
    """Return [{date, name, kind, note, dow}] for the window [ref, ref+days]."""
    ref = ref_date or date.today()
    end = ref + timedelta(days=days_ahead)
    years = {ref.year, end.year}

    items = []

    def add(d, name, kind, note):
        if ref <= d <= end:
            items.append({"date": d.isoformat(), "name": name, "kind": kind,
                           "note": note, "dow": d.strftime("%a")})

    for y in years:
        for d, name in nsw_public_holidays(y).items():
            add(d, name, "public_holiday",
                "Public holiday - expect different trade and penalty rates; plan the roster.")
        for d, name, note in hospitality_days(y):
            add(d, name, "trade_day", note)
        # school holidays: flag the day they start, within the window
        for start, _endd, name in nsw_school_holidays(y):
            add(start, name + " start (approx)", "school",
                "School holidays lift daytime/family trade - confirm exact dates.")

    items.sort(key=lambda x: x["date"])
    # de-dupe same date+name
    seen = set()
    out = []
    for it in items:
        k = (it["date"], it["name"])
        if k not in seen:
            seen.add(k)
            out.append(it)
    return out


if __name__ == "__main__":
    import json
    print(json.dumps(upcoming_events(date(2026, 12, 3), 40), indent=2))
