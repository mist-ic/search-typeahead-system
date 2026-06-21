"""
Distributed cache backed by multiple Redis instances.

Cache keys are routed to a specific Redis node via a consistent hash
ring, ensuring even distribution and minimal remapping when nodes are
added or removed.  Each cache operation (get, put, invalidate) is
directed to the single node responsible for that key.
"""

import json
from typing import Optional

import redis

from backend.config import (
    CACHE_KEY_PREFIX,
    CACHE_TTL_LONG_PREFIX,
    CACHE_TTL_MEDIUM_PREFIX,
    CACHE_TTL_SHORT_PREFIX,
    REDIS_NODES,
    VIRTUAL_NODES,
)
from backend.consistent_hash import ConsistentHashRing


class DistributedCache:
    """Cache that shards keys across multiple Redis nodes.

    Uses a consistent hash ring to decide which Redis instance owns a
    given prefix key.  Provides adaptive TTL based on prefix length -
    shorter prefixes are cached longer because they are queried more
    frequently and change less often.

    Args:
        redis_nodes: List of node dicts, each with "name", "host", and
            "port" keys.
        num_virtual_nodes: Number of virtual nodes per physical node on
            the hash ring.
    """

    def __init__(
        self,
        redis_nodes: list[dict] = REDIS_NODES,
        num_virtual_nodes: int = VIRTUAL_NODES,
    ) -> None:
        self._ring = ConsistentHashRing(redis_nodes, num_virtual_nodes)

        # Build a mapping from node name to a live Redis connection
        self._connections: dict[str, redis.Redis] = {}
        for node in redis_nodes:
            name = node["name"]
            self._connections[name] = redis.Redis(
                host=node["host"],
                port=node["port"],
                decode_responses=True,
            )

        # Per-node hit / miss counters for observability
        self._hits: dict[str, int] = {n["name"]: 0 for n in redis_nodes}
        self._misses: dict[str, int] = {n["name"]: 0 for n in redis_nodes}

    # ------------------------------------------------------------------
    # TTL helpers
    # ------------------------------------------------------------------

    def get_ttl(self, prefix: str) -> int:
        """Return an adaptive TTL in seconds based on the prefix length.

        Shorter prefixes (e.g. "a", "ip") are hit more often, so they
        receive a longer TTL.  Longer, more specific prefixes expire
        faster because their result sets change more frequently.

        Args:
            prefix: The search prefix string.

        Returns:
            TTL value in seconds pulled from the application config.
        """
        length = len(prefix)
        if length <= 2:
            return CACHE_TTL_SHORT_PREFIX
        if length <= 4:
            return CACHE_TTL_MEDIUM_PREFIX
        return CACHE_TTL_LONG_PREFIX

    # ------------------------------------------------------------------
    # Core cache operations
    # ------------------------------------------------------------------

    def get(self, prefix: str) -> tuple[Optional[list], str, bool]:
        """Look up cached suggestions for *prefix*.

        Routes the key through the consistent hash ring, then attempts
        a Redis GET on the owning node.

        Args:
            prefix: The search prefix to look up.

        Returns:
            A 3-tuple of (suggestions, node_name, cache_hit).
            - suggestions is a list of dicts on a hit, or None on a miss.
            - node_name identifies which Redis node was consulted.
            - cache_hit is True when the key was found in Redis.
        """
        node = self._ring.get_node(prefix)
        node_name: str = node["name"]
        cache_key = f"{CACHE_KEY_PREFIX}:{prefix}"

        try:
            conn = self._connections[node_name]
            value = conn.get(cache_key)

            if value is not None:
                self._hits[node_name] = self._hits.get(node_name, 0) + 1
                return json.loads(value), node_name, True

            self._misses[node_name] = self._misses.get(node_name, 0) + 1
            return None, node_name, False

        except redis.RedisError:
            self._misses[node_name] = self._misses.get(node_name, 0) + 1
            return None, node_name, False

    def put(self, prefix: str, suggestions: list[dict]) -> str:
        """Store suggestions in the cache for *prefix*.

        The key is routed to its owning Redis node and stored with an
        adaptive TTL determined by the prefix length.

        Args:
            prefix: The search prefix that produced these suggestions.
            suggestions: List of suggestion dicts to cache.

        Returns:
            The name of the Redis node where the value was stored.
        """
        node = self._ring.get_node(prefix)
        node_name: str = node["name"]
        cache_key = f"{CACHE_KEY_PREFIX}:{prefix}"
        ttl = self.get_ttl(prefix)

        try:
            conn = self._connections[node_name]
            conn.set(cache_key, json.dumps(suggestions), ex=ttl)
        except redis.RedisError:
            # Cache write failures are non-fatal - the app can still
            # serve results directly from the database.
            pass

        return node_name

    def invalidate_for_query(self, query: str) -> int:
        """Delete cached entries for every prefix of *query*.

        When a query like "iphone" is recorded, the prefixes "i", "ip",
        "iph", "ipho", "iphon", and "iphone" may all have stale cached
        results.  This method removes each of those keys from the
        appropriate Redis node.

        Args:
            query: The full query string whose prefix keys should be
                invalidated.

        Returns:
            The number of keys that were actually deleted.
        """
        deleted = 0

        for i in range(1, len(query) + 1):
            prefix = query[:i]
            cache_key = f"{CACHE_KEY_PREFIX}:{prefix}"
            node = self._ring.get_node(prefix)
            node_name: str = node["name"]

            try:
                conn = self._connections[node_name]
                result = conn.delete(cache_key)
                deleted += result
            except redis.RedisError:
                # Invalidation failures are non-fatal.
                pass

        return deleted

    # ------------------------------------------------------------------
    # Debug and observability
    # ------------------------------------------------------------------

    def get_debug_info(self, prefix: str) -> dict:
        """Return diagnostic details for a single prefix key.

        Useful for the debug endpoint to inspect cache state, hash
        routing, and remaining TTL.

        Args:
            prefix: The search prefix to inspect.

        Returns:
            Dict containing prefix, hash_value (hex), assigned_node,
            port, cache_hit flag, cached_results count, and
            ttl_remaining_seconds.
        """
        hash_value = ConsistentHashRing._hash(prefix)
        node = self._ring.get_node(prefix)
        node_name: str = node["name"]
        cache_key = f"{CACHE_KEY_PREFIX}:{prefix}"

        cache_hit = False
        cached_results = 0
        ttl_remaining = -1

        try:
            conn = self._connections[node_name]
            if conn.exists(cache_key):
                cache_hit = True
                value = conn.get(cache_key)
                if value is not None:
                    cached_results = len(json.loads(value))
                ttl_remaining = conn.ttl(cache_key)
        except redis.RedisError:
            pass

        return {
            "prefix": prefix,
            "hash_value": hex(hash_value),
            "assigned_node": node_name,
            "port": node["port"],
            "cache_hit": cache_hit,
            "cached_results": cached_results,
            "ttl_remaining_seconds": ttl_remaining,
        }

    def get_stats(self) -> dict:
        """Return per-node hit/miss statistics.

        Returns:
            Dict mapping each node name to its hits, misses, and
            computed hit_rate (0.0 to 1.0).
        """
        stats: dict[str, dict] = {}
        for name in self._connections:
            hits = self._hits.get(name, 0)
            misses = self._misses.get(name, 0)
            total = hits + misses
            hit_rate = round(hits / total, 4) if total > 0 else 0.0
            stats[name] = {
                "name": name,
                "hits": hits,
                "misses": misses,
                "hit_rate": hit_rate,
            }
        return stats

    def get_node_key_counts(self) -> dict[str, int]:
        """Return the number of keys stored on each Redis node.

        Calls the Redis DBSIZE command on every connected node.

        Returns:
            Dict mapping node name to its current key count.
        """
        counts: dict[str, int] = {}
        for name, conn in self._connections.items():
            try:
                counts[name] = conn.dbsize()
            except redis.RedisError:
                counts[name] = 0
        return counts

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def close(self) -> None:
        """Close all Redis connections."""
        for conn in self._connections.values():
            try:
                conn.close()
            except redis.RedisError:
                pass
