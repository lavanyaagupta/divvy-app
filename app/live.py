"""Live station availability straight from Divvy's GBFS feed, with short caches."""
import logging
from datetime import datetime, timezone

import httpx

from .cache import TTLCache

log = logging.getLogger("app.live")


class LiveFeedError(Exception):
    pass


class LiveFeed:
    def __init__(self, discovery_url: str, client: httpx.Client | None = None):
        self.discovery_url = discovery_url
        self.client = client or httpx.Client(timeout=5.0, headers={"User-Agent": "divvy-course-project/0.1"})
        self.cache = TTLCache()

    def _json(self, url):
        try:
            response = self.client.get(url)
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise LiveFeedError(f"{url}: {exc}") from exc

    def _feed_urls(self):
        def load():
            data = self._json(self.discovery_url)["data"]
            if "en" in data:
                feeds = data["en"]["feeds"]
            elif "feeds" in data:                  # GBFS v3 layout
                feeds = data["feeds"]
            else:
                feeds = next(iter(data.values()))["feeds"]
            return {f["name"]: f["url"] for f in feeds}
        urls, _ = self.cache.get_or_set("urls", 3600, load)
        return urls

    def snapshot(self):
        """Return (as_of, rows). Raises LiveFeedError on any network or format problem."""
        try:
            urls = self._feed_urls()
            status, _ = self.cache.get_or_set("status", 60, lambda: self._json(urls["station_status"]))
            info, _ = self.cache.get_or_set("info", 3600, lambda: self._json(urls["station_information"]))
            info_by_id = {s["station_id"]: s for s in info["data"]["stations"]}
            as_of = datetime.fromtimestamp(status["last_updated"], tz=timezone.utc)
            rows = []
            for st in status["data"]["stations"]:
                meta = info_by_id.get(st["station_id"], {})
                rows.append({
                    "station_id": st["station_id"],
                    "name": meta.get("name"),
                    "lat": meta.get("lat"),
                    "lon": meta.get("lon"),
                    "capacity": meta.get("capacity"),
                    "bikes_available": st.get("num_bikes_available"),
                    "ebikes_available": st.get("num_ebikes_available"),
                    "docks_available": st.get("num_docks_available"),
                    "is_installed": bool(st.get("is_installed", True)),
                    "is_renting": bool(st.get("is_renting", True)),
                })
            return as_of, rows
        except (KeyError, TypeError, StopIteration) as exc:
            raise LiveFeedError(f"unexpected feed format: {exc!r}") from exc
