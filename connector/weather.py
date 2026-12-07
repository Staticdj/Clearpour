"""
Weather for the Manager's Brief, via Open-Meteo.

Open-Meteo is free and needs no API key, which suits a product you ship to many
venues - nothing to provision per customer. Each venue gives a lat/lon in config
(venueMeta); we fetch a short daily forecast for the week ahead.

Everything here is defensive: if the network is blocked or the service is down,
get_forecast returns None and the brief simply leaves weather out rather than
failing. The parsing is split out (parse_daily) so it can be tested offline.
"""
import json

try:
    import requests
except Exception:                      # pragma: no cover
    requests = None

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

# WMO weather codes -> short description (what a manager cares about)
WMO = {
    0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Fog",
    51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle",
    56: "Freezing drizzle", 57: "Freezing drizzle",
    61: "Light rain", 63: "Rain", 65: "Heavy rain",
    66: "Freezing rain", 67: "Freezing rain",
    71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains",
    80: "Light showers", 81: "Showers", 82: "Heavy showers",
    85: "Snow showers", 86: "Snow showers",
    95: "Thunderstorm", 96: "Thunderstorm w/ hail", 99: "Thunderstorm w/ hail",
}


def describe_code(code):
    try:
        return WMO.get(int(code), "Unknown")
    except Exception:
        return "Unknown"


def parse_daily(payload):
    """Turn an Open-Meteo response into a list of per-day dicts. Pure; testable."""
    d = (payload or {}).get("daily") or {}
    days = d.get("time") or []
    out = []
    for i, day in enumerate(days):
        def g(key):
            arr = d.get(key) or []
            return arr[i] if i < len(arr) else None
        code = g("weather_code")
        out.append({
            "date": day,
            "max": g("temperature_2m_max"),
            "min": g("temperature_2m_min"),
            "rainMm": g("precipitation_sum"),
            "rainProb": g("precipitation_probability_max"),
            "code": code,
            "desc": describe_code(code) if code is not None else None,
        })
    return out


def summarise_day(day):
    """One short human line for a day, e.g. 'Sat: 32C, showers (70% rain)'."""
    try:
        from datetime import date
        dow = date.fromisoformat(day["date"]).strftime("%a")
    except Exception:
        dow = day.get("date", "?")
    bits = []
    if day.get("max") is not None:
        lo = day.get("min")
        bits.append(f"{round(day['max'])}C" + (f" (low {round(lo)})" if lo is not None else ""))
    if day.get("desc"):
        bits.append(day["desc"].lower())
    if day.get("rainProb") is not None and day["rainProb"] >= 40:
        bits.append(f"{int(day['rainProb'])}% rain")
    return f"{dow}: " + ", ".join(bits) if bits else dow


def get_forecast(lat, lon, days=7, tz="Australia/Sydney", timeout=15):
    """Return a list of per-day dicts for the week ahead, or None on any failure."""
    if requests is None or lat is None or lon is None:
        return None
    params = {
        "latitude": lat, "longitude": lon, "timezone": tz,
        "forecast_days": max(1, min(int(days), 16)),
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                 "precipitation_sum,precipitation_probability_max",
    }
    try:
        r = requests.get(FORECAST_URL, params=params, timeout=timeout)
        if r.status_code != 200:
            return None
        return parse_daily(r.json())
    except Exception:
        return None


if __name__ == "__main__":
    # offline parse test with a tiny sample payload
    sample = {"daily": {
        "time": ["2026-12-04", "2026-12-05", "2026-12-06"],
        "weather_code": [2, 80, 95],
        "temperature_2m_max": [28.4, 32.1, 24.9],
        "temperature_2m_min": [15.2, 18.0, 16.1],
        "precipitation_sum": [0.0, 6.4, 12.1],
        "precipitation_probability_max": [10, 70, 85],
    }}
    for day in parse_daily(sample):
        print(summarise_day(day))
