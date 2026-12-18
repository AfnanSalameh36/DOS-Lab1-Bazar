import os
import threading
from collections import OrderedDict
from urllib.parse import quote

import requests
from flask import Flask, jsonify, request

app = Flask(__name__)


def parse_urls(value):
    """Turn 'http://a:1,http://b:1' into ['http://a:1', 'http://b:1']."""
    return [u.strip().rstrip("/") for u in value.split(",") if u.strip()]


# Replica lists. A single URL still works (Lab 1 style).
CATALOG_URLS = parse_urls(os.environ.get(
    "CATALOG_URLS", os.environ.get("CATALOG_URL", "http://127.0.0.1:5001")))
ORDER_URLS = parse_urls(os.environ.get(
    "ORDER_URLS", os.environ.get("ORDER_URL", "http://127.0.0.1:5002")))

# CACHE_ENABLED=false lets us measure the system without caching
CACHE_ENABLED = os.environ.get("CACHE_ENABLED", "true").lower() == "true"
CACHE_SIZE = int(os.environ.get("CACHE_SIZE", "100"))


class RoundRobin:
    """Pick the replicas one after another (thread-safe)."""

    def __init__(self, urls):
        self.urls = urls
        self._next = 0
        self._lock = threading.Lock()

    def pick(self):
        with self._lock:
            url = self.urls[self._next % len(self.urls)]
            self._next += 1
        return url


class LRUCache:
    """In-memory cache that evicts the least recently used item."""

    def __init__(self, capacity):
        self.capacity = capacity
        self._data = OrderedDict()
        self._versions = {}   # bumped on every invalidation of a key
        self._lock = threading.Lock()
        self._condition = threading.Condition(self._lock)
        self._updating = set()
        self.hits = 0
        self.misses = 0

    def get(self, key):
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
                self.hits += 1
                return self._data[key]
            self.misses += 1
            return None

    def version(self, key):
        with self._lock:
            return self._versions.get(key, 0)

    def put(self, key, value, version):
        """Store the value only if the key was NOT invalidated meanwhile."""
        with self._lock:
            if self._versions.get(key, 0) != version:
                return  # a write happened while we were fetching: stale
            self._data[key] = value
            self._data.move_to_end(key)
            while len(self._data) > self.capacity:
                self._data.popitem(last=False)

    def invalidate(self, key, phase=None):
           with self._condition:

             if phase == "begin":
                self._updating.add(key)

             self._versions[key] = self._versions.get(key, 0) + 1
             self._data.pop(key, None)

             if phase == "end":
                self._updating.discard(key)
                self._condition.notify_all()

    def lookup(self, key, enabled=True):
        with self._condition:

            # Wait until the book update is completed
            ready = self._condition.wait_for(
                lambda: key not in self._updating,
                timeout=5
            )

            if not ready:
                raise TimeoutError("Book update in progress")

            version = self._versions.get(key, 0)

            if enabled:
                if key in self._data:
                    self._data.move_to_end(key)
                    self.hits += 1
                    return self._data[key], version

                self.misses += 1

            return None, version


cache = LRUCache(CACHE_SIZE)
catalog_lb = RoundRobin(CATALOG_URLS)
order_lb = RoundRobin(ORDER_URLS)


def forward(method, path, balancer):
    """Send the request to one replica; return (json_body, status_code)."""
    for _ in range(len(balancer.urls)):
        base = balancer.pick()
        try:
            resp = requests.request(method, f"{base}{path}", timeout=5)
        except requests.ConnectionError:
            continue  # this replica is down: try the next one
        except requests.RequestException:
            # e.g. timeout: the request may have been processed, so we
            # do not retry (a purchase must not run twice)
            return {"error": "Backend service unavailable"}, 503

        try:
            return resp.json(), resp.status_code
        except ValueError:
            return {"error": "Invalid reply from backend"}, 502

    return {"error": "Backend service unavailable"}, 503


def reply(body, status, cache_state=None):
    response = jsonify(body)
    response.status_code = status
    if cache_state:
        response.headers["X-Cache"] = cache_state  # HIT or MISS (for tests)
    return response


@app.get("/health")
def health():
    return jsonify({"service": "frontend", "status": "ok"}), 200


@app.get("/search/<topic>")
def search(topic):
    print(f"search: {topic}", flush=True)
    body, status = forward("GET", f"/search/{quote(topic)}", catalog_lb)
    return reply(body, status)


@app.get("/info/<int:item_id>")
def info(item_id):

    try:
        cached, version = cache.lookup(
            item_id, CACHE_ENABLED
        )

    except TimeoutError:
        return jsonify({
            "error": "Book update in progress"
        }), 503

    if cached is not None:
        print(f"info: {item_id} (cache HIT)", flush=True)
        return reply(cached, 200, "HIT")

    body, status = forward(
        "GET", f"/info/{item_id}", catalog_lb
    )

    print(f"info: {item_id} (cache MISS)", flush=True)

    if CACHE_ENABLED and status == 200:
        cache.put(item_id, body, version)

    return reply(body, status, "MISS")


@app.post("/purchase/<int:item_id>")
def purchase(item_id):
    # Writes are never served from the cache
    print(f"purchase: {item_id}", flush=True)
    body, status = forward("POST", f"/purchase/{item_id}", order_lb)
    return reply(body, status)


@app.post("/invalidate/<int:item_id>")
def invalidate(item_id):

    data = request.get_json(silent=True)

    if data is not None and not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON"}), 400

    phase = data.get("phase") if data else None

    if phase not in (None, "begin", "end"):
        return jsonify({"error": "Invalid phase"}), 400

    cache.invalidate(item_id, phase)

    print(f"invalidate: {item_id}, phase: {phase}",
          flush=True)

    return jsonify({
        "status": "invalidated",
        "id": item_id
    }), 200


@app.get("/cache/stats")
def cache_stats():
    return jsonify({"enabled": CACHE_ENABLED, "size": len(cache._data),
                    "hits": cache.hits, "misses": cache.misses}), 200


if __name__ == "__main__":
    host = os.environ.get("HOST", "0.0.0.0")
    app.run(host=host, port=5000, debug=False)
