"""Every SQL statement the API runs, in one place.

These are written against the relational tables already loaded in RDS (station, status_snapshot,
trip, weather_hourly). When the gold-layer star schema is final, change the table and column names
here and nowhere else.

Named parameters only (%(name)s). Time windows are anchored to the newest snapshot in the table,
so the API still returns data if the collector pauses.
"""

# Names that mean "not a real docking station". Python-side twin lives in app/stations.py.
EXCLUDED_NAME_PATTERNS = ["%Public Rack%", "%Corral%", "%Overflow%"]

_REAL_ONLY = "(NOT %(real_only)s OR (s.capacity > 0 AND NOT (s.station_name ILIKE ANY(%(excluded)s))))"

LATEST_SNAPSHOT = """
SELECT s.station_id, s.station_name AS name, s.latitude::float AS lat, s.longitude::float AS lon,
       s.capacity, ss.bikes_available, ss.ebikes_available, ss.docks_available, ss.snapshot_ts
FROM status_snapshot ss
JOIN station s ON s.station_id = ss.station_id
WHERE ss.snapshot_ts = (SELECT max(snapshot_ts) FROM status_snapshot)
"""

EMPTY_RATE = f"""
WITH anchor AS (SELECT max(snapshot_ts) AS ts FROM status_snapshot)
SELECT s.station_id, s.station_name, s.capacity, count(*) AS snapshots,
       round(avg((ss.bikes_available = 0)::int)::numeric, 3) AS empty_rate
FROM status_snapshot ss
JOIN anchor a ON ss.snapshot_ts >= a.ts - make_interval(hours => %(hours)s)
JOIN station s ON s.station_id = ss.station_id
WHERE {_REAL_ONLY}
GROUP BY s.station_id, s.station_name, s.capacity
HAVING count(*) >= %(min_snapshots)s
ORDER BY empty_rate DESC, snapshots DESC, s.station_name
LIMIT %(limit)s
"""

LOW_BIKE = f"""
WITH anchor AS (SELECT max(snapshot_ts) AS ts FROM status_snapshot)
SELECT s.station_id, s.station_name, s.capacity, count(*) AS snapshots,
       round(avg((ss.bikes_available <= %(threshold)s)::int)::numeric, 3) AS low_bike_rate
FROM status_snapshot ss
JOIN anchor a ON ss.snapshot_ts >= a.ts - make_interval(hours => %(hours)s)
JOIN station s ON s.station_id = ss.station_id
WHERE {_REAL_ONLY}
GROUP BY s.station_id, s.station_name, s.capacity
HAVING count(*) >= %(min_snapshots)s
ORDER BY low_bike_rate DESC, snapshots DESC, s.station_name
LIMIT %(limit)s
"""

_NET_FLOW = """
WITH o AS (SELECT start_station_id AS sid, count(*) AS n FROM trip
           WHERE start_station_id IS NOT NULL GROUP BY 1),
     i AS (SELECT end_station_id AS sid, count(*) AS n FROM trip
           WHERE end_station_id IS NOT NULL GROUP BY 1)
SELECT s.station_id, s.station_name,
       coalesce(i.n, 0) AS arrivals, coalesce(o.n, 0) AS departures,
       coalesce(i.n, 0) - coalesce(o.n, 0) AS net_flow
FROM station s
LEFT JOIN o ON o.sid = s.station_id
LEFT JOIN i ON i.sid = s.station_id
WHERE o.n IS NOT NULL OR i.n IS NOT NULL
ORDER BY net_flow {direction}, s.station_name
LIMIT %(limit)s
"""
NET_FLOW = {
    "losing": _NET_FLOW.format(direction="ASC"),     # more departures than arrivals: needs bikes
    "gaining": _NET_FLOW.format(direction="DESC"),   # more arrivals than departures: piles up
}

_WEATHER_CTE = """
WITH bounds AS (SELECT min(started_at) AS lo, max(started_at) AS hi FROM trip),
     hourly AS (SELECT date_trunc('hour', started_at) AS hr, count(*) AS trips FROM trip GROUP BY 1)
"""
_WEATHER_FROM = """
FROM weather_hourly w
CROSS JOIN bounds b
LEFT JOIN hourly h ON h.hr = w.weather_hour
WHERE w.weather_hour BETWEEN date_trunc('hour', b.lo) AND b.hi
"""
WEATHER_BY_TEMPERATURE = _WEATHER_CTE + """
SELECT (round(w.temp_c / 5) * 5)::int AS bucket, count(*) AS hours_observed,
       round(avg(coalesce(h.trips, 0)), 1) AS avg_trips_per_hour
""" + _WEATHER_FROM + """
GROUP BY 1 ORDER BY 1
"""
WEATHER_BY_PRECIPITATION = _WEATHER_CTE + """
SELECT CASE WHEN w.precip_mm = 0 THEN 'dry'
            WHEN w.precip_mm < 2.5 THEN 'light rain'
            ELSE 'heavy rain' END AS bucket,
       count(*) AS hours_observed,
       round(avg(coalesce(h.trips, 0)), 1) AS avg_trips_per_hour
""" + _WEATHER_FROM + """
GROUP BY 1 ORDER BY avg(w.precip_mm)
"""

FLOWS_STANDIN = """
SELECT a.station_id AS from_station_id, a.station_name AS from_station,
       b.station_id AS to_station_id,   b.station_name AS to_station, count(*) AS trips
FROM trip t
JOIN station a ON a.station_id = t.start_station_id
JOIN station b ON b.station_id = t.end_station_id
WHERE %(station_id)s::text IS NULL OR t.start_station_id = %(station_id)s::text
GROUP BY 1, 2, 3, 4
ORDER BY trips DESC, from_station, to_station
LIMIT %(limit)s
"""

QUALITY_TRIPS = """
SELECT count(*) AS trip_rows,
       round(100.0 * count(*) FILTER (WHERE start_station_id IS NULL) / NULLIF(count(*), 0), 1)
           AS pct_missing_start_station,
       round(100.0 * count(*) FILTER (WHERE end_station_id IS NULL) / NULLIF(count(*), 0), 1)
           AS pct_missing_end_station,
       count(*) FILTER (WHERE ended_at - started_at < interval '60 seconds') AS rides_under_60s,
       count(*) FILTER (WHERE ended_at - started_at > interval '24 hours')   AS rides_over_24h,
       min(started_at) AS first_trip, max(started_at) AS last_trip
FROM trip
"""

QUALITY_SNAPSHOTS = """
SELECT max(snapshot_ts) AS latest_snapshot,
       round((extract(epoch FROM now() - max(snapshot_ts)) / 60)::numeric, 1) AS latest_snapshot_age_minutes,
       (SELECT count(*) FROM station) AS stations,
       (SELECT CASE WHEN reltuples >= 0 THEN reltuples::bigint END
          FROM pg_class WHERE oid = 'status_snapshot'::regclass) AS approx_snapshot_rows
FROM status_snapshot
"""
