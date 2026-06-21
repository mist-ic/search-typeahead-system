"""
Ingest Wikipedia pageview data into the Search Typeahead database.

Downloads hourly pageview dump files from the Wikimedia Foundation,
filters for English Wikipedia pages, aggregates view counts, and
inserts the top N titles into the queries table. Hourly breakdowns
are stored in the search_events table for the trending engine.

Usage:
    python scripts/ingest_data.py
    python scripts/ingest_data.py --hours 3 --top 5000
"""

import argparse
import gzip
import io
import os
import sys
from collections import defaultdict
from datetime import datetime, timedelta

import requests

# ---------------------------------------------------------------------------
# Ensure the project root is on sys.path so backend imports work when the
# script is executed directly.
# ---------------------------------------------------------------------------
_PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _PROJECT_ROOT not in sys.path:
    sys.path.insert(0, _PROJECT_ROOT)

from backend.database import init_db, insert_bulk_queries, insert_search_events  # noqa: E402

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
_BASE_URL = "https://dumps.wikimedia.org/other/pageviews/"


def _build_file_url(dt: datetime) -> str:
    """Build the full URL for a single hourly pageview dump file.

    The filename pattern used by the Wikimedia dumps is:
        pageviews-YYYYMMDD-HH0000.gz

    Args:
        dt: A datetime representing the target hour.

    Returns:
        The complete URL string.
    """
    date_part = dt.strftime("%Y/%Y-%m")
    filename = f"pageviews-{dt.strftime('%Y%m%d')}-{dt.strftime('%H')}0000.gz"
    return f"{_BASE_URL}{date_part}/{filename}"


def _download_and_parse(url: str) -> dict[str, int]:
    """Download a gzipped pageview file and return per-title view counts.

    Only rows for English Wikipedia (domain code ``en``) are kept.
    Namespace pages (titles containing ``:``) are excluded.  Titles are
    lowercased and underscores are replaced with spaces.

    Args:
        url: URL of the gzipped dump file.

    Returns:
        A dict mapping cleaned title to view count for that hour.
    """
    response = requests.get(url, timeout=120, stream=True)
    response.raise_for_status()

    counts: dict[str, int] = {}
    raw_bytes = response.content
    text = gzip.decompress(raw_bytes).decode("utf-8", errors="replace")

    for line in text.splitlines():
        parts = line.split(" ")
        if len(parts) < 3:
            continue

        domain_code = parts[0]
        if domain_code != "en":
            continue

        title = parts[1]

        # Skip namespace pages (e.g. Special:, Talk:, User:)
        if ":" in title:
            continue

        try:
            view_count = int(parts[2])
        except ValueError:
            continue

        # Normalise: underscores to spaces, then lowercase
        clean_title = title.replace("_", " ").lower()
        counts[clean_title] = counts.get(clean_title, 0) + view_count

    return counts


def _aggregate(
    hourly_data: list[tuple[datetime, dict[str, int]]],
    top_n: int,
) -> tuple[list[tuple[str, int]], list[tuple[str, int, str]]]:
    """Aggregate hourly data into total counts and per-hour event rows.

    Args:
        hourly_data: A list of (hour_datetime, {title: count}) pairs.
        top_n: Number of top titles to keep by total view count.

    Returns:
        A tuple of (query_rows, event_rows) where:
        - query_rows is a list of (title, total_count) tuples.
        - event_rows is a list of (title, count, hour_iso) tuples.
    """
    totals: dict[str, int] = defaultdict(int)

    for _, hour_counts in hourly_data:
        for title, count in hour_counts.items():
            totals[title] += count

    # Sort descending by count and keep the top N
    sorted_titles = sorted(totals.items(), key=lambda x: x[1], reverse=True)
    top_titles = sorted_titles[:top_n]
    top_set = {title for title, _ in top_titles}

    # Build query rows
    query_rows: list[tuple[str, int]] = top_titles

    # Build event rows - only for titles that made the cut
    event_rows: list[tuple[str, int, str]] = []
    for hour_dt, hour_counts in hourly_data:
        hour_iso = hour_dt.isoformat()
        for title, count in hour_counts.items():
            if title in top_set:
                event_rows.append((title, count, hour_iso))

    return query_rows, event_rows


def _print_stats(
    total_processed: int,
    query_rows: list[tuple[str, int]],
) -> None:
    """Print summary statistics about the ingested data.

    Args:
        total_processed: Total number of unique titles seen before filtering.
        query_rows: The final list of (title, count) tuples kept.
    """
    counts = [c for _, c in query_rows]
    if not counts:
        print("No data ingested.")
        return

    print("\n--- Ingestion Statistics ---")
    print(f"Total unique titles processed : {total_processed:,}")
    print(f"Unique titles kept            : {len(counts):,}")
    print(f"Max view count                : {max(counts):,}")
    print(f"Min view count (of kept)      : {min(counts):,}")
    print(f"Mean view count               : {sum(counts) / len(counts):,.1f}")

    # Simple distribution buckets
    buckets = [10, 100, 1_000, 10_000, 100_000]
    print("\nCount distribution:")
    prev = 0
    for b in buckets:
        n = sum(1 for c in counts if prev < c <= b)
        print(f"  ({prev:>7,}, {b:>7,}] : {n:,}")
        prev = b
    above = sum(1 for c in counts if c > buckets[-1])
    print(f"  > {buckets[-1]:>7,}       : {above:,}")


def main() -> None:
    """Download, parse, and ingest Wikipedia pageview data."""
    parser = argparse.ArgumentParser(
        description="Ingest Wikipedia pageview data into the typeahead database.",
    )
    parser.add_argument(
        "--hours",
        type=int,
        default=24,
        help="Number of hourly files to download (default: 24).",
    )
    parser.add_argument(
        "--top",
        type=int,
        default=200_000,
        help="Number of top titles to keep (default: 200000).",
    )
    args = parser.parse_args()

    # Use yesterday to make sure the dump files exist
    yesterday = datetime.utcnow().date() - timedelta(days=1)
    print(f"Target date: {yesterday.isoformat()}")
    print(f"Hours to download: {args.hours}")
    print(f"Top titles to keep: {args.top:,}")
    print()

    hourly_data: list[tuple[datetime, dict[str, int]]] = []
    all_unique_titles: set[str] = set()

    for hour in range(args.hours):
        dt = datetime(yesterday.year, yesterday.month, yesterday.day, hour)
        url = _build_file_url(dt)
        print(f"[{hour + 1:2d}/{args.hours}] Downloading {url} ... ", end="", flush=True)

        try:
            counts = _download_and_parse(url)
            hourly_data.append((dt, counts))
            all_unique_titles.update(counts.keys())
            print(f"OK - {len(counts):,} titles")
        except requests.RequestException as exc:
            print(f"FAILED - {exc}")
            continue

    if not hourly_data:
        print("\nNo data downloaded. Exiting.")
        sys.exit(1)

    print(f"\nAggregating across {len(hourly_data)} hours ...")
    query_rows, event_rows = _aggregate(hourly_data, args.top)

    print("Initialising database ...")
    conn = init_db()

    print(f"Inserting {len(query_rows):,} query rows ...")
    insert_bulk_queries(conn, query_rows)

    print(f"Inserting {len(event_rows):,} search event rows ...")
    # Insert in batches of 10,000 to avoid SQLite variable limits
    batch_size = 10_000
    for i in range(0, len(event_rows), batch_size):
        insert_search_events(conn, event_rows[i : i + batch_size])

    conn.close()

    _print_stats(len(all_unique_titles), query_rows)
    print("\nDone.")


if __name__ == "__main__":
    main()
