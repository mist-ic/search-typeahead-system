"""Tests for the batch writer module."""

import asyncio
import sqlite3
from unittest.mock import MagicMock, patch

import pytest

from backend.batch_writer import BatchWriter
from backend import database


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_db() -> sqlite3.Connection:
    """Create an in-memory SQLite database with the required schema."""
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS queries ("
        "    query TEXT PRIMARY KEY,"
        "    count INTEGER NOT NULL DEFAULT 0,"
        "    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP"
        ")"
    )
    conn.commit()
    return conn


def _make_writer(
    db_conn: sqlite3.Connection | None = None,
    trie=None,
    cache=None,
    trending_engine=None,
    flush_interval: int = 60,
    flush_threshold: int = 50,
) -> BatchWriter:
    """Create a BatchWriter with sensible test defaults."""
    if db_conn is None:
        db_conn = _make_db()
    return BatchWriter(
        db_conn=db_conn,
        trie=trie,
        cache=cache,
        trending_engine=trending_engine,
        flush_interval=flush_interval,
        flush_threshold=flush_threshold,
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestBatchWriterBuffer:
    """Tests for buffering and aggregation behaviour."""

    def test_add_aggregates_queries(self):
        """Adding the same query multiple times aggregates in the buffer."""
        writer = _make_writer()

        async def _run():
            for _ in range(5):
                await writer.add("python")
            return writer.buffer["python"]

        count = asyncio.run(_run())
        assert count == 5

    def test_add_tracks_total_search_events(self):
        """Each add() call increments total_search_events."""
        writer = _make_writer()

        async def _run():
            await writer.add("python")
            await writer.add("java")
            await writer.add("python")
            return writer.total_search_events

        total = asyncio.run(_run())
        assert total == 3

    def test_multiple_queries_tracked_separately(self):
        """Different queries are tracked as separate buffer entries."""
        writer = _make_writer()

        async def _run():
            await writer.add("python")
            await writer.add("python")
            await writer.add("java")
            return dict(writer.buffer)

        buf = asyncio.run(_run())
        assert buf == {"python": 2, "java": 1}


class TestBatchWriterFlush:
    """Tests for flushing the buffer to the database."""

    def test_flush_empties_buffer(self):
        """After flush, the buffer should be empty."""
        writer = _make_writer()

        async def _run():
            await writer.add("python")
            await writer.add("java")
            await writer.flush()
            return len(writer.buffer)

        remaining = asyncio.run(_run())
        assert remaining == 0

    def test_flush_writes_to_database(self):
        """Flushed counts should be reflected in the database."""
        db = _make_db()
        writer = _make_writer(db_conn=db)

        async def _run():
            await writer.add("python")
            await writer.add("python")
            await writer.add("java")
            await writer.flush()

        asyncio.run(_run())

        rows = db.execute(
            "SELECT query, count FROM queries ORDER BY query"
        ).fetchall()
        assert ("java", 1) in rows
        assert ("python", 2) in rows

    def test_flush_updates_stats_correctly(self):
        """After flushing, writes_saved = total_events - total_db_writes."""
        writer = _make_writer()

        async def _run():
            # 5 events for "python", 3 for "java" -> 8 events, 2 unique
            for _ in range(5):
                await writer.add("python")
            for _ in range(3):
                await writer.add("java")
            await writer.flush()
            return writer.get_stats()

        stats = asyncio.run(_run())
        assert stats["total_search_events"] == 8
        assert stats["total_db_writes"] == 2
        assert stats["writes_saved"] == 6
        assert stats["flush_count"] == 1
        assert stats["buffer_size"] == 0

    def test_flush_returns_summary(self):
        """flush() returns a summary dict with the right keys."""
        writer = _make_writer()

        async def _run():
            await writer.add("python")
            await writer.add("python")
            await writer.add("java")
            return await writer.flush()

        result = asyncio.run(_run())
        assert result["unique_queries"] == 2
        assert result["total_events"] == 3
        assert result["db_writes"] == 2

    def test_empty_flush_is_noop(self):
        """Flushing an empty buffer returns an empty dict and does nothing."""
        writer = _make_writer()

        async def _run():
            result = await writer.flush()
            return result, writer.get_stats()

        result, stats = asyncio.run(_run())
        assert result == {}
        assert stats["flush_count"] == 0
        assert stats["total_db_writes"] == 0


class TestBatchWriterThreshold:
    """Tests for threshold-triggered flushing."""

    def test_threshold_triggers_flush(self):
        """When buffer reaches threshold, flush is triggered automatically."""
        writer = _make_writer(flush_threshold=3)

        async def _run():
            # Adding 3 different queries should trigger a flush
            await writer.add("python")
            await writer.add("java")
            await writer.add("rust")
            return writer.get_stats()

        stats = asyncio.run(_run())
        # The threshold flush should have emptied the buffer
        assert stats["buffer_size"] == 0
        assert stats["flush_count"] >= 1
        assert stats["total_db_writes"] == 3

    def test_below_threshold_no_flush(self):
        """When buffer is below threshold, no automatic flush happens."""
        writer = _make_writer(flush_threshold=5)

        async def _run():
            await writer.add("python")
            await writer.add("java")
            return writer.get_stats()

        stats = asyncio.run(_run())
        assert stats["buffer_size"] == 2
        assert stats["flush_count"] == 0


class TestBatchWriterTrieIntegration:
    """Tests for trie updates during flush."""

    def test_flush_updates_trie(self):
        """Flushing should call update_count and rebuild_top_k_for_path on the trie."""
        mock_trie = MagicMock()
        writer = _make_writer(trie=mock_trie)

        async def _run():
            await writer.add("python")
            await writer.add("python")
            await writer.flush()

        asyncio.run(_run())

        mock_trie.update_count.assert_called_once_with("python", 2)
        mock_trie.rebuild_top_k_for_path.assert_called_once_with("python")

    def test_flush_without_trie_succeeds(self):
        """Flush works even when trie is None."""
        writer = _make_writer(trie=None)

        async def _run():
            await writer.add("test")
            result = await writer.flush()
            return result

        result = asyncio.run(_run())
        assert result["unique_queries"] == 1


class TestBatchWriterCacheInvalidation:
    """Tests for cache invalidation during flush."""

    def test_flush_invalidates_cache(self):
        """Flushing should call cache.invalidate for each flushed query."""
        mock_cache = MagicMock()
        writer = _make_writer(cache=mock_cache)

        async def _run():
            await writer.add("python")
            await writer.add("java")
            await writer.flush()

        asyncio.run(_run())

        assert mock_cache.invalidate_for_query.call_count == 2
        mock_cache.invalidate_for_query.assert_any_call("python")
        mock_cache.invalidate_for_query.assert_any_call("java")

    def test_flush_without_cache_succeeds(self):
        """Flush works even when cache is None."""
        writer = _make_writer(cache=None)

        async def _run():
            await writer.add("test")
            result = await writer.flush()
            return result

        result = asyncio.run(_run())
        assert result["unique_queries"] == 1


class TestBatchWriterTrendingIntegration:
    """Tests for trending engine recording during add()."""

    def test_add_records_in_trending_engine(self):
        """add() should call trending_engine.record_search immediately."""
        mock_trending = MagicMock()
        writer = _make_writer(trending_engine=mock_trending)

        async def _run():
            await writer.add("python")

        asyncio.run(_run())

        mock_trending.record_search.assert_called_once_with("python")

    def test_add_without_trending_engine_succeeds(self):
        """add() works even when trending_engine is None."""
        writer = _make_writer(trending_engine=None)

        async def _run():
            await writer.add("test")
            return writer.total_search_events

        total = asyncio.run(_run())
        assert total == 1


class TestBatchWriterLifecycle:
    """Tests for start/stop lifecycle."""

    def test_stop_performs_final_flush(self):
        """stop() should flush any remaining buffer contents."""
        writer = _make_writer()

        async def _run():
            await writer.start()
            await writer.add("python")
            await writer.add("python")
            await writer.stop()
            return writer.get_stats()

        stats = asyncio.run(_run())
        assert stats["buffer_size"] == 0
        assert stats["flush_count"] >= 1
