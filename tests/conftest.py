import os
import pathlib
from datetime import datetime, timedelta, timezone

import psycopg
import pytest
from fastapi.testclient import TestClient

TEST_URL = os.environ.get("TEST_DATABASE_URL", "postgresql://divvyadmin:testpw@localhost:5432/divvy_test")
BASE = datetime(2026, 11, 5, 12, 0, tzinfo=timezone.utc)

# id, name, capacity, bikes at each of the 5 snapshots
STATIONS = [
    ("S1", "Clark St & Lake St", 15, [0, 0, 0, 0, 0]),                 # always empty
    ("S2", "State St & Madison St", 20, [0, 2, 5, 8, 10]),              # sometimes empty / low
    ("S3", "Navy Pier", 30, [12, 12, 12, 12, 12]),                       # always stocked
    ("S4", "Walden Pkwy & 99th St Public Rack", 0, [0, 0, 0, 0, 0]),   # not a real station
    ("S6", "Elmwood Ave Overflow Ebike Corral", 10, [0, 0, 0, 0, 0]),  # not a real station
]
# start, end, minutes after BASE-3h
TRIPS = [("S1", "S2", 5)] * 3 + [("S2", "S1", 70)] + [("S3", "S2", 100)] * 2 + [("S3", "S1", 130)] \
    + [(None, "S2", 20), ("S1", None, 50)]
WEATHER = [(10, 0), (12, 3.0), (14, 0.5), (20, 0), (22, 0), (25, 0)]    # (temp_c, precip_mm) per hour


def seed(conn):
    for sid, name, cap, _ in STATIONS:
        conn.execute("INSERT INTO station VALUES (%s,%s,41.9,-87.6,%s,'1')", (sid, name, cap))
    for sid, _, _, bikes in STATIONS:
        for k, b in enumerate(bikes):
            conn.execute("INSERT INTO status_snapshot VALUES (%s,%s,%s,0,%s)",
                         (sid, BASE + timedelta(minutes=5 * k), b, 10))
    conn.execute("INSERT INTO bike_type (bike_type_name) VALUES ('classic_bike')")
    conn.execute("INSERT INTO rider_type (rider_type_name) VALUES ('member')")
    start = BASE - timedelta(hours=3)
    for n, (a, b, minutes) in enumerate(TRIPS):
        t0 = start + timedelta(minutes=minutes)
        conn.execute("INSERT INTO trip VALUES (%s,1,1,%s,%s,%s,%s)",
                     (f"R{n}", a, b, t0, t0 + timedelta(minutes=10)))
    # a sub-60-second ride so the quality endpoint has something to count
    conn.execute("INSERT INTO trip VALUES ('RSHORT',1,1,'S3','S3',%s,%s)",
                 (start + timedelta(minutes=140), start + timedelta(minutes=140, seconds=20)))
    for h, (temp, precip) in enumerate(WEATHER):
        conn.execute("INSERT INTO weather_hourly VALUES (%s,%s,%s,5,'x')",
                     (BASE - timedelta(hours=3) + timedelta(hours=h), temp, precip))


@pytest.fixture(scope="session", autouse=True)
def _database():
    schema = (pathlib.Path(__file__).parent / "schema.sql").read_text()
    with psycopg.connect(TEST_URL, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
        conn.execute(schema)
        seed(conn)
    os.environ.update(DATABASE_URL=TEST_URL, CACHE_TTL_SECONDS="0", LIVE_SOURCE="gbfs", LOG_LEVEL="WARNING")
    from app.config import get_settings
    get_settings.cache_clear()
    yield


@pytest.fixture()
def client():
    from app.main import app
    with TestClient(app) as c:
        yield c
