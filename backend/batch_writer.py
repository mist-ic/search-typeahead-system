"""
Batch writer for the Search Typeahead System.

Collects search events in an in-memory buffer (a Counter) and flushes them
to the database periodically or when the buffer reaches a size threshold.
This batching strategy reduces the number of individual DB writes and
amortises the cost of trie/cache updates.
"""

import asyncio
import logging
from collections import Counter
from typing import Any, Optional

from backend import database
from backend.config import BATCH_FLUSH_INTERVAL, BATCH_FLUSH_THRESHOLD

logger = logging.getLogger(__name__)


class BatchWriter:
    """Buffer search events and flush them to the database in batches.

    The writer maintains a ``collections.Counter`` that aggregates
    identical queries.  A background asyncio task flushes the buffer
    every ``flush_interval`` seconds, and a forced flush occurs whenever
    the number of unique buffered queries reaches ``flush_threshold``.

    Parameters
    ----------
    db_conn : sqlite3.Connection
        An open database connection used for batch writes.
    trie : Trie or None
        The in-memory trie whose counts are updated on flush.
    cache : DistributedCache or None
        Optional cache layer; entries are invalidated on flush.
    trending_engine : TrendingEngine or None
        Optional trending engine; search events are recorded immediately.
    flush_interval : int
        Seconds between periodic background flushes.
    flush_threshold : int
        Maximum number of unique queries before a forced flush.
    """

    def __init__(
        self,
        db_conn: Any,
        trie: Any,
        cache: Any = None,
        trending_engine: Any = None,
        flush_interval: int = BATCH_FLUSH_INTERVAL,
        flush_threshold: int = BATCH_FLUSH_THRESHOLD,
    ) -> None:
        self.db_conn = db_conn
        self.trie = trie
        self.cache = cache
        self.trending_engine = trending_engine
        self.flush_interval = flush_interval
        self.flush_threshold = flush_threshold

        self.buffer: Counter[str] = Counter()
        self._lock = asyncio.Lock()
        self._flush_task: Optional[asyncio.Task[None]] = None

        # Stats tracking
        self.total_search_events: int = 0
        self.total_db_writes: int = 0
        self.flush_count: int = 0

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def start(self) -> None:
        """Start the periodic flush background task."""
        self._flush_task = asyncio.create_task(self._periodic_flush())
        logger.info(
            "BatchWriter started (interval=%ds, threshold=%d)",
            self.flush_interval,
            self.flush_threshold,
        )

    async def stop(self) -> None:
        """Cancel the background task and perform a final flush."""
        if self._flush_task is not None:
            self._flush_task.cancel()
            try:
                await self._flush_task
            except asyncio.CancelledError:
                pass
            self._flush_task = None

        # Final flush to persist any remaining buffered events
        await self.flush()
        logger.info("BatchWriter stopped after final flush")

    # ------------------------------------------------------------------
    # Event ingestion
    # ------------------------------------------------------------------

    async def add(self, query: str) -> None:
        """Add a search query to the buffer.

        The query is recorded in the trending engine immediately (if
        available). If the number of unique buffered queries reaches the
        flush threshold, a flush is triggered.

        Parameters
        ----------
        query : str
            The search query to buffer.
        """
        self.total_search_events += 1

        # Record in trending engine right away for real-time scoring
        if self.trending_engine is not None:
            self.trending_engine.record_search(query)

        async with self._lock:
            self.buffer[query] += 1

        # Check threshold outside the lock to avoid holding it during flush
        if len(self.buffer) >= self.flush_threshold:
            await self.flush()

    # ------------------------------------------------------------------
    # Flushing
    # ------------------------------------------------------------------

    async def flush(self) -> dict[str, int]:
        """Flush the buffer to the database and update in-memory structures.

        The buffer is swapped atomically under the lock so that new events
        arriving during the DB write go into a fresh Counter.

        Returns
        -------
        dict
            A summary with keys ``unique_queries``, ``total_events``, and
            ``db_writes``.  Returns an empty dict if the buffer was empty.
        """
        # Swap the buffer while holding the lock
        async with self._lock:
            flushed = self.buffer
            self.buffer = Counter()

        if not flushed:
            return {}

        # Persist to the database
        database.batch_update_counts(self.db_conn, dict(flushed))

        # Update the in-memory trie
        if self.trie is not None:
            for query, delta in flushed.items():
                self.trie.update_count(query, delta)
                self.trie.rebuild_top_k_for_path(query)

        # Invalidate cache entries for the flushed queries
        if self.cache is not None:
            for query in flushed:
                self.cache.invalidate_for_query(query)

        # Update stats
        total_events = sum(flushed.values())
        unique_queries = len(flushed)

        self.total_db_writes += unique_queries
        self.flush_count += 1

        stats = {
            "unique_queries": unique_queries,
            "total_events": total_events,
            "db_writes": unique_queries,
        }

        logger.info(
            "Flushed %d unique queries (%d total events) in flush #%d",
            unique_queries,
            total_events,
            self.flush_count,
        )

        return stats

    # ------------------------------------------------------------------
    # Background loop
    # ------------------------------------------------------------------

    async def _periodic_flush(self) -> None:
        """Background loop that flushes the buffer at regular intervals.

        Runs until cancelled. The CancelledError is caught so the task
        exits cleanly without propagating the exception.
        """
        try:
            while True:
                await asyncio.sleep(self.flush_interval)
                await self.flush()
        except asyncio.CancelledError:
            logger.debug("Periodic flush task cancelled")

    # ------------------------------------------------------------------
    # Stats
    # ------------------------------------------------------------------

    def get_stats(self) -> dict[str, int]:
        """Return current batch writer statistics.

        Returns
        -------
        dict
            Keys: ``total_search_events``, ``total_db_writes``,
            ``writes_saved``, ``flush_count``, ``buffer_size``.
        """
        return {
            "total_search_events": self.total_search_events,
            "total_db_writes": self.total_db_writes,
            "writes_saved": self.total_search_events - self.total_db_writes,
            "flush_count": self.flush_count,
            "buffer_size": len(self.buffer),
        }
