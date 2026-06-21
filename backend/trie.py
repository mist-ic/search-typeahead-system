"""
Trie data structure with pre-computed top-K suggestions at every node.

Each node stores the K most popular completions reachable from that prefix,
so a prefix lookup is O(len(prefix)) rather than O(subtree size). The top-K
lists are built once after bulk insertion and can be incrementally refreshed
when a single query's count changes.
"""

import heapq
from typing import Optional

from backend.config import SUGGESTION_LIMIT


class TrieNode:
    """A single node in the trie.

    Uses ``__slots__`` to reduce per-node memory overhead. Each node
    optionally marks the end of a complete query and carries the
    pre-computed top-K suggestions for its prefix.
    """

    __slots__ = ("children", "is_end", "count", "query", "top_k")

    def __init__(self) -> None:
        self.children: dict[str, "TrieNode"] = {}
        self.is_end: bool = False
        self.count: int = 0
        self.query: Optional[str] = None
        self.top_k: list[tuple[str, int]] = []


class Trie:
    """Prefix trie optimised for typeahead suggestions.

    After inserting all queries, call ``build_top_k()`` (or use
    ``bulk_insert()``) to pre-compute the top-K results at every node.
    Subsequent lookups via ``search()`` return the cached list in O(prefix
    length) time.

    Parameters
    ----------
    k : int, optional
        Maximum number of suggestions stored per node. Defaults to the
        ``SUGGESTION_LIMIT`` value defined in ``backend.config``.
    """

    def __init__(self, k: int = SUGGESTION_LIMIT) -> None:
        self.root: TrieNode = TrieNode()
        self.k: int = k
        self._size: int = 0

    # ------------------------------------------------------------------
    # Insertion
    # ------------------------------------------------------------------

    def insert(self, query: str, count: int) -> None:
        """Insert a query with its associated search count.

        The query is normalised to lowercase before storage. If the exact
        query already exists its count is overwritten.

        Parameters
        ----------
        query : str
            The search query string.
        count : int
            The number of times this query has been searched.
        """
        normalised = query.lower()
        node = self.root
        for char in normalised:
            if char not in node.children:
                node.children[char] = TrieNode()
            node = node.children[char]

        if not node.is_end:
            self._size += 1
        node.is_end = True
        node.count = count
        node.query = normalised

    def bulk_insert(self, items: list[tuple[str, int]]) -> None:
        """Insert many queries at once, then build top-K in a single pass.

        Parameters
        ----------
        items : list of (query, count) tuples
            The queries and their counts to insert.
        """
        for query, count in items:
            self.insert(query, count)
        self.build_top_k()

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------

    def search(self, prefix: str | None) -> list[tuple[str, int]]:
        """Return the pre-computed top-K suggestions for *prefix*.

        Parameters
        ----------
        prefix : str or None
            The prefix to look up. ``None``, empty, or whitespace-only
            prefixes return the overall top-K from the root node.

        Returns
        -------
        list of (query, count) tuples sorted by count descending, or an
        empty list when the prefix does not match any node in the trie.
        """
        if prefix is None or prefix.strip() == "":
            return list(self.root.top_k)

        normalised = prefix.lower()
        node = self.root
        for char in normalised:
            if char not in node.children:
                return []
            node = node.children[char]
        return list(node.top_k)

    # ------------------------------------------------------------------
    # Top-K computation
    # ------------------------------------------------------------------

    def build_top_k(self) -> None:
        """Pre-compute top-K suggestions at every node via DFS.

        For each node the method collects all terminal (is_end) descendants,
        feeds them through a min-heap of size K, and stores the result
        sorted by count descending.
        """
        self._dfs_build(self.root)

    def _dfs_build(self, node: TrieNode) -> list[tuple[int, str]]:
        """Recursive DFS helper that returns a list of (count, query) for
        all terminal descendants of *node* (including *node* itself).

        The returned list is *not* trimmed - trimming happens at storage
        time so that child results can be merged by the parent.
        """
        terminals: list[tuple[int, str]] = []

        if node.is_end and node.query is not None:
            terminals.append((node.count, node.query))

        for child in node.children.values():
            terminals.extend(self._dfs_build(child))

        # Use a min-heap to keep only the top K entries.
        if len(terminals) <= self.k:
            top = terminals
        else:
            top = heapq.nlargest(self.k, terminals)

        # Store as (query, count) sorted by count descending.
        top.sort(reverse=True)
        node.top_k = [(query, count) for count, query in top]

        return terminals

    # ------------------------------------------------------------------
    # Incremental update
    # ------------------------------------------------------------------

    def update_count(self, query: str, delta: int) -> None:
        """Increment the count of *query* by *delta*.

        If the query does not yet exist in the trie it is inserted with
        ``count = delta``.

        Parameters
        ----------
        query : str
            The search query string.
        delta : int
            The amount to add to the current count.
        """
        normalised = query.lower()
        node = self.root
        for char in normalised:
            if char not in node.children:
                node.children[char] = TrieNode()
            node = node.children[char]

        if not node.is_end:
            self._size += 1
            node.is_end = True
            node.query = normalised
            node.count = delta
        else:
            node.count += delta

    def rebuild_top_k_for_path(self, query: str) -> None:
        """Rebuild top-K along the root-to-node path for *query*.

        This is cheaper than a full ``build_top_k()`` when only a single
        query's count has changed. For each node on the path, all terminal
        descendants are re-collected and the top-K is recomputed.

        Parameters
        ----------
        query : str
            The query whose path should be refreshed.
        """
        normalised = query.lower()

        # Collect every node along the path (including root).
        path_nodes: list[TrieNode] = [self.root]
        node = self.root
        for char in normalised:
            if char not in node.children:
                return  # query not in trie, nothing to rebuild
            node = node.children[char]
            path_nodes.append(node)

        # Rebuild top-K for each node on the path (leaf first is not
        # required because _collect_terminals does a full sub-DFS, but
        # going bottom-up is slightly more intuitive).
        for path_node in reversed(path_nodes):
            self._rebuild_node_top_k(path_node)

    def _rebuild_node_top_k(self, node: TrieNode) -> None:
        """Recompute top-K for a single node by collecting all terminal
        descendants and filtering through a min-heap.
        """
        terminals = self._collect_terminals(node)

        if len(terminals) <= self.k:
            top = terminals
        else:
            top = heapq.nlargest(self.k, terminals)

        top.sort(reverse=True)
        node.top_k = [(query, count) for count, query in top]

    def _collect_terminals(self, node: TrieNode) -> list[tuple[int, str]]:
        """Return all (count, query) pairs for terminal nodes reachable
        from *node* (including *node* itself).
        """
        result: list[tuple[int, str]] = []
        stack: list[TrieNode] = [node]
        while stack:
            current = stack.pop()
            if current.is_end and current.query is not None:
                result.append((current.count, current.query))
            for child in current.children.values():
                stack.append(child)
        return result

    # ------------------------------------------------------------------
    # Utility
    # ------------------------------------------------------------------

    def size(self) -> int:
        """Return the total number of distinct queries stored in the trie."""
        return self._size
