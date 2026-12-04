import httpx
import pytest

from app import db
from app.live import LiveFeed


def _live_feed(status_code=200):
    discovery = {"data": {"en": {"feeds": [
        {"name": "station_status", "url": "http://feeds.test/status.json"},
        {"name": "station_information", "url": "http://feeds.test/info.json"}]}}}
    info = {"data": {"stations": [
        {"station_id": "a", "name": "Alpha St", "lat": 41.9, "lon": -87.6, "capacity": 15},
        {"station_id": "b", "name": "Beta St", "lat": 41.91, "lon": -87.61, "capacity": 15},
        {"station_id": "c", "name": "Gamma Public Rack", "lat": 41.92, "lon": -87.62, "capacity": 0},
        {"station_id": "d", "name": "Delta St", "lat": 41.93, "lon": -87.63, "capacity": 15}]}}
    status = {"last_updated": 1783258800, "data": {"stations": [
        {"station_id": "a", "num_bikes_available": 0, "num_ebikes_available": 0, "num_docks_available": 15,
         "is_installed": 1, "is_renting": 1},
        {"station_id": "b", "num_bikes_available": 2, "num_ebikes_available": 1, "num_docks_available": 13,
         "is_installed": 1, "is_renting": 1},
        {"station_id": "c", "num_bikes_available": 0, "num_ebikes_available": 0, "num_docks_available": 0,
         "is_installed": 1, "is_renting": 1},
        {"station_id": "d", "num_bikes_available": 9, "num_ebikes_available": 0, "num_docks_available": 6,
         "is_installed": 1, "is_renting": 0}]}}

    def handler(request):
        if status_code != 200:
            return httpx.Response(status_code)
        return httpx.Response(200, json={"/gbfs.json": discovery, "/status.json": status,
                                         "/info.json": info}[request.url.path])
    return LiveFeed("http://feeds.test/gbfs.json", client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_ping_health_and_dashboard(client):
    assert client.get("/ping").text == "ok"
    assert client.get("/health").json() == {"status": "ok", "database": "up"}
    page = client.get("/")
    assert page.status_code == 200 and "Divvy" in page.text


def test_stations_from_database_exclude_non_stations(client):
    body = client.get("/api/stations/current", params={"source": "db"}).json()
    assert body["source"] == "db" and body["fallback"] is False
    assert body["count"] == 3
    assert body["summary"] == {"empty": 1, "low": 0, "ok": 2, "offline": 0}
    everything = client.get("/api/stations/current", params={"source": "db", "real_only": "false"}).json()
    assert everything["count"] == 5
    only_empty = client.get("/api/stations/current", params={"source": "db", "state": "empty"}).json()
    assert [s["station_id"] for s in only_empty["stations"]] == ["S1"]


def test_live_feed_classifies_stations(client):
    client.app.state.live = _live_feed()
    body = client.get("/api/stations/current").json()
    assert body["source"] == "gbfs" and body["fallback"] is False
    states = {s["station_id"]: s["state"] for s in body["stations"]}
    assert states == {"a": "empty", "b": "low", "d": "offline"}      # public rack "c" is excluded
    assert body["as_of"].startswith("2026-")


def test_live_feed_failure_falls_back_to_database(client):
    client.app.state.live = _live_feed(status_code=500)
    body = client.get("/api/stations/current").json()
    assert body["source"] == "db" and body["fallback"] is True and body["count"] == 3


def test_empty_rate(client):
    rows = client.get("/api/metrics/empty-rate", params={"min_snapshots": 1}).json()["rows"]
    assert [r["station_name"] for r in rows][:2] == ["Clark St & Lake St", "State St & Madison St"]
    assert float(rows[0]["empty_rate"]) == 1.0 and float(rows[1]["empty_rate"]) == 0.2
    names = {r["station_name"] for r in rows}
    assert not any("Rack" in n or "Corral" in n for n in names)
    raw = client.get("/api/metrics/empty-rate", params={"min_snapshots": 1, "real_only": "false"}).json()["rows"]
    assert any("Public Rack" in r["station_name"] for r in raw)


def test_empty_rate_respects_window_anchored_to_newest_snapshot(client):
    rows = client.get("/api/metrics/empty-rate", params={"min_snapshots": 1, "hours": 1}).json()["rows"]
    assert rows and rows[0]["snapshots"] == 5      # all five snapshots fit inside one hour


def test_low_bike(client):
    body = client.get("/api/metrics/low-bike", params={"min_snapshots": 1, "threshold": 3}).json()
    by_name = {r["station_name"]: float(r["low_bike_rate"]) for r in body["rows"]}
    assert by_name["Clark St & Lake St"] == 1.0
    assert by_name["State St & Madison St"] == 0.4
    assert by_name["Navy Pier"] == 0.0


def test_net_flow(client):
    losing = client.get("/api/metrics/net-flow", params={"direction": "losing"}).json()["rows"]
    gaining = client.get("/api/metrics/net-flow", params={"direction": "gaining"}).json()["rows"]
    assert all(r["net_flow"] <= 0 for r in losing[:1])
    assert gaining[0]["station_name"] == "State St & Madison St" and gaining[0]["net_flow"] == 5


def test_weather_impact(client):
    temp = client.get("/api/metrics/weather-impact").json()["rows"]
    assert [r["bucket"] for r in temp] == sorted(r["bucket"] for r in temp)
    assert sum(r["hours_observed"] for r in temp) >= 3
    precip = client.get("/api/metrics/weather-impact", params={"group_by": "precipitation"}).json()["rows"]
    assert [r["bucket"] for r in precip] == ["dry", "light rain", "heavy rain"]


def test_flows_standin_until_graph_is_connected(client):
    body = client.get("/api/flows", params={"limit": 3}).json()
    assert body["backend"] == "postgres-standin"
    assert body["flows"][0]["from_station"] == "Clark St & Lake St" and body["flows"][0]["trips"] == 3
    one = client.get("/api/flows", params={"station_id": "S3"}).json()["flows"]
    assert {f["from_station_id"] for f in one} == {"S3"}


def test_quality(client):
    body = client.get("/api/quality").json()
    assert body["trips"]["trip_rows"] == 10
    assert body["trips"]["rides_under_60s"] == 1
    assert float(body["trips"]["pct_missing_start_station"]) == 10.0
    assert body["snapshots"]["stations"] == 5 and body["snapshots"]["latest_snapshot"].startswith("2026-11-05")


def test_prometheus_metrics_and_request_id(client):
    reply = client.get("/api/quality")
    assert reply.headers["X-Request-ID"]
    text = client.get("/metrics").text
    assert 'http_requests_total{method="GET",path="/api/quality",status="200"}' in text


def test_validation_rejects_bad_parameters(client):
    assert client.get("/api/metrics/empty-rate", params={"limit": 0}).status_code == 422
    assert client.get("/api/metrics/net-flow", params={"direction": "sideways"}).status_code == 422


def test_connections_are_read_only(client):
    with pytest.raises(Exception) as err:
        db.fetch_all("INSERT INTO bike_type (bike_type_name) VALUES ('hack')")
    assert "read-only" in str(err.value)
