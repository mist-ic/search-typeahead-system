"""
Metrics collection for latency tracking and performance reporting.

Tracks request latencies in a sliding window and computes percentiles
(p50, p95, p99) on demand. Also tracks cache hits/misses and batch
writer statistics.
"""

import time
from collections import deque

from backend.config import METRICS_WINDOW_SIZE


class LatencyTracker:
    """
    Tracks latency samples in a fixed-size sliding window and computes
    percentiles without any external dependencies.
    """

    def __init__(self, window_size: int = METRICS_WINDOW_SIZE):
        self.samples: deque[float] = deque(maxlen=window_size)
        self._sorted_cache: list[float] | None = None
        self._dirty = True

    def record(self, duration_ms: float) -> None:
        """Record a latency sample in milliseconds."""
        self.samples.append(duration_ms)
        self._dirty = True

    def _ensure_sorted(self) -> None:
        if self._dirty:
            self._sorted_cache = sorted(self.samples)
            self._dirty = False

    def percentile(self, p: float) -> float:
        """
        Compute the p-th percentile from the current samples.
        p should be between 0 and 100 (e.g. 95 for p95).
        """
        self._ensure_sorted()
        if not self._sorted_cache:
            return 0.0
        idx = int(len(self._sorted_cache) * p / 100)
        idx = min(idx, len(self._sorted_cache) - 1)
        return round(self._sorted_cache[idx], 3)

    def summary(self) -> dict:
        """Return a dict with p50, p95, p99, count, and average."""
        avg = 0.0
        if self.samples:
            avg = round(sum(self.samples) / len(self.samples), 3)
        return {
            "p50": self.percentile(50),
            "p95": self.percentile(95),
            "p99": self.percentile(99),
            "count": len(self.samples),
            "avg": avg,
        }


class MetricsCollector:
    """
    Central metrics collector for the typeahead system.
    Tracks latency per endpoint, cache stats, and batch writer stats.
    """

    def __init__(self):
        self.suggest_latency = LatencyTracker()
        self.search_latency = LatencyTracker()

        # Cache stats (aggregated across all nodes)
        self.cache_hits = 0
        self.cache_misses = 0

        # Batch writer stats
        self.total_search_events = 0
        self.total_db_writes = 0
        self.flush_count = 0

    def record_suggest_latency(self, duration_ms: float) -> None:
        self.suggest_latency.record(duration_ms)

    def record_search_latency(self, duration_ms: float) -> None:
        self.search_latency.record(duration_ms)

    def record_cache_hit(self) -> None:
        self.cache_hits += 1

    def record_cache_miss(self) -> None:
        self.cache_misses += 1

    def record_search_event(self) -> None:
        self.total_search_events += 1

    def record_db_writes(self, count: int) -> None:
        self.total_db_writes += count

    def record_flush(self) -> None:
        self.flush_count += 1

    @property
    def cache_hit_rate(self) -> float:
        total = self.cache_hits + self.cache_misses
        if total == 0:
            return 0.0
        return round(self.cache_hits / total, 4)

    @property
    def writes_saved(self) -> int:
        return max(0, self.total_search_events - self.total_db_writes)

    def get_full_report(self) -> dict:
        """Return the complete metrics report for the /stats endpoint."""
        return {
            "cache": {
                "total_hits": self.cache_hits,
                "total_misses": self.cache_misses,
                "overall_hit_rate": self.cache_hit_rate,
            },
            "batch": {
                "total_search_events": self.total_search_events,
                "total_db_writes": self.total_db_writes,
                "writes_saved": self.writes_saved,
                "flush_count": self.flush_count,
            },
            "latency": self.suggest_latency.summary(),
        }


# Shared global instance
metrics = MetricsCollector()


def timed(func):
    """
    Decorator that measures execution time of a function and returns
    (result, elapsed_ms). Used to wrap handler logic before recording
    to the metrics collector.
    """
    def wrapper(*args, **kwargs):
        start = time.perf_counter()
        result = func(*args, **kwargs)
        elapsed = (time.perf_counter() - start) * 1000
        return result, elapsed
    return wrapper
