import logging
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import psycopg
from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from psycopg_pool import PoolTimeout

from . import db, graph, queries
from .cache import TTLCache
from .config import get_settings
from .live import LiveFeed, LiveFeedError
from .logging_setup import configure_logging
from .stations import classify, is_real_station, summarize

log = logging.getLogger("app")
STATIC_DIR = Path(__file__).parent / "static"

REQUESTS = Counter("http_requests_total", "HTTP requests", ["method", "path", "status"])
LATENCY = Histogram("http_request_duration_seconds", "HTTP request latency", ["method", "path"])


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level)
    db.open_pool(settings)
    app.state.live = LiveFeed(settings.gbfs_discovery_url)
    app.state.cache = TTLCache()
    log.info("startup", extra={"live_source": settings.live_source, "graph_backend": settings.graph_backend})
    yield
    db.close_pool()


app = FastAPI(
    title="Divvy rebalancing API",
    description="Live station availability, empty-station and net-flow analytics, weather impact "
                "and station-to-station flows for Chicago Divvy.",
    version="0.1.0",
    lifespan=lifespan,
)


@app.middleware("http")
async def observe(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
    started = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response
    finally:
        elapsed = time.perf_counter() - started
        route = request.scope.get("route")
        path = route.path if route else "unmatched"     # keeps metric labels bounded
        REQUESTS.labels(request.method, path, str(status)).inc()
        LATENCY.labels(request.method, path).observe(elapsed)
        if path not in ("/ping", "/metrics"):
            log.info("request", extra={"request_id": request_id, "method": request.method,
                                       "path": request.url.path, "status": status,
                                       "duration_ms": round(elapsed * 1000, 1)})


@app.exception_handler(psycopg.errors.QueryCanceled)
async def query_timeout(request: Request, exc: Exception):
    log.error("query timed out", extra={"path": request.url.path})
    return JSONResponse({"detail": "query timed out"}, status_code=504)


@app.exception_handler(psycopg.OperationalError)
@app.exception_handler(PoolTimeout)
async def database_down(request: Request, exc: Exception):
    log.error("database unavailable", extra={"path": request.url.path, "error": str(exc)[:200]})
    return JSONResponse({"detail": "database unavailable"}, status_code=503)


@app.exception_handler(graph.GraphUnavailable)
async def graph_down(request: Request, exc: Exception):
    log.error("graph database unavailable", extra={"error": str(exc)[:200]})
    return JSONResponse({"detail": f"graph database unavailable: {exc}"}, status_code=503)


def _cached(request: Request, key, fn):
    ttl = get_settings().cache_ttl_seconds
    if ttl <= 0:
        return fn()
    value, _ = request.app.state.cache.get_or_set(key, ttl, fn)
    return value


# ---- health and metrics ----------------------------------------------------------------------

@app.get("/ping", include_in_schema=False)
def ping():
    """Liveness only. ECS Express Mode checks /ping by default, and the Dockerfile uses it too."""
    return Response("ok", media_type="text/plain")


@app.get("/health", tags=["ops"])
def health():
    """Readiness: confirms the database answers."""
    try:
        db.ping()
        return {"status": "ok", "database": "up"}
    except Exception:
        log.exception("health check failed")
        return JSONResponse({"status": "degraded", "database": "down"}, status_code=503)


@app.get("/metrics", include_in_schema=False)
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/", include_in_schema=False)
def dashboard():
    return FileResponse(STATIC_DIR / "index.html")


# ---- live stations ---------------------------------------------------------------------------

def _stations_from_db():
    rows = db.fetch_all(queries.LATEST_SNAPSHOT)
    as_of = rows[0]["snapshot_ts"] if rows else None
    out = [{**{k: v for k, v in r.items() if k != "snapshot_ts"}, "is_installed": None, "is_renting": None}
           for r in rows]
    return as_of, out


@app.get("/api/stations/current", tags=["stations"])
def stations_current(
    request: Request,
    source: Literal["gbfs", "db"] | None = None,
    real_only: bool = True,
    state: Literal["empty", "low", "ok", "offline"] | None = None,
    limit: int = Query(5000, ge=1, le=5000),
):
    """Current bikes at every station. Default source is Divvy's live feed; if that is unreachable
    the latest snapshot stored in the database is returned and `fallback` is true."""
    settings = get_settings()
    chosen, fallback = source or settings.live_source, False
    as_of, rows = None, []
    if chosen == "gbfs":
        try:
            as_of, rows = request.app.state.live.snapshot()
        except LiveFeedError as exc:
            log.warning("live feed unavailable, falling back to database", extra={"error": str(exc)[:200]})
            chosen, fallback = "db", True
    if chosen == "db":
        as_of, rows = _stations_from_db()
    for row in rows:
        row["is_real_station"] = is_real_station(row["name"], row["capacity"])
        row["state"] = classify(row["bikes_available"], row["is_installed"], row["is_renting"],
                                settings.low_bike_threshold)
    if real_only:
        rows = [r for r in rows if r["is_real_station"]]
    summary = summarize(rows)
    if state:
        rows = [r for r in rows if r["state"] == state]
    return {"source": chosen, "fallback": fallback, "as_of": as_of, "count": len(rows),
            "summary": summary, "stations": rows[:limit]}


# ---- analytics -------------------------------------------------------------------------------

@app.get("/api/metrics/empty-rate", tags=["analytics"])
def empty_rate(
    request: Request,
    hours: int = Query(72, ge=1, le=24 * 60, description="Window ending at the newest snapshot"),
    min_snapshots: int = Query(20, ge=1),
    limit: int = Query(20, ge=1, le=200),
    real_only: bool = True,
):
    """Share of 5-minute snapshots in which a station had zero bikes."""
    params = {"hours": hours, "min_snapshots": min_snapshots, "limit": limit, "real_only": real_only,
              "excluded": queries.EXCLUDED_NAME_PATTERNS}
    rows = _cached(request, ("empty", hours, min_snapshots, limit, real_only),
                   lambda: db.fetch_all(queries.EMPTY_RATE, params))
    return {"window_hours": hours, "real_stations_only": real_only, "rows": rows}


@app.get("/api/metrics/low-bike", tags=["analytics"])
def low_bike(
    request: Request,
    threshold: int = Query(3, ge=0, le=50, description="Counts as low at or below this many bikes"),
    hours: int = Query(72, ge=1, le=24 * 60),
    min_snapshots: int = Query(20, ge=1),
    limit: int = Query(20, ge=1, le=200),
    real_only: bool = True,
):
    """How often a station sits at or below a bike threshold."""
    params = {"threshold": threshold, "hours": hours, "min_snapshots": min_snapshots, "limit": limit,
              "real_only": real_only, "excluded": queries.EXCLUDED_NAME_PATTERNS}
    rows = _cached(request, ("low", threshold, hours, min_snapshots, limit, real_only),
                   lambda: db.fetch_all(queries.LOW_BIKE, params))
    return {"threshold": threshold, "window_hours": hours, "real_stations_only": real_only, "rows": rows}


@app.get("/api/metrics/net-flow", tags=["analytics"])
def net_flow(
    request: Request,
    direction: Literal["losing", "gaining"] = "losing",
    limit: int = Query(20, ge=1, le=200),
):
    """Arrivals minus departures per station. `losing` lists stations that drain; `gaining` those that pile up."""
    rows = _cached(request, ("flow", direction, limit),
                   lambda: db.fetch_all(queries.NET_FLOW[direction], {"limit": limit}))
    return {"direction": direction, "note": "Based on trips with a matched station.", "rows": rows}


@app.get("/api/metrics/weather-impact", tags=["analytics"])
def weather_impact(request: Request, group_by: Literal["temperature", "precipitation"] = "temperature"):
    """Average trips per hour for each weather bucket (hours without trips count as zero)."""
    sql = queries.WEATHER_BY_TEMPERATURE if group_by == "temperature" else queries.WEATHER_BY_PRECIPITATION
    rows = _cached(request, ("weather", group_by), lambda: db.fetch_all(sql))
    return {"group_by": group_by, "unit": "degrees C (5-degree buckets)" if group_by == "temperature" else "mm per hour",
            "rows": rows}


@app.get("/api/flows", tags=["graph"])
def flows(
    station_id: str | None = None,
    limit: int = Query(20, ge=1, le=200),
):
    """Busiest station-to-station routes. Served by the graph database once GRAPH_BACKEND=neo4j."""
    return graph.top_flows(get_settings(), station_id, limit)


@app.get("/api/quality", tags=["ops"])
def quality():
    """Data-quality snapshot of what the app is serving."""
    trips = db.fetch_one(queries.QUALITY_TRIPS)
    snaps = db.fetch_one(queries.QUALITY_SNAPSHOTS)
    return {"trips": trips, "snapshots": snaps}
