"""Connection pool. Every connection is UTC and read-only, whatever the database role allows."""
import logging

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

log = logging.getLogger("app.db")
_pool = None


def open_pool(settings) -> None:
    global _pool
    if not settings.database_url:
        raise RuntimeError("DATABASE_URL is not set")
    _pool = ConnectionPool(
        conninfo=settings.database_url,
        min_size=1,
        max_size=5,
        timeout=10,
        open=False,
        kwargs={
            "row_factory": dict_row,
            "connect_timeout": 5,
            "options": (f"-c timezone=UTC -c statement_timeout={settings.statement_timeout_ms} "
                        "-c default_transaction_read_only=on"),
        },
    )
    _pool.open(wait=False)      # do not crash on startup if the database is briefly unreachable


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


def fetch_all(sql, params=None):
    with _pool.connection() as conn:
        return conn.execute(sql, params).fetchall()


def fetch_one(sql, params=None):
    with _pool.connection() as conn:
        return conn.execute(sql, params).fetchone()


def ping() -> None:
    with _pool.connection(timeout=3) as conn:
        conn.execute("SELECT 1")
