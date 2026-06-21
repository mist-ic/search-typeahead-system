"""Quick end-to-end integration test."""
import time
import requests


def test_suggest():
    print("=== Testing /suggest ===")
    r = requests.get("http://localhost:8000/suggest?q=iph")
    data = r.json()
    print(f"Status: {r.status_code}")
    print(f"Source: {data['source']}, Node: {data['node']}")
    print(f"Suggestions: {len(data['suggestions'])}")
    for s in data["suggestions"][:3]:
        print(f"  {s['query']:40s} count={s['count']}")
    print()


def test_cache_hit():
    print("=== Testing cache hit ===")
    r1 = requests.get("http://localhost:8000/suggest?q=java")
    r2 = requests.get("http://localhost:8000/suggest?q=java")
    print(f"1st: source={r1.json()['source']}, latency={r1.json()['latency_ms']:.2f}ms")
    print(f"2nd: source={r2.json()['source']}, latency={r2.json()['latency_ms']:.2f}ms")
    assert r2.json()["source"] == "cache", "Second request should be a cache hit!"
    print("Cache hit confirmed!")
    print()


def test_search():
    print("=== Testing POST /search ===")
    r = requests.post("http://localhost:8000/search", json={"query": "python tutorial"})
    data = r.json()
    print(f"Status: {r.status_code}")
    print(f"Response: {data}")
    assert data["message"] == "Searched"
    print()


def test_cache_debug():
    print("=== Testing /cache/debug ===")
    r = requests.get("http://localhost:8000/cache/debug?prefix=python")
    data = r.json()
    print(f"Prefix: {data['prefix']}")
    print(f"Hash: {data['hash_value']}")
    print(f"Node: {data['assigned_node']} (port {data['port']})")
    print(f"Hit: {data['cache_hit']}")
    print()


def test_trending():
    print("=== Testing /trending ===")
    r = requests.get("http://localhost:8000/trending")
    data = r.json()
    print(f"Trending queries: {len(data['trending'])}")
    for t in data["trending"][:5]:
        print(f"  {t['query']:40s} score={t['score']:.2f}  count={t['count']}")
    print()


def test_ranking_modes():
    print("=== Testing ranking modes ===")
    rb = requests.get("http://localhost:8000/suggest?q=the&ranking=basic")
    rt = requests.get("http://localhost:8000/suggest?q=the&ranking=trending")
    print("Basic top 3:")
    for s in rb.json()["suggestions"][:3]:
        print(f"  {s['query']:40s} count={s['count']}")
    print("Trending top 3:")
    for s in rt.json()["suggestions"][:3]:
        print(f"  {s['query']:40s} count={s['count']}  score={s['trending_score']:.2f}")
    print()


def test_edge_cases():
    print("=== Testing edge cases ===")
    # Empty prefix
    r = requests.get("http://localhost:8000/suggest?q=")
    print(f"Empty prefix: {len(r.json()['suggestions'])} suggestions")

    # No match
    r = requests.get("http://localhost:8000/suggest?q=xyznotfound123")
    print(f"No match: {len(r.json()['suggestions'])} suggestions")

    # Mixed case
    r = requests.get("http://localhost:8000/suggest?q=PYTHON")
    print(f"Mixed case 'PYTHON': {len(r.json()['suggestions'])} suggestions")
    print()


def test_batch_aggregation():
    print("=== Testing batch aggregation ===")
    # Submit many searches
    for i in range(25):
        requests.post("http://localhost:8000/search", json={"query": "test query batch"})
    for i in range(15):
        requests.post("http://localhost:8000/search", json={"query": "another test"})
    print("Submitted 25 + 15 = 40 search events")
    print("Waiting 12 seconds for batch flush...")
    time.sleep(12)

    r = requests.get("http://localhost:8000/stats")
    batch = r.json()["batch"]
    print(f"Total events: {batch['total_search_events']}")
    print(f"Total DB writes: {batch['total_db_writes']}")
    print(f"Writes saved: {batch['writes_saved']}")
    print(f"Flush count: {batch['flush_count']}")
    print()


def test_stats():
    print("=== Testing /stats ===")
    r = requests.get("http://localhost:8000/stats")
    data = r.json()
    print(f"Cache hit rate: {data['cache']['overall_hit_rate']:.1%}")
    print(f"p50 latency: {data['latency']['p50']:.2f}ms")
    print(f"p95 latency: {data['latency']['p95']:.2f}ms")
    print(f"Trie size: {data['trie_size']}")
    print()


if __name__ == "__main__":
    test_suggest()
    test_cache_hit()
    test_search()
    test_cache_debug()
    test_trending()
    test_ranking_modes()
    test_edge_cases()
    test_batch_aggregation()
    test_stats()
    print("=" * 50)
    print("ALL ENDPOINT TESTS PASSED")
    print("=" * 50)
