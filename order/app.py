import os
import uuid
from datetime import datetime, timezone

import requests
from flask import Flask, jsonify, request
from database import init_db, save_purchase, get_purchases

app = Flask(__name__)

# Catalog PRIMARY address (the order service only talks to the primary)
CATALOG_URL = os.environ.get("CATALOG_URL", "http://127.0.0.1:5001")
# The other order replica (empty = no replication, like Lab 1)
PEER_URL = os.environ.get("PEER_URL", "").rstrip("/")
# Name shown in the logs
REPLICA_ID = os.environ.get("REPLICA_ID", "order")

# Create the purchases table if needed
init_db()


def replicate_to_peer(record):
    """Push a saved purchase to the other order replica."""
    if not PEER_URL:
        return
    try:
        requests.post(f"{PEER_URL}/replicate", json=record, timeout=5)
        print(f"[{REPLICA_ID}] replicated purchase to peer", flush=True)
    except requests.RequestException:
        print(f"[{REPLICA_ID}] WARNING: peer unavailable, "
              "purchase not replicated", flush=True)


@app.get("/health")
def health():
    return jsonify({"service": "order", "status": "ok"}), 200


@app.get("/orders")
def orders():
    """List the purchases saved by this replica."""
    return jsonify(get_purchases()), 200


@app.post("/purchase/<int:item_id>")
def purchase(item_id):
    # Step 1: ask Catalog if the book exists
    try:
        info = requests.get(f"{CATALOG_URL}/info/{item_id}", timeout=5)
    except requests.RequestException:
        return jsonify({"error": "Catalog service unavailable"}), 503

    if info.status_code == 404:
        return jsonify({"error": "Book not found"}), 404
    if info.status_code != 200:
        return jsonify({"error": "Catalog service error"}), 503

    title = info.json()["title"]

    # Step 2: ask Catalog to decrement stock by 1 (atomic on its side)
    try:
        update = requests.post(
            f"{CATALOG_URL}/update/{item_id}",
            json={"quantity_delta": -1},
            timeout=5,
        )
    except requests.RequestException:
        return jsonify({"error": "Catalog service unavailable"}), 503

    if update.status_code == 409:
        return jsonify({"error": "Insufficient stock"}), 409
    if update.status_code == 404:
        return jsonify({"error": "Book not found"}), 404
    if update.status_code != 200:
        return jsonify({"error": "Catalog service error"}), 503

    # Step 3: save the purchase, only after the stock was decremented
    purchase_id = str(uuid.uuid4())
    purchased_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    try:
        save_purchase(item_id, title, purchase_id, purchased_at)
    except Exception:
        # Undo the stock decrement so the books are not lost
        try:
            requests.post(f"{CATALOG_URL}/update/{item_id}",
                          json={"quantity_delta": 1}, timeout=5)
        except requests.RequestException:
            pass
        return jsonify({"error": "Could not record purchase"}), 500

    # Step 4: copy the purchase to the other order replica
    replicate_to_peer({
        "purchase_id": purchase_id,
        "item_id": item_id,
        "book_title": title,
        "purchased_at": purchased_at,
    })

    print(f"[{REPLICA_ID}] bought book {title}", flush=True)
    return jsonify({
        "status": "success",
        "message": f"bought book {title}"
    }), 200


@app.post("/replicate")
def replicate():
    """Internal: receive a purchase that the other replica already saved.
    No catalog call here, the stock was already decremented once."""
    data = request.get_json(silent=True)
    required = ("purchase_id", "item_id", "book_title", "purchased_at")

    if (not isinstance(data, dict)
            or any(key not in data for key in required)
            or type(data["item_id"]) is not int):
        return jsonify({"error": "Invalid replication data"}), 400

    save_purchase(data["item_id"], data["book_title"],
                  data["purchase_id"], data["purchased_at"])
    print(f"[{REPLICA_ID}] received replicated purchase: "
          f"{data['book_title']}", flush=True)
    return jsonify({"status": "replicated"}), 200


if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "5002"))
    app.run(host=host, port=port, debug=True)