"""
Unit tests for the Trie data structure used by the Search Typeahead System.
"""

import pytest

from backend.trie import Trie, TrieNode


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def empty_trie() -> Trie:
    """Return a fresh, empty Trie with default K."""
    return Trie()


@pytest.fixture
def populated_trie() -> Trie:
    """Return a Trie pre-loaded with a small set of queries."""
    t = Trie()
    items = [
        ("apple", 100),
        ("application", 80),
        ("app store", 60),
        ("banana", 50),
        ("band", 40),
        ("bandana", 30),
        ("cat", 20),
        ("car", 15),
        ("card", 10),
        ("carpet", 5),
    ]
    t.bulk_insert(items)
    return t


# ---------------------------------------------------------------------------
# Basic insert and search
# ---------------------------------------------------------------------------

class TestInsertAndSearch:
    """Tests for basic insert and search functionality."""

    def test_single_insert_and_search(self, empty_trie: Trie) -> None:
        """Inserting a single query and searching its prefix should
        return that query."""
        empty_trie.insert("hello", 42)
        empty_trie.build_top_k()

        results = empty_trie.search("hel")
        assert len(results) == 1
        assert results[0] == ("hello", 42)

    def test_exact_match_search(self, empty_trie: Trie) -> None:
        """Searching the full query string should still return results."""
        empty_trie.insert("world", 10)
        empty_trie.build_top_k()

        results = empty_trie.search("world")
        assert results == [("world", 10)]

    def test_search_returns_all_matching(self, populated_trie: Trie) -> None:
        """Prefix 'app' should match apple, application, app store."""
        results = populated_trie.search("app")
        queries = [q for q, _ in results]
        assert "apple" in queries
        assert "application" in queries
        assert "app store" in queries


# ---------------------------------------------------------------------------
# Top-K ordering
# ---------------------------------------------------------------------------

class TestTopK:
    """Tests for top-K ordering and limits."""

    def test_top_k_sorted_descending(self, populated_trie: Trie) -> None:
        """Results should be sorted by count in descending order."""
        results = populated_trie.search("a")
        counts = [c for _, c in results]
        assert counts == sorted(counts, reverse=True)

    def test_top_k_limit(self) -> None:
        """When there are more queries than K, only K are returned."""
        t = Trie(k=3)
        items = [
            ("a1", 10),
            ("a2", 20),
            ("a3", 30),
            ("a4", 40),
            ("a5", 50),
        ]
        t.bulk_insert(items)

        results = t.search("a")
        assert len(results) == 3
        assert results[0] == ("a5", 50)
        assert results[1] == ("a4", 40)
        assert results[2] == ("a3", 30)

    def test_top_k_returns_correct_top_10(self) -> None:
        """With 15 queries sharing a prefix, only the top 10 (default K)
        should be returned, sorted by count descending."""
        t = Trie()
        items = [(f"query{i}", i * 10) for i in range(1, 16)]
        t.bulk_insert(items)

        results = t.search("query")
        assert len(results) == 10
        expected_counts = sorted([i * 10 for i in range(1, 16)], reverse=True)[:10]
        actual_counts = [c for _, c in results]
        assert actual_counts == expected_counts


# ---------------------------------------------------------------------------
# Case insensitivity
# ---------------------------------------------------------------------------

class TestCaseInsensitivity:
    """Queries and prefixes should be case-insensitive."""

    def test_insert_mixed_case_search_lower(self, empty_trie: Trie) -> None:
        """Insert with mixed case, search with lowercase."""
        empty_trie.insert("iPhone", 200)
        empty_trie.build_top_k()

        results = empty_trie.search("iphone")
        assert len(results) == 1
        assert results[0] == ("iphone", 200)

    def test_search_upper_case_prefix(self, empty_trie: Trie) -> None:
        """Search prefix with uppercase should still find results."""
        empty_trie.insert("iPhone", 200)
        empty_trie.build_top_k()

        results = empty_trie.search("IP")
        assert len(results) == 1
        assert results[0] == ("iphone", 200)

    def test_insert_various_cases_merge(self, empty_trie: Trie) -> None:
        """Inserting the same word with different cases should overwrite,
        since all are normalised to lowercase."""
        empty_trie.insert("Apple", 10)
        empty_trie.insert("APPLE", 20)
        empty_trie.insert("apple", 30)
        empty_trie.build_top_k()

        results = empty_trie.search("apple")
        assert len(results) == 1
        assert results[0] == ("apple", 30)


# ---------------------------------------------------------------------------
# Empty / whitespace / no-match prefix
# ---------------------------------------------------------------------------

