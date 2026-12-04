import threading
import time


class TTLCache:
    """Tiny thread-safe cache. Good enough for a single-container course project."""

    def __init__(self):
        self._data = {}
        self._lock = threading.Lock()

    def get_or_set(self, key, ttl, fn):
        now = time.monotonic()
        with self._lock:
            hit = self._data.get(key)
            if hit and hit[0] > now:
                return hit[1], True
        value = fn()
        with self._lock:
            self._data[key] = (now + ttl, value)
        return value, False
