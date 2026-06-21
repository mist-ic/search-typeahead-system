"""
SQLite database layer for the Search Typeahead System.

Handles connection management, schema creation, and all read/write
operations for the queries and search_events tables.
"""

import os
import sqlite3
from datetime import datetime, timedelta

from backend.config import DATABASE_PATH


# ---- Schema DDL ----

_CREATE_TABLES = """
CREATE TABLE IF NOT EXISTS queries (
    query TEXT PRIMARY KEY,
    count INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS search_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    query TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 1,
    hour TIMESTAMP NOT NULL
);
"""

_CREATE_INDEXES = """
CREATE INDEX IF NOT EXISTS idx_queries_count ON queries(count DESC);
CREATE INDEX IF NOT EXISTS idx_events_query ON search_events(query);
CREATE INDEX IF NOT EXISTS idx_events_hour ON search_events(hour);
"""

_PRAGMAS = [
    "PRAGMA journal_mode = WAL;",
    "PRAGMA synchronous = NORMAL;",
    "PRAGMA busy_timeout = 5000;",
    "PRAGMA cache_size = -64000;",
]


def _apply_pragmas(conn: sqlite3.Connection) -> None:
    """Apply performance-oriented pragmas to the given connection."""
    for pragma in _PRAGMAS:
        conn.execute(pragma)


def init_db() -> sqlite3.Connection:
    """Initialise the database, creating the data directory and schema if needed.

    Returns:
        A ready-to-use sqlite3.Connection with WAL mode and performance
        pragmas already applied.
    """
    db_dir = os.path.dirname(DATABASE_PATH)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)

    conn = sqlite3.connect(DATABASE_PATH)
    _apply_pragmas(conn)

    conn.executescript(_CREATE_TABLES)
    conn.executescript(_CREATE_INDEXES)
    conn.commit()

    return conn


def get_connection() -> sqlite3.Connection:
    """Open a new database connection with performance pragmas set.

    Returns:
        A sqlite3.Connection ready for use.
    """
    conn = sqlite3.connect(DATABASE_PATH)
    _apply_pragmas(conn)
    return conn


def load_all_queries(conn: sqlite3.Connection) -> list[tuple[str, int]]:
    """Return every (query, count) pair stored in the queries table.

    Args:
        conn: An open database connection.

    Returns:
        A list of (query_text, count) tuples.
    """
    cursor = conn.execute("SELECT query, count FROM queries")
    return cursor.fetchall()


def batch_update_counts(conn: sqlite3.Connection, updates: dict[str, int]) -> None:
    """Atomically apply a batch of count deltas to the queries table.

    For each entry the function tries an UPDATE first. If no row is
    affected it falls back to an INSERT with the delta as the initial
    count. The entire batch runs inside a single transaction.

    Args:
        conn: An open database connection.
        updates: Mapping of query text to the delta to add.
    """
    cursor = conn.cursor()
    try:
        cursor.execute("BEGIN")
        for query, delta in updates.items():
            cursor.execute(
                "UPDATE queries SET count = count + ? WHERE query = ?",
                (delta, query),
            )
            if cursor.rowcount == 0:
                cursor.execute(
                    "INSERT INTO queries (query, count) VALUES (?, ?)",
                    (query, delta),
                )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def insert_bulk_queries(
    conn: sqlite3.Connection,
    rows: list[tuple[str, int]],
) -> None:
    """Bulk-load query rows, replacing any existing entries.

    Intended for initial dataset ingestion where we want to overwrite
    previous data.

    Args:
        conn: An open database connection.
        rows: A list of (query_text, count) tuples.
    """
    conn.executemany(
        "INSERT OR REPLACE INTO queries (query, count) VALUES (?, ?)",
        rows,
    )
    conn.commit()


def insert_search_events(
    conn: sqlite3.Connection,
    rows: list[tuple[str, int, str]],
) -> None:
    """Bulk-insert hourly search event rows.

    Args:
        conn: An open database connection.
        rows: A list of (query_text, count, hour_timestamp) tuples.
    """
    conn.executemany(
        "INSERT INTO search_events (query, count, hour) VALUES (?, ?, ?)",
        rows,
    )
    conn.commit()


def get_recent_events(
    conn: sqlite3.Connection,
    since_hours: int = 24,
) -> list[tuple[str, int, str]]:
    """Retrieve search events recorded within the last N hours.

    Args:
        conn: An open database connection.
        since_hours: How many hours back to look (default 24).

    Returns:
        A list of (query_text, count, hour_timestamp) tuples.
    """
    cutoff = (datetime.utcnow() - timedelta(hours=since_hours)).isoformat()
    cursor = conn.execute(
        "SELECT query, count, hour FROM search_events WHERE hour >= ?",
        (cutoff,),
    )
    return cursor.fetchall()
