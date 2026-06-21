"""Tests for the trending engine."""

import time
import math

import pytest

from backend.trending import TrendingEngine


class TestTrendingEngine:
    """Tests for exponential decay scoring."""

    def test_record_and_recency_score(self):
        """A just-recorded event should have a score close to 1.0."""
        engine = TrendingEngine(half_life=3600)
        now = time.time()
        engine.record_search("python", timestamp=now)
        score = engine._recency_score("python", now=now)
        assert 0.99 < score < 1.01

    def test_decay_after_one_half_life(self):
        """After one half-life, the score should be roughly 0.5."""
        engine = TrendingEngine(half_life=3600)
        now = time.time()
        engine.record_search("python", timestamp=now - 3600)
        score = engine._recency_score("python", now=now)
        assert 0.49 < score < 0.51

    def test_decay_after_multiple_half_lives(self):
        """After 3 half-lives, the score should be roughly 0.125."""
        engine = TrendingEngine(half_life=3600)
        now = time.time()
        engine.record_search("python", timestamp=now - 3 * 3600)
        score = engine._recency_score("python", now=now)
        assert 0.12 < score < 0.13

    def test_old_events_contribute_nearly_zero(self):
        """Events older than 5 half-lives should contribute almost nothing."""
        engine = TrendingEngine(half_life=3600)
        now = time.time()
        engine.record_search("python", timestamp=now - 6 * 3600)
        score = engine._recency_score("python", now=now)
        assert score < 0.02

    def test_multiple_events_sum(self):
        """Multiple recent events should sum their contributions."""
        engine = TrendingEngine(half_life=3600)
        now = time.time()
        engine.record_search("python", timestamp=now)
        engine.record_search("python", timestamp=now)
        engine.record_search("python", timestamp=now)
        score = engine._recency_score("python", now=now)
        assert 2.9 < score < 3.1

    def test_combined_score_includes_history(self):
        """Combined score should factor in historical count."""
        engine = TrendingEngine(half_life=3600, history_weight=0.3)
        now = time.time()
        # No recent events, just historical count
        score = engine.compute_score("python", total_count=1000, now=now)
        # Should be alpha * log2(1001) ~ 0.3 * 9.97 ~ 2.99
        expected = 0.3 * math.log2(1001)
        assert abs(score - expected) < 0.1

    def test_recent_event_boosts_score(self):
        """A recent event should boost the score above pure historical."""
        engine = TrendingEngine(half_life=3600, history_weight=0.3)
        now = time.time()

        historical_only = engine.compute_score("python", 1000, now=now)

        engine.record_search("python", timestamp=now)
        with_recent = engine.compute_score("python", 1000, now=now)

        assert with_recent > historical_only

    def test_trending_ranking_prefers_recent(self):
        """A query with recent activity should rank above one without."""
        engine = TrendingEngine(half_life=3600, history_weight=0.3)
        now = time.time()

        # "java" has huge historical count but no recent activity
        # "rust" has small historical count but recent searches
        for _ in range(20):
            engine.record_search("rust", timestamp=now)

        suggestions = [("java", 100000), ("rust", 500)]
        ranked = engine.rank_suggestions(suggestions, now=now)

        # rust should rank higher because of recent activity
        assert ranked[0][0] == "rust"

    def test_case_insensitive(self):
        """Recording and scoring should be case insensitive."""
        engine = TrendingEngine(half_life=3600)
        now = time.time()
        engine.record_search("Python", timestamp=now)
        score = engine._recency_score("python", now=now)
        assert score > 0.9

    def test_prune_old_events(self):
        """Pruning should remove events older than 5 half-lives."""
        engine = TrendingEngine(half_life=3600)
        now = time.time()
        engine.record_search("old_query", timestamp=now - 6 * 3600)
        engine.record_search("new_query", timestamp=now)

        pruned = engine.prune_old_events(now=now)
        assert pruned == 1
        assert engine.get_event_count("old_query") == 0
        assert engine.get_event_count("new_query") == 1

    def test_no_events_returns_zero_recency(self):
        """A query with no events should have zero recency score."""
        engine = TrendingEngine(half_life=3600)
        score = engine._recency_score("unknown_query")
        assert score == 0.0

    def test_get_top_trending(self):
        """Should return queries sorted by trending score."""
        engine = TrendingEngine(half_life=3600, history_weight=0.3)
        now = time.time()

        for _ in range(10):
            engine.record_search("hot_topic", timestamp=now)
        for _ in range(3):
            engine.record_search("warm_topic", timestamp=now)
        engine.record_search("cold_topic", timestamp=now - 4 * 3600)

        counts = {"hot_topic": 100, "warm_topic": 50, "cold_topic": 10000}
        trending = engine.get_top_trending(counts, limit=3, now=now)

        assert len(trending) == 3
        assert trending[0]["query"] == "hot_topic"
