"""Station-to-station flows.

GRAPH_BACKEND=postgres  -> temporary stand-in computed from the trip table. Do NOT demo with this;
                           the rubric needs a real non-relational query.
GRAPH_BACKEND=neo4j     -> runs the Cypher below. Adjust labels and properties to match the graph
                           model your teammate loads (Station nodes, TRIP_TO relationships).
"""
import logging

from . import db, queries

log = logging.getLogger("app.graph")
_driver = None


class GraphUnavailable(Exception):
    pass


CYPHER_TOP_FLOWS = """
MATCH (a:Station)-[r:TRIP_TO]->(b:Station)
WHERE $station_id IS NULL OR a.station_id = $station_id
RETURN a.station_id AS from_station_id, a.name AS from_station,
       b.station_id AS to_station_id,   b.name AS to_station,
       r.trips AS trips
ORDER BY trips DESC
LIMIT $limit
"""


def _neo4j_driver(settings):
    global _driver
    if _driver is None:
        try:
            from neo4j import GraphDatabase
        except ImportError as exc:
            raise GraphUnavailable("neo4j driver is not installed (pip install neo4j)") from exc
        if not settings.neo4j_uri:
            raise GraphUnavailable("NEO4J_URI is not set")
        _driver = GraphDatabase.driver(settings.neo4j_uri, auth=(settings.neo4j_user, settings.neo4j_password))
    return _driver


def top_flows(settings, station_id, limit):
    if settings.graph_backend == "neo4j":
        try:
            driver = _neo4j_driver(settings)
            records, _, _ = driver.execute_query(CYPHER_TOP_FLOWS, station_id=station_id, limit=limit)
            return {"backend": "neo4j", "flows": [r.data() for r in records]}
        except GraphUnavailable:
            raise
        except Exception as exc:
            log.exception("neo4j query failed")
            raise GraphUnavailable(str(exc)) from exc
    rows = db.fetch_all(queries.FLOWS_STANDIN, {"station_id": station_id, "limit": limit})
    return {
        "backend": "postgres-standin",
        "note": "Graph database not connected. These flows come from the PostgreSQL trip table.",
        "flows": rows,
    }
