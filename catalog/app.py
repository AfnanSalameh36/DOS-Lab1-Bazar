import os
import math
import requests
import threading

from flask import Flask, jsonify, request

from database import (
    init_db,
    search_books,
    get_book,
    update_book,
    apply_replica_update
)

app = Flask(__name__)


# ==================================================
# Server Configuration
# ==================================================

# Front-end address
FRONTEND_URL = os.environ.get(
    "FRONTEND_URL",
    "http://127.0.0.1:5000"
)

# Catalog replica role: primary or secondary
CATALOG_ROLE = os.environ.get("CATALOG_ROLE", "primary")

# Address of the secondary replica
PEER_URL = os.environ.get("PEER_URL", "")

# Allow only one update at a time
UPDATE_LOCK = threading.Lock()

# Create database and initial books if needed
init_db()


# ==================================================
# Cache Invalidation
# ==================================================

def invalidate_cache(item_id, phase=None):
    try:
        response = requests.post(
            f"{FRONTEND_URL}/invalidate/{item_id}",
            json={"phase": phase},
            timeout=5
        )

        response.raise_for_status()

        print(
            f"Cache invalidated for book {item_id}, phase={phase}",
            flush=True
        )

        return True

    except requests.RequestException as e:
        print(
            f"Cache invalidation failed: {e}",
            flush=True
        )

        return False


# ==================================================
# Replica Synchronization
# ==================================================

def replicate_to_peer(book):

    # Allow standalone catalog testing
    if not PEER_URL:
        return True

    try:
        response = requests.post(
            f"{PEER_URL}/replicate/{book['id']}",
            json={
                "quantity": book["quantity"],
                "price": book["price"]
            },
            timeout=5
        )

        response.raise_for_status()

        print(
            f"Book {book['id']} replicated successfully",
            flush=True
        )

        return True

    except requests.RequestException as e:
        print(
            f"Replication failed: {e}",
            flush=True
        )

        return False


# ==================================================
# Health Check
# ==================================================

@app.get("/health")
def health():
    return jsonify({
        "service": "catalog",
        "role": CATALOG_ROLE,
        "status": "ok"
    }), 200


# ==================================================
# Search Books by Topic
# ==================================================

@app.get("/search/<topic>")
def search(topic):
    return jsonify(search_books(topic.strip()))


# ==================================================
# Get Book Information
# ==================================================

@app.get("/info/<int:item_id>")
def info(item_id):
    book = get_book(item_id)

    if book is None:
        return jsonify({
            "error": "Book not found"
        }), 404

    return jsonify(book)


# ==================================================
# Update Book - Concurrent Request Protection
# ==================================================

@app.post("/update/<int:item_id>")
def update(item_id):

    # Only one update can execute at a time
    with UPDATE_LOCK:
        return update_locked(item_id)


# ==================================================
# Execute Book Update
# ==================================================

def update_locked(item_id):

    # Only the primary accepts normal update requests
    if CATALOG_ROLE != "primary":
        return jsonify({
            "error": "Updates must be sent to the primary"
        }), 403

    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({
            "error": "JSON object required"
        }), 400

    has_delta = "quantity_delta" in data
    has_price = "price" in data

    if has_delta == has_price or len(data) != 1:
        return jsonify({
            "error": "Send either quantity_delta or price"
        }), 400

    # Validate quantity
    if has_delta:
        delta = data["quantity_delta"]

        if type(delta) is not int:
            return jsonify({
                "error": "quantity_delta must be an integer"
            }), 400

    # Validate price
    else:
        price = data["price"]

        if (type(price) not in (int, float)
                or not math.isfinite(price)
                or price < 0):

            return jsonify({
                "error": "Price must be a non-negative number"
            }), 400

    # Step 1: Begin update and invalidate the cache
    # New frontend lookups must wait
    if not invalidate_cache(item_id, "begin"):
        return jsonify({
            "error": "Cache invalidation failed"
        }), 503

    # Step 2: Update the primary database
    if has_delta:
        status, book = update_book(
            item_id,
            quantity_delta=delta
        )

    else:
        status, book = update_book(
            item_id,
            price=price
        )

    # Step 3: Synchronize the secondary database
    if status == "success":

        if not replicate_to_peer(book):
            return jsonify({
                "error": "Replication failed; replicas may be inconsistent"
            }), 503

    # Step 4: End update and allow frontend reads again
    if not invalidate_cache(item_id, "end"):
        return jsonify({
            "error": "Could not finish cache invalidation"
        }), 503

    # Handle database errors
    if status == "not_found":
        return jsonify({
            "error": "Book not found"
        }), 404

    if status == "insufficient_stock":
        return jsonify({
            "error": "Insufficient stock"
        }), 409

    # Update and synchronization completed successfully
    return jsonify(book), 200


# ==================================================
# Receive Replicated Data - Secondary Only
# ==================================================

@app.post("/replicate/<int:item_id>")
def replicate(item_id):

    # Only the secondary receives replication requests
    if CATALOG_ROLE != "secondary":
        return jsonify({
            "error": "Only secondary can receive replication"
        }), 403

    data = request.get_json(silent=True)

    if not isinstance(data, dict):
        return jsonify({
            "error": "Invalid JSON"
        }), 400

    quantity = data.get("quantity")
    price = data.get("price")

    # Validate the received quantity
    if type(quantity) is not int or quantity < 0:
        return jsonify({
            "error": "Invalid quantity"
        }), 400

    # Validate the received price
    if (type(price) not in (int, float)
            or not math.isfinite(price)
            or price < 0):

        return jsonify({
            "error": "Invalid price"
        }), 400

    # Apply the final values to the secondary database
    if not apply_replica_update(item_id, quantity, price):
        return jsonify({
            "error": "Book not found"
        }), 404

    print(
        f"Replicated book {item_id}: quantity={quantity}, price={price}",
        flush=True
    )

    return jsonify({
        "status": "replicated"
    }), 200


# ==================================================
# Start Catalog Server
# ==================================================

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5001"))

    app.run(
        host="0.0.0.0",
        port=port,
        debug=False
    )