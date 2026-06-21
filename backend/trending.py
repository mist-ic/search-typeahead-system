"""
Trending search engine using exponential time-decay scoring.

The scoring formula combines historical popularity with recent activity:

    score(q) = alpha * log2(1 + total_count) + sum(e^(-lambda * age_i))

Where:
    - alpha is the weight for historical popularity (default 0.3)
    - lambda = ln(2) / half_life, controlling how fast events decay
    - age_i is the age in seconds of each recent search event

A search event from 1 minute ago contributes ~1.0.
A search event from 1 hour ago (with 1-hour half-life) contributes ~0.5.
A search event from 5 hours ago contributes ~0.03 (basically zero).
"""

import math
import time
from collections import defaultdict, deque

from backend.config import (
    TRENDING_HALF_LIFE,
    TRENDING_HISTORY_WEIGHT,
    TRENDING_MAX_EVENTS,
    TRENDING_TOP_K,
)


class TrendingEngine:
    """
    Tracks recent search events and computes trending scores using
    exponential decay. Maintains a per-query deque of timestamps,
    capped at TRENDING_MAX_EVENTS to bound memory usage.
    """

    def __init__(
        self,
        half_life: int = TRENDING_HALF_LIFE,
        history_weight: float = TRENDING_HISTORY_WEIGHT,
        max_events: int = TRENDING_MAX_EVENTS,
    ):
        self.half_life = half_life
        self.decay_lambda = math.log(2) / half_life
        self.history_weight = history_weight
        self.max_events = max_events

        # query -> deque of timestamps (most recent search events)
        self.recent_events: dict[str, deque[float]] = defaultdict(
            lambda: deque(maxlen=max_events)
        )

    def record_search(self, query: str, timestamp: float | None = None) -> None:
        """
        Record a search event for a query. If no timestamp is provided,
        the current time is used.
        """
        ts = timestamp if timestamp is not None else time.time()
        self.recent_events[query.lower()].append(ts)

    def load_historical_events(
        self, events: list[tuple[str, int, float]]
    ) -> None:
        """
        Load historical events from the database on startup.
        Each event is a tuple of (query, count, timestamp).
        For each event, we add 'count' copies of the timestamp to
        simulate that many searches at that time.
        """
        for query, count, timestamp in events:
            q = query.lower()
            # Add multiple timestamps for the count, but cap per query
            for _ in range(min(count, 10)):
                self.recent_events[q].append(timestamp)

    def _recency_score(self, query: str, now: float | None = None) -> float:
        """
        Compute the recency score for a query by summing the decayed
        contributions of all recent events.
        """
        if now is None:
            now = time.time()

        events = self.recent_events.get(query.lower())
        if not events:
            return 0.0

        score = 0.0
        cutoff = now - (5 * self.half_life)  # prune events older than 5 half-lives

        for ts in events:
            if ts < cutoff:
                continue
            age = now - ts
            score += math.exp(-self.decay_lambda * age)

        return score

    def compute_score(
        self, query: str, total_count: int, now: float | None = None
    ) -> float:
        """
        Compute the combined trending score for a query.

        score = alpha * log2(1 + total_count) + recency_score

        The log2 dampens large historical counts so that recent activity
        can actually influence the ranking.
        """
        historical = self.history_weight * math.log2(1 + total_count)
        recency = self._recency_score(query, now)
        return round(historical + recency, 4)

    def get_top_trending(
        self,
        query_counts: dict[str, int],
        limit: int = TRENDING_TOP_K,
        now: float | None = None,
    ) -> list[dict]:
        """
        Get the top trending queries globally.

        Args:
            query_counts: dict mapping query -> total_count (from the trie or DB)
            limit: how many trending results to return
            now: current timestamp (for testing, defaults to time.time())

        Returns:
            list of dicts with query, score, count, recent_searches
        """
        if now is None:
            now = time.time()

        scored = []
        for query, events in self.recent_events.items():
            if not events:
                continue
            total_count = query_counts.get(query, 0)
            score = self.compute_score(query, total_count, now)
            recent_count = sum(
                1 for ts in events if ts > now - self.half_life
            )
            scored.append({
                "query": query,
                "score": score,
                "count": total_count,
                "recent_searches": recent_count,
            })

        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:limit]

    def rank_suggestions(
        self,
        suggestions: list[tuple[str, int]],
        now: float | None = None,
    ) -> list[tuple[str, int, float]]:
        """
        Re-rank a list of (query, count) suggestions by trending score.

        Returns list of (query, count, trending_score) sorted by
        trending_score descending.
        """
        if now is None:
            now = time.time()

        scored = []
        for query, count in suggestions:
            score = self.compute_score(query, count, now)
            scored.append((query, count, score))

        scored.sort(key=lambda x: x[2], reverse=True)
        return scored

    def prune_old_events(self, now: float | None = None) -> int:
        """
        Remove events older than 5 half-lives from all queries.
        Returns the number of events pruned.
        """
        if now is None:
            now = time.time()

        cutoff = now - (5 * self.half_life)
        pruned = 0

        empty_queries = []
        for query, events in self.recent_events.items():
            before = len(events)
            # deque doesn't support list comprehension filtering in place,
            # so we rebuild it
            filtered = deque(
                (ts for ts in events if ts >= cutoff),
                maxlen=self.max_events,
            )
            pruned += before - len(filtered)
            if filtered:
                self.recent_events[query] = filtered
            else:
                empty_queries.append(query)

        for q in empty_queries:
            del self.recent_events[q]

        return pruned

    def get_event_count(self, query: str) -> int:
        """Get the number of recent events tracked for a query."""
        events = self.recent_events.get(query.lower())
        return len(events) if events else 0
