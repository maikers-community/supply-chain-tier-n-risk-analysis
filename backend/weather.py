"""Weather risk at a site from the Open-Meteo forecast (free, no key). Owner: A.
get_risk(lat, lon) -> [{"alert": str, "value": float, "date": str}]  (CLAUDE.md contract, called by api.py per supplier)
alerts(lat, lon) -> ("open-meteo" | "offline", same list) when the source matters.
Online: 3 s timeout, result cached in a local JSON file. Offline: the cached forecast (past days dropped), else no alerts.
Every item from get_risk/site_alerts also carries "source": "open-meteo" | "offline" | "illustrative".
Demo: WEATHER_DEMO=1 adds ONE illustrative storm/flood alert at DEMO_SUPPLIER's site (Polyvest, Antwerp; affected in N1),
on top of the live forecast. It is labelled "source": "illustrative" and is not a real forecast.
"""
import json
import os
import tempfile
import threading
import time
from datetime import date, timedelta

import requests

URL = "https://api.open-meteo.com/v1/forecast"
TIMEOUT_S = 3
FORECAST_DAYS = 7
CACHE_FILE = os.getenv("WEATHER_CACHE", os.path.join(tempfile.gettempdir(), "tiern_weather_cache.json"))
CACHE_FRESH_S = 3600  # reuse a cached forecast younger than this without calling the API
OFFLINE_RETRY_S = 60  # after a failed call, skip the network for this long (no 3 s wait per supplier)

# Named thresholds (daily values). Roughly the level of national weather service warnings.
HEAVY_RAIN_MM_PER_DAY = 30.0
STRONG_WIND_GUST_KMH = 75.0
EXTREME_HEAT_C = 35.0
CHECKS = [  # (daily variable, threshold, label, unit)
    ("precipitation_sum", HEAVY_RAIN_MM_PER_DAY, "Heavy rain", "mm"),
    ("wind_gusts_10m_max", STRONG_WIND_GUST_KMH, "Strong wind", "km/h gusts"),
    ("temperature_2m_max", EXTREME_HEAT_C, "Extreme heat", "°C"),
]

DEMO_SUPPLIER = "S11"  # Polyvest Petrochemicals, Antwerp (51.22, 4.4) in suppliers.csv
DEMO_SITE = (51.22, 4.4)
DEMO_GUST_KMH = 110.0  # above STRONG_WIND_GUST_KMH; illustrative value, not a forecast
DEMO_DAYS_AHEAD = 2

_lock = threading.Lock()
_offline_until = 0.0


def _key(lat, lon):
    return f"{float(lat):.2f},{float(lon):.2f}"


def _load_cache() -> dict:
    try:
        with open(CACHE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(key, daily):
    with _lock:
        c = _load_cache()
        c[key] = {"fetched_at": time.time(), "daily": daily}
        try:
            with open(CACHE_FILE, "w", encoding="utf-8") as f:
                json.dump(c, f)
        except OSError:
            pass  # read-only disk: still return the live result


def forecast(lat, lon) -> tuple[str, dict | None]:
    """-> (source, daily arrays) from fresh cache, API, or stale cache."""
    global _offline_until
    key = _key(lat, lon)
    hit = _load_cache().get(key)
    if hit and time.time() - hit["fetched_at"] < CACHE_FRESH_S:
        return "open-meteo", hit["daily"]
    if time.time() >= _offline_until:
        try:
            r = requests.get(URL, timeout=TIMEOUT_S, params={
                "latitude": lat, "longitude": lon, "timezone": "UTC", "forecast_days": FORECAST_DAYS,
                "daily": ",".join(c[0] for c in CHECKS)})
            r.raise_for_status()
            daily = r.json()["daily"]
            _save(key, daily)
            return "open-meteo", daily
        except Exception:
            _offline_until = time.time() + OFFLINE_RETRY_S
    return "offline", hit["daily"] if hit else None


def alerts(lat, lon, today: date | None = None) -> tuple[str, list[dict]]:
    """-> (source, [{"alert", "value", "date"}]) for days >= today that exceed a threshold."""
    source, daily = forecast(lat, lon)
    today = (today or date.today()).isoformat()
    out = []
    for i, day in enumerate((daily or {}).get("time", [])):
        if day < today:
            continue
        for var, limit, label, unit in CHECKS:
            v = (daily.get(var) or [None] * (i + 1))[i]
            if v is not None and v >= limit:
                out.append({"alert": f"{label}: {v:g} {unit} on {day} (threshold {limit:g})", "value": v, "date": day})
    return source, out


def demo_on() -> bool:
    return os.getenv("WEATHER_DEMO", "").strip().lower() in {"1", "true", "yes", "on"}


def demo_alerts(lat, lon, today: date | None = None) -> list[dict]:
    """The illustrative alert, only for the demo site and only with WEATHER_DEMO=1."""
    if not demo_on() or _key(lat, lon) != _key(*DEMO_SITE):
        return []
    day = ((today or date.today()) + timedelta(days=DEMO_DAYS_AHEAD)).isoformat()
    return [{"alert": f"ILLUSTRATIVE storm and flood warning: {DEMO_GUST_KMH:g} km/h gusts and Scheldt flooding risk "
                      f"at the Antwerp site on {day} (demo scenario, not a real forecast)",
             "value": DEMO_GUST_KMH, "date": day, "source": "illustrative"}]


def get_risk(lat, lon) -> list[dict]:
    """Threshold alerts for one site: [{"alert", "value", "date", "source"}]; [] offline without cache.
    With WEATHER_DEMO=1 the demo site also gets the illustrative alert."""
    source, items = alerts(lat, lon)
    return [dict(a, source=source) for a in items] + demo_alerts(lat, lon)


site_alerts = get_risk  # name api.py calls; same function
