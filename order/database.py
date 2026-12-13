import os
import sqlite3
from contextlib import closing
from pathlib import Path

# Each replica must use its own database file (set ORDER_DB_PATH per replica)
DATABASE_PATH = Path(
    os.environ.get("ORDER_DB_PATH",
                   Path(__file__).resolve().parent / "orders.db")
)


def get_connection():
    """Create a connection to the Order database."""
    return sqlite3.connect(DATABASE_PATH, timeout=10)


def init_db():
    """Create the purchases table if it does not exist."""
    with closing(get_connection()) as connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS purchases (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                purchase_id TEXT NOT NULL UNIQUE,
                item_id INTEGER NOT NULL,
                book_title TEXT NOT NULL,
                purchased_at TEXT NOT NULL
            )
        """)
        connection.commit()


def save_purchase(item_id, book_title, purchase_id, purchased_at):
    """Save a purchase. Saving the same purchase_id twice does nothing,
    so replication messages can safely be repeated."""
    with closing(get_connection()) as connection:
        connection.execute(
            """
            INSERT OR IGNORE INTO purchases
            (purchase_id, item_id, book_title, purchased_at)
            VALUES (?, ?, ?, ?)
            """,
            (purchase_id, item_id, book_title, purchased_at)
        )
        connection.commit()


def get_purchases():
    """Return all purchases (used to check that replicas are in sync)."""
    with closing(get_connection()) as connection:
        rows = connection.execute(
            """
            SELECT purchase_id, item_id, book_title, purchased_at
            FROM purchases ORDER BY purchased_at, purchase_id
            """
        ).fetchall()
    return [
        {"purchase_id": r[0], "item_id": r[1],
         "book_title": r[2], "purchased_at": r[3]}
        for r in rows
    ]