"""Settings come from environment variables so the same image runs locally and on AWS."""
import os
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class Settings:
    database_url: str
    log_level: str
    live_source: str            # "gbfs" (call Divvy's live feed) or "db" (latest stored snapshot)
    gbfs_discovery_url: str
    graph_backend: str          # "postgres" (temporary stand-in) or "neo4j"
    neo4j_uri: str
    neo4j_user: str
    neo4j_password: str
    cache_ttl_seconds: int      # 0 disables the in-memory cache for analytics endpoints
    statement_timeout_ms: int
    low_bike_threshold: int


@lru_cache
def get_settings() -> Settings:
    env = os.environ.get
    return Settings(
        database_url=env("DATABASE_URL", ""),
        log_level=env("LOG_LEVEL", "INFO").upper(),
        live_source=env("LIVE_SOURCE", "gbfs").lower(),
        gbfs_discovery_url=env("GBFS_DISCOVERY_URL", "https://gbfs.divvybikes.com/gbfs/gbfs.json"),
        graph_backend=env("GRAPH_BACKEND", "postgres").lower(),
        neo4j_uri=env("NEO4J_URI", ""),
        neo4j_user=env("NEO4J_USER", ""),
        neo4j_password=env("NEO4J_PASSWORD", ""),
        cache_ttl_seconds=int(env("CACHE_TTL_SECONDS", "300")),
        statement_timeout_ms=int(env("STATEMENT_TIMEOUT_MS", "20000")),
        low_bike_threshold=int(env("LOW_BIKE_THRESHOLD", "3")),
    )
