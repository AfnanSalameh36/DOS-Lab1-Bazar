import requests

BOOK = {"title": "RPCs for Noobs", "quantity": 5, "price": 50}


class FakeResponse:
    """Minimal stand-in for a requests.Response."""

    def __init__(self, status_code, data=None):
        self.status_code = status_code
        self._data = data

    def json(self):
        return self._data


def fake_backend(monkeypatch, frontend_app, response):
    """Replace requests.request; return the list of URLs that were called."""
    urls = []

    def fake_request(method, url, **kwargs):
        urls.append(url)
        return response

    monkeypatch.setattr(frontend_app.requests, "request", fake_request)
    return urls


# ---------- caching ----------

def test_second_info_is_served_from_cache(frontend_app, monkeypatch):
    urls = fake_backend(monkeypatch, frontend_app, FakeResponse(200, BOOK))
    client = frontend_app.app.test_client()

    first = client.get("/info/2")
    second = client.get("/info/2")

    assert first.headers["X-Cache"] == "MISS"
    assert second.headers["X-Cache"] == "HIT"
    assert second.get_json() == BOOK
    assert len(urls) == 1  # the catalog was asked only once


def test_invalidate_removes_item_from_cache(frontend_app, monkeypatch):
    urls = fake_backend(monkeypatch, frontend_app, FakeResponse(200, BOOK))
    client = frontend_app.app.test_client()

    client.get("/info/2")
    resp = client.post("/invalidate/2")
    after = client.get("/info/2")

    assert resp.status_code == 200
    assert after.headers["X-Cache"] == "MISS"
    assert len(urls) == 2  # the catalog was asked again


def test_invalidate_only_affects_that_item(frontend_app, monkeypatch):
    fake_backend(monkeypatch, frontend_app, FakeResponse(200, BOOK))
    client = frontend_app.app.test_client()

    client.get("/info/1")
    client.get("/info/2")
    client.post("/invalidate/1")

    assert client.get("/info/2").headers["X-Cache"] == "HIT"


def test_errors_are_not_cached(frontend_app, monkeypatch):
    urls = fake_backend(monkeypatch, frontend_app,
                        FakeResponse(404, {"error": "Book not found"}))
    client = frontend_app.app.test_client()

    client.get("/info/99")
    client.get("/info/99")

    assert len(urls) == 2


def test_purchase_is_never_cached(frontend_app, monkeypatch):
    reply = {"status": "success", "message": "bought book RPCs for Noobs"}
    urls = fake_backend(monkeypatch, frontend_app, FakeResponse(200, reply))
    client = frontend_app.app.test_client()

    client.post("/purchase/2")
    client.post("/purchase/2")

    assert len(urls) == 2


def test_cache_disabled(frontend_app, monkeypatch):
    monkeypatch.setattr(frontend_app, "CACHE_ENABLED", False)
    urls = fake_backend(monkeypatch, frontend_app, FakeResponse(200, BOOK))
    client = frontend_app.app.test_client()

    client.get("/info/2")
    client.get("/info/2")

    assert len(urls) == 2


def test_cache_stats(frontend_app, monkeypatch):
    fake_backend(monkeypatch, frontend_app, FakeResponse(200, BOOK))
    client = frontend_app.app.test_client()

    client.get("/info/2")  # miss
    client.get("/info/2")  # hit
    stats = client.get("/cache/stats").get_json()

    assert stats["hits"] == 1
    assert stats["misses"] == 1
    assert stats["size"] == 1


# ---------- LRU and the race condition (on the cache class itself) ----------

def test_lru_evicts_least_recently_used(frontend_app):
    cache = frontend_app.LRUCache(2)
    cache.put(1, "a", cache.version(1))
    cache.put(2, "b", cache.version(2))
    cache.get(1)                          # item 1 is now the most recent
    cache.put(3, "c", cache.version(3))   # evicts item 2

    assert cache.get(2) is None
    assert cache.get(1) == "a"
    assert cache.get(3) == "c"


def test_stale_value_is_not_cached_after_invalidation(frontend_app):
    cache = frontend_app.LRUCache(10)

    version = cache.version(1)   # frontend starts fetching from the catalog
    cache.invalidate(1)          # a write happens meanwhile
    cache.put(1, "old data", version)

    assert cache.get(1) is None  # the stale reply was NOT stored


# ---------- load balancing ----------

def test_round_robin_alternates_replicas(frontend_app, monkeypatch):
    monkeypatch.setattr(frontend_app, "catalog_lb",
                        frontend_app.RoundRobin(["http://a:1", "http://b:1"]))
    urls = fake_backend(monkeypatch, frontend_app, FakeResponse(200, BOOK))
    client = frontend_app.app.test_client()

    client.get("/info/1")
    client.get("/info/2")
    client.get("/info/3")

    assert urls == ["http://a:1/info/1", "http://b:1/info/2",
                    "http://a:1/info/3"]


def test_failover_when_a_replica_is_down(frontend_app, monkeypatch):
    monkeypatch.setattr(frontend_app, "catalog_lb",
                        frontend_app.RoundRobin(["http://a:1", "http://b:1"]))
    urls = []

    def fake_request(method, url, **kwargs):
        urls.append(url)
        if url.startswith("http://a:1"):
            raise requests.ConnectionError("replica a is down")
        return FakeResponse(200, BOOK)

    monkeypatch.setattr(frontend_app.requests, "request", fake_request)

    resp = frontend_app.app.test_client().get("/info/1")

    assert resp.status_code == 200
    assert urls == ["http://a:1/info/1", "http://b:1/info/1"]


def test_timeout_is_not_retried(frontend_app, monkeypatch):
    monkeypatch.setattr(frontend_app, "order_lb",
                        frontend_app.RoundRobin(["http://a:2", "http://b:2"]))
    urls = []

    def slow(method, url, **kwargs):
        urls.append(url)
        raise requests.Timeout("too slow")

    monkeypatch.setattr(frontend_app.requests, "request", slow)

    resp = frontend_app.app.test_client().post("/purchase/1")

    assert resp.status_code == 503
    assert len(urls) == 1  # a purchase must never run twice


def test_all_replicas_down_returns_503(frontend_app, monkeypatch):
    monkeypatch.setattr(frontend_app, "catalog_lb",
                        frontend_app.RoundRobin(["http://a:1", "http://b:1"]))

    def down(method, url, **kwargs):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(frontend_app.requests, "request", down)

    resp = frontend_app.app.test_client().get("/info/1")

    assert resp.status_code == 503