class TestEdgeCases:
    """Edge-case handling for prefix searches."""

    def test_empty_prefix_returns_overall_top_k(
        self, populated_trie: Trie
    ) -> None:
        """An empty string prefix should return the root's top-K."""
        results = populated_trie.search("")
        assert len(results) > 0
        counts = [c for _, c in results]
        assert counts == sorted(counts, reverse=True)

    def test_none_prefix_returns_overall_top_k(
        self, populated_trie: Trie
    ) -> None:
        """None prefix should behave like an empty prefix."""
        results = populated_trie.search(None)
        assert len(results) > 0

    def test_whitespace_prefix_returns_overall_top_k(
        self, populated_trie: Trie
    ) -> None:
        """Whitespace-only prefix should behave like an empty prefix."""
        results = populated_trie.search("   ")
        assert len(results) > 0

    def test_no_match_returns_empty_list(
        self, populated_trie: Trie
    ) -> None:
        """A prefix that matches nothing should return an empty list."""
        results = populated_trie.search("zzz")
        assert results == []

    def test_partial_prefix_no_match(
        self, populated_trie: Trie
    ) -> None:
        """A prefix that partially matches but diverges should return []."""
        results = populated_trie.search("appzz")
        assert results == []


# ---------------------------------------------------------------------------
# update_count
# ---------------------------------------------------------------------------

class TestUpdateCount:
    """Tests for the incremental update_count method."""

    def test_update_existing_query(self, empty_trie: Trie) -> None:
        """Updating an existing query should change its count."""
        empty_trie.insert("test", 10)
        empty_trie.build_top_k()

        empty_trie.update_count("test", 5)
        empty_trie.rebuild_top_k_for_path("test")

        results = empty_trie.search("test")
        assert results[0] == ("test", 15)

    def test_update_nonexistent_query_creates_it(
        self, empty_trie: Trie
    ) -> None:
        """Updating a query that does not exist should insert it."""
        empty_trie.update_count("newquery", 7)
        empty_trie.rebuild_top_k_for_path("newquery")

        results = empty_trie.search("newquery")
        assert len(results) == 1
        assert results[0] == ("newquery", 7)
        assert empty_trie.size() == 1

    def test_update_affects_top_k_ranking(self) -> None:
        """After boosting a low-ranked query it should climb in top-K."""
        t = Trie(k=3)
        t.bulk_insert([("aa", 10), ("ab", 20), ("ac", 30), ("ad", 5)])

        # "ad" is currently excluded (rank 4 of 4, k=3).
        results_before = t.search("a")
        queries_before = [q for q, _ in results_before]
        assert "ad" not in queries_before

        # Boost "ad" so it becomes the highest.
        t.update_count("ad", 100)
        t.rebuild_top_k_for_path("ad")

        results_after = t.search("a")
        assert results_after[0] == ("ad", 105)


# ---------------------------------------------------------------------------
# bulk_insert
# ---------------------------------------------------------------------------

class TestBulkInsert:
    """Tests for the bulk_insert convenience method."""

    def test_bulk_insert_populates_trie(self) -> None:
        """bulk_insert should insert all items and build top-K."""
        t = Trie()
        items = [("x1", 5), ("x2", 15), ("x3", 25)]
        t.bulk_insert(items)

        assert t.size() == 3
        results = t.search("x")
        assert len(results) == 3
        assert results[0] == ("x3", 25)

    def test_bulk_insert_empty_list(self, empty_trie: Trie) -> None:
        """bulk_insert with an empty list should not fail."""
        empty_trie.bulk_insert([])
        assert empty_trie.size() == 0
        assert empty_trie.search("a") == []


# ---------------------------------------------------------------------------
# size
# ---------------------------------------------------------------------------

class TestSize:
    """Tests for the size() method."""

    def test_size_empty(self, empty_trie: Trie) -> None:
        """Empty trie should have size 0."""
        assert empty_trie.size() == 0

    def test_size_after_inserts(self, empty_trie: Trie) -> None:
        """Size should equal the number of distinct queries inserted."""
        empty_trie.insert("a", 1)
        empty_trie.insert("b", 2)
        empty_trie.insert("c", 3)
        assert empty_trie.size() == 3

    def test_size_no_duplicates(self, empty_trie: Trie) -> None:
        """Inserting the same query twice should not increase size."""
        empty_trie.insert("dup", 1)
        empty_trie.insert("dup", 2)
        assert empty_trie.size() == 1

    def test_size_after_update_count_new(self, empty_trie: Trie) -> None:
        """update_count on a new query should increase size."""
        empty_trie.update_count("fresh", 10)
        assert empty_trie.size() == 1

    def test_size_after_update_count_existing(
        self, empty_trie: Trie
    ) -> None:
        """update_count on an existing query should not change size."""
        empty_trie.insert("existing", 5)
        empty_trie.update_count("existing", 3)
        assert empty_trie.size() == 1

    def test_size_with_populated_trie(self, populated_trie: Trie) -> None:
        """The populated fixture has exactly 10 queries."""
        assert populated_trie.size() == 10
