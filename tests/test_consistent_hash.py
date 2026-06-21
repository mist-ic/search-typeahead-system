"""
Tests for the consistent hash ring.

Covers deterministic routing, even distribution, minimal remapping when
nodes are added or removed, empty-ring handling, and ring metadata.
"""

import pytest

from backend.consistent_hash import ConsistentHashRing


# -----------------------------------------------------------------------
# Fixtures
# -----------------------------------------------------------------------

SAMPLE_NODES = [
    {"name": "redis-1", "host": "localhost", "port": 6379},
    {"name": "redis-2", "host": "localhost", "port": 6380},
    {"name": "redis-3", "host": "localhost", "port": 6381},
]


@pytest.fixture()
def ring() -> ConsistentHashRing:
    """Return a hash ring with three nodes and 150 virtual nodes each."""
    return ConsistentHashRing(nodes=SAMPLE_NODES, num_virtual_nodes=150)


# -----------------------------------------------------------------------
# Determinism
# -----------------------------------------------------------------------


def test_same_key_maps_to_same_node(ring: ConsistentHashRing) -> None:
    """The same key must always resolve to the same node."""
    keys = ["hello", "world", "search", "typeahead", "python", "redis"]
    for key in keys:
        first_result = ring.get_node(key)
        for _ in range(50):
            assert ring.get_node(key) == first_result, (
                f"Key '{key}' mapped to different nodes across calls"
            )


# -----------------------------------------------------------------------
# Even distribution
# -----------------------------------------------------------------------


def test_keys_distributed_evenly(ring: ConsistentHashRing) -> None:
    """With 3 nodes no single node should get more than 40% or less than 25%."""
    distribution = ring.get_distribution()

    total = sum(distribution.values())
    assert total == 10_000

    for name, count in distribution.items():
        fraction = count / total
        assert fraction <= 0.40, (
            f"Node {name} received {fraction:.1%} of keys (max 40%)"
        )
        assert fraction >= 0.25, (
            f"Node {name} received {fraction:.1%} of keys (min 25%)"
        )


# -----------------------------------------------------------------------
# Minimal remapping on add
# -----------------------------------------------------------------------


def test_adding_node_remaps_roughly_one_quarter(ring: ConsistentHashRing) -> None:
    """Adding a 4th node should only remap about 1/4 of the keys."""
    num_keys = 10_000
    keys = [f"key-{i}" for i in range(num_keys)]

    original_mapping = {k: ring.get_node(k)["name"] for k in keys}

    ring.add_node({"name": "redis-4", "host": "localhost", "port": 6382})

    remapped = sum(
        1 for k in keys if ring.get_node(k)["name"] != original_mapping[k]
    )

    # Ideally ~25% of keys move.  Allow a generous window of 15%-35%.
    fraction = remapped / num_keys
    assert 0.15 <= fraction <= 0.35, (
        f"Expected roughly 25% remapped, got {fraction:.1%}"
    )


# -----------------------------------------------------------------------
# Minimal remapping on remove
# -----------------------------------------------------------------------


def test_removing_node_only_remaps_its_keys(ring: ConsistentHashRing) -> None:
    """Removing a node should only remap keys that belonged to that node."""
    num_keys = 10_000
    keys = [f"key-{i}" for i in range(num_keys)]

    original_mapping = {k: ring.get_node(k)["name"] for k in keys}

    ring.remove_node("redis-2")

    for k in keys:
        new_node = ring.get_node(k)["name"]
        old_node = original_mapping[k]
        if old_node != "redis-2":
            assert new_node == old_node, (
                f"Key '{k}' moved from {old_node} to {new_node} even "
                f"though it was not on the removed node"
            )


# -----------------------------------------------------------------------
# Empty ring
# -----------------------------------------------------------------------


def test_get_node_empty_ring_returns_none() -> None:
    """An empty ring should return None for any key."""
    ring = ConsistentHashRing(nodes=[], num_virtual_nodes=150)
    assert ring.get_node("anything") is None


# -----------------------------------------------------------------------
# Ring info metadata
# -----------------------------------------------------------------------


def test_ring_info_returns_correct_metadata(ring: ConsistentHashRing) -> None:
    """get_ring_info should report accurate counts and node list."""
    info = ring.get_ring_info()

    assert info["node_count"] == 3
    assert info["num_virtual_nodes_per_node"] == 150
    assert info["total_virtual_nodes"] == 3 * 150

    node_names = {n["name"] for n in info["nodes"]}
    assert node_names == {"redis-1", "redis-2", "redis-3"}
