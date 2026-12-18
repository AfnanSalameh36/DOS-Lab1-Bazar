import os
import sqlite3
from pathlib import Path


# Database path configuration
DB_PATH = Path(
    os.environ.get(
        "CATALOG_DB_PATH",
        str(Path(__file__).resolve().parent / "catalog.db")
    )
)


# Connect to the local database
def get_connection():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


# Initialize the database and insert the books
def init_db():
    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS books (
                id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                topic TEXT NOT NULL,
                price REAL NOT NULL CHECK(price >= 0),
                quantity INTEGER NOT NULL CHECK(quantity >= 0)
            )
        """)

        books = [
            # Lab 1 books
            (1, "How to get a good grade in DOS in 40 minutes a day",
             "distributed systems", 40, 10),

            (2, "RPCs for Noobs",
             "distributed systems", 50, 5),

            (3, "Xen and the Art of Surviving Undergraduate School",
             "undergraduate school", 30, 8),

            (4, "Cooking for the Impatient Undergrad",
             "undergraduate school", 25, 12),

            # Lab 2 - New books
            (5, "How to finish Project 3 on time",
             "undergraduate school", 35, 10),

            (6, "Why theory classes are so hard.",
             "undergraduate school", 45, 8),

            (7, "Spring in the Pioneer Valley",
             "undergraduate school", 30, 12)
        ]

        conn.executemany("""
            INSERT OR IGNORE INTO books
            (id, title, topic, price, quantity)
            VALUES (?, ?, ?, ?, ?)
        """, books)


# Search for books by topic
def search_books(topic):
    with get_connection() as conn:
        rows = conn.execute("""
            SELECT id, title
            FROM books
            WHERE LOWER(topic) = LOWER(?)
        """, (topic,)).fetchall()

        return [dict(row) for row in rows]


# Get information about a specific book
def get_book(item_id):
    with get_connection() as conn:
        row = conn.execute("""
            SELECT title, quantity, price
            FROM books
            WHERE id = ?
        """, (item_id,)).fetchone()

        return dict(row) if row else None


# Update the book quantity or price on the primary
def update_book(item_id, quantity_delta=None, price=None):
    with get_connection() as conn:

        if quantity_delta is not None:
            cursor = conn.execute("""
                UPDATE books
                SET quantity = quantity + ?
                WHERE id = ?
                AND quantity + ? >= 0
            """, (quantity_delta, item_id, quantity_delta))

        else:
            cursor = conn.execute("""
                UPDATE books
                SET price = ?
                WHERE id = ?
            """, (price, item_id))

        if cursor.rowcount == 0:
            exists = conn.execute(
                "SELECT 1 FROM books WHERE id = ?",
                (item_id,)
            ).fetchone()

            if exists is None:
                return "not_found", None

            return "insufficient_stock", None

        row = conn.execute("""
            SELECT id, title, quantity, price
            FROM books
            WHERE id = ?
        """, (item_id,)).fetchone()

        return "success", dict(row)


# Lab 2 - Apply replicated data to the secondary database
def apply_replica_update(item_id, quantity, price):
    with get_connection() as conn:
        cursor = conn.execute("""
            UPDATE books
            SET quantity = ?, price = ?
            WHERE id = ?
        """, (quantity, price, item_id))

        return cursor.rowcount > 0