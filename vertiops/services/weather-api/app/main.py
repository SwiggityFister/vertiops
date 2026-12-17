"""weather-api: live METAR weather with a simple GO / NO-GO for landings.

Data: aviationweather.gov public METAR API. Results are cached for a few
minutes; if the upstream is down we serve the last good report marked stale.

The GO / NO-GO thresholds are illustrative for a demo, not operational limits.
"""
import logging
import os
import time

import httpx
from fastapi import FastAPI, HTTPException
from prometheus_client import Counter
from prometheus_fastapi_instrumentator import Instrumentator

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("weather-api")

METAR_URL = os.getenv("METAR_URL", "https://aviationweather.gov/api/data/metar")
STATIONS = [s.strip().upper() for s in os.getenv("STATIONS", "WMKK,WMSA").split(",") if s.strip()]
CACHE_TTL = int(os.getenv("CACHE_TTL_SECONDS", "300"))
MAX_WIND_KT = int(os.getenv("MAX_WIND_KT", "25"))
MAX_GUST_KT = int(os.getenv("MAX_GUST_KT", "30"))
NO_GO_CATEGORIES = {"IFR", "LIFR"}

UPSTREAM_ERRORS = Counter("weather_upstream_errors_total", "Failed calls to the METAR API")
STALE_SERVED = Counter("weather_stale_served_total", "Responses served from stale cache")

app = FastAPI(title="VertiOps weather-api", version=os.getenv("APP_VERSION", "dev"))
Instrumentator().instrument(app).expose(app, endpoint="/metrics", include_in_schema=False)

_cache: dict[str, tuple[float, dict]] = {}


def _num(value):
    """METAR values can be numbers, strings like '6+', or missing."""
    if value is None:
        return None
    try:
        return float(str(value).rstrip("+"))
    except ValueError:
        return None


def assess(metar: dict) -> dict:
    wind = _num(metar.get("wspd"))
    gust = _num(metar.get("wgst"))
    category = metar.get("fltCat")
    reasons = []
    if wind is not None and wind >= MAX_WIND_KT:
        reasons.append(f"wind {wind:.0f} kt >= {MAX_WIND_KT} kt")
    if gust is not None and gust >= MAX_GUST_KT:
        reasons.append(f"gusts {gust:.0f} kt >= {MAX_GUST_KT} kt")
    if category in NO_GO_CATEGORIES:
        reasons.append(f"flight category {category}")
    return {
        "icao": metar.get("icaoId"),
        "raw": metar.get("rawOb"),
        "observed": metar.get("reportTime"),
        "flight_category": category,
        "wind_dir": metar.get("wdir"),
        "wind_kt": wind,
        "gust_kt": gust,
        "visibility_sm": metar.get("visib"),
        "decision": "NO-GO" if reasons else "GO",
        "reasons": reasons,
    }


def fetch(icao: str) -> dict:
    now = time.time()
    cached = _cache.get(icao)
    if cached and now - cached[0] < CACHE_TTL:
        return {**cached[1], "stale": False}
    try:
        r = httpx.get(METAR_URL, params={"ids": icao, "format": "json"}, timeout=5.0)
        r.raise_for_status()
        reports = r.json() if r.content else []
        if not reports:
            raise HTTPException(404, f"no METAR found for {icao}")
        result = assess(reports[0])
        _cache[icao] = (now, result)
        return {**result, "stale": False}
    except HTTPException:
        raise
    except Exception as e:  # network error, timeout, bad JSON
        UPSTREAM_ERRORS.inc()
        log.warning("METAR fetch failed for %s: %s", icao, e)
        if cached:
            STALE_SERVED.inc()
            return {**cached[1], "stale": True}
        raise HTTPException(503, f"weather unavailable for {icao}")


@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"status": "ok"}


@app.get("/readyz", include_in_schema=False)
def readyz():
    # Ready even if the upstream API is down: we degrade to stale/503 per request.
    return {"status": "ready"}


@app.get("/api/weather")
def weather_all():
    results = []
    for icao in STATIONS:
        try:
            results.append(fetch(icao))
        except HTTPException as e:
            results.append({"icao": icao, "decision": "UNKNOWN", "error": e.detail})
    return results


@app.get("/api/weather/{icao}")
def weather_one(icao: str):
    return fetch(icao.upper())
