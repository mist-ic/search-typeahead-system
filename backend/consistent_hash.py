"""
Consistent hash ring with virtual nodes.

Distributes cache keys across multiple Redis nodes so that adding or
removing a node only remaps a small fraction of keys rather than all
of them.
"""

import bisect
import hashlib
import random
import string
from typing import Optional

from backend.config import VIRTUAL_NODES


class ConsistentHashRing:
    """Hash ring that maps arbitrary string keys to physical Redis nodes.

    Each physical node is placed at multiple positions (virtual nodes) on
    a logical ring of MD5 hash values.  When a key needs to be routed,
    its hash is computed and the next clockwise virtual node determines
    the owning physical node.

    Args:
        nodes: List of node dicts, each containing "name", "host", and
            "port" keys.  Example:
            [{"name": "redis-1", "host": "localhost", "port": 6379}]
        num_virtual_nodes: How many positions each physical node occupies
            on the ring.  More virtual nodes leads to a more even
            distribution of keys.
    """

    def __init__(
        self,
        nodes: list[dict],
        num_virtual_nodes: int = VIRTUAL_NODES,
    ) -> None:
        self._ring: list[tuple[int, dict]] = []
        self._sorted_keys: list[int] = []
        self._nodes: dict[str, dict] = {}
        self._num_virtual_nodes = num_virtual_nodes

        for node in nodes:
            self.add_node(node)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _hash(key: str) -> int:
        """Compute the MD5 hash of *key* and return it as an integer.

        MD5 is not used for security here - only for uniform
        distribution of keys around the ring.
        """
        digest = hashlib.md5(key.encode("utf-8")).hexdigest()
        return int(digest, 16)

    # ------------------------------------------------------------------
    # Node management
    # ------------------------------------------------------------------

    def add_node(self, node: dict) -> None:
        """Add a physical node and its virtual nodes to the ring.

        Args:
            node: Dict with at least a "name" key (plus "host"/"port").
        """
        name = node["name"]
        self._nodes[name] = node

        for i in range(self._num_virtual_nodes):
            virtual_key = f"{name}:{i}"
            h = self._hash(virtual_key)
            # Keep _ring and _sorted_keys in sync via bisect
            idx = bisect.bisect_right(self._sorted_keys, h)
            self._sorted_keys.insert(idx, h)
            self._ring.insert(idx, (h, node))

    def remove_node(self, node_name: str) -> None:
        """Remove a physical node and all its virtual nodes from the ring.

        Args:
            node_name: The "name" value of the node to remove.
        """
        if node_name not in self._nodes:
            return

        hashes_to_remove: set[int] = set()
        for i in range(self._num_virtual_nodes):
            virtual_key = f"{node_name}:{i}"
            hashes_to_remove.add(self._hash(virtual_key))

        # Rebuild the two parallel lists without the removed hashes
        new_ring: list[tuple[int, dict]] = []
        new_sorted: list[int] = []
        for h, node in self._ring:
            if h not in hashes_to_remove:
                new_ring.append((h, node))
                new_sorted.append(h)

        self._ring = new_ring
        self._sorted_keys = new_sorted
        del self._nodes[node_name]

    # ------------------------------------------------------------------
    # Key routing
    # ------------------------------------------------------------------

    def get_node(self, key: str) -> Optional[dict]:
        """Return the node responsible for *key*.

        Hashes the key and walks clockwise around the ring to find the
        first virtual node whose hash is greater than or equal to the
        key hash.  Wraps around to the beginning if needed.

        Args:
            key: The cache key (typically a search prefix).

        Returns:
            The node dict for the responsible node, or None if the ring
            is empty.
        """
        if not self._ring:
            return None

        h = self._hash(key)
        idx = bisect.bisect_right(self._sorted_keys, h)

        # Wrap around to the start of the ring
        if idx == len(self._sorted_keys):
            idx = 0

        return self._ring[idx][1]

    # ------------------------------------------------------------------
    # Debugging / observability
    # ------------------------------------------------------------------

    def get_distribution(self) -> dict[str, int]:
        """Show how 10 000 random keys distribute across nodes.

        Generates random 8-character keys, routes each one through
        get_node, and counts how many land on each physical node.

        Returns:
            Dict mapping node name to the number of keys routed to it.
        """
        counts: dict[str, int] = {}
        for _ in range(10_000):
            key = "".join(random.choices(string.ascii_lowercase, k=8))
            node = self.get_node(key)
            if node is not None:
                name = node["name"]
                counts[name] = counts.get(name, 0) + 1
        return counts

    def get_ring_info(self) -> dict:
        """Return metadata about the ring for the debug endpoint.

        Returns:
            Dict with total virtual node count, physical node list, and
            the number of virtual nodes per physical node.
        """
        return {
            "total_virtual_nodes": len(self._ring),
            "num_virtual_nodes_per_node": self._num_virtual_nodes,
            "nodes": list(self._nodes.values()),
            "node_count": len(self._nodes),
        }
