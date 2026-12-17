import sqlite3

import requests

BOOK = {"title": "RPCs for Noobs", "quantity": 5, "price": 50}
RECORD = {
    "purchase_id": "abc-123",
    "item_id": 2,
    "book_title": "RPCs for Noobs",
    "purchased_at": "2026-12-13 10:00:00",
}


class FakeResponse:
    """Minimal stand-in for a requests.Response."""

    def __init__(self, status_code, data=None):
        self.status_code = status_code
        self._data = data or {}

    def json(self):
        return self._data


def count_purchases():
    import database
    conn = sqlite3.connect(database.DATABASE_PATH)
    try:
        return conn.execute("SELECT COUNT(*) FROM purchases").fetchone()[0]
    finally:
        conn.close()


def fake_catalog_and_peer(monkeypatch, order_app, peer_down=False):
    """Fake the catalog; record every call that goes to the peer replica."""
    peer_calls = []
    monkeypatch.setattr(order_app.requests, "get",
                        lambda *a, **k: FakeResponse(200, BOOK))

    def fake_post(url, json=None, **kwargs):
        if url.endswith("/replicate"):
            if peer_down:
                raise requests.ConnectionError("peer is down")
            peer_calls.append((url, json))
        return FakeResponse(200, {})

    monkeypatch.setattr(order_app.requests, "post", fake_post)
    return peer_calls


def test_purchase_is_replicated_to_peer(order_app, monkeypatch):
    monkeypatch.setattr(order_app, "PEER_URL", "http://peer:5004")
    peer_calls = fake_catalog_and_peer(monkeypatch, order_app)

    resp = order_app.app.test_client().post("/purchase/2")

    assert resp.status_code == 200
    assert len(peer_calls) == 1
    url, record = peer_calls[0]
    assert url == "http://peer:5004/replicate"
    assert record["item_id"] == 2
    assert record["book_title"] == "RPCs for Noobs"
    assert record["purchase_id"]


def test_no_replication_without_peer(order_app, monkeypatch):
    monkeypatch.setattr(order_app, "PEER_URL", "")
    peer_calls = fake_catalog_and_peer(monkeypatch, order_app)

    resp = order_app.app.test_client().post("/purchase/2")

    assert resp.status_code == 200
    assert peer_calls == []


def test_purchase_succeeds_when_peer_is_down(order_app, monkeypatch):
    monkeypatch.setattr(order_app, "PEER_URL", "http://peer:5004")
    fake_catalog_and_peer(monkeypatch, order_app, peer_down=True)

    resp = order_app.app.test_client().post("/purchase/2")

    assert resp.status_code == 200
    assert count_purchases() == 1  # saved locally anyway


def test_replicate_saves_the_purchase(order_app):
    client = order_app.app.test_client()

    resp = client.post("/replicate", json=RECORD)

    assert resp.status_code == 200
    assert count_purchases() == 1
    saved = client.get("/orders").get_json()
    assert saved == [RECORD]


def test_replicate_is_idempotent(order_app):
    client = order_app.app.test_client()

    client.post("/replicate", json=RECORD)
    client.post("/replicate", json=RECORD)

    assert count_purchases() == 1


def test_replicate_rejects_invalid_data(order_app):
    client = order_app.app.test_client()

    assert client.post("/replicate", json={"item_id": 2}).status_code == 400
    assert client.post("/replicate", data="not json").status_code == 400
    assert count_purchases() == 0


def test_replicate_does_not_call_the_catalog(order_app, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("replicate must not touch the catalog")

    monkeypatch.setattr(order_app.requests, "get", forbidden)
    monkeypatch.setattr(order_app.requests, "post", forbidden)

    resp = order_app.app.test_client().post("/replicate", json=RECORD)

    assert resp.status_code == 200