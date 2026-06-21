"""
Benchmark script for the Search Typeahead System.

Measures suggest endpoint latency and cache hit rates by sending
a configurable number of random prefix requests to the running server.

Usage:
    python scripts/benchmark.py
    python scripts/benchmark.py --requests 5000 --prefix-len 3
"""

import argparse
import random
import statistics
import string
import time

import requests

API_BASE = "http://localhost:8000"


def random_prefix(length: int) -> str:
    """Generate a random lowercase prefix of the given length."""
    return "".join(random.choices(string.ascii_lowercase, k=length))


def run_benchmark(num_requests: int, prefix_len: int) -> None:
    """Send prefix requests and collect latency data."""
    print(f"Benchmarking {num_requests} requests with prefix length {prefix_len}")
    print(f"Target: {API_BASE}/suggest")
    print()

    # Warmup
    print("Warming up with 50 requests ...", end=" ", flush=True)
    for _ in range(50):
        prefix = random_prefix(prefix_len)
        try:
            requests.get(f"{API_BASE}/suggest?q={prefix}", timeout=5)
        except requests.RequestException:
            pass
    print("done.")

    # Benchmark
    latencies = []
    errors = 0
    cache_source_counts = {"cache": 0, "trie": 0}

    print(f"Running {num_requests} requests ...")
    start = time.time()

    for i in range(num_requests):
        prefix = random_prefix(prefix_len)
        try:
            t0 = time.perf_counter()
            resp = requests.get(f"{API_BASE}/suggest?q={prefix}", timeout=5)
            elapsed = (time.perf_counter() - t0) * 1000
            latencies.append(elapsed)

            if resp.ok:
                data = resp.json()
                source = data.get("source", "unknown")
                cache_source_counts[source] = cache_source_counts.get(source, 0) + 1
        except requests.RequestException:
            errors += 1

        if (i + 1) % 1000 == 0:
            print(f"  {i + 1}/{num_requests} completed")

    total_time = time.time() - start

    # Results
    if not latencies:
        print("No successful requests. Is the server running?")
        return

    latencies.sort()
    p50 = latencies[int(len(latencies) * 0.50)]
    p95 = latencies[int(len(latencies) * 0.95)]
    p99 = latencies[int(len(latencies) * 0.99)]
    avg = statistics.mean(latencies)

    total_hits = cache_source_counts.get("cache", 0)
    total_misses = cache_source_counts.get("trie", 0)
    total_ok = total_hits + total_misses
    hit_rate = total_hits / total_ok if total_ok > 0 else 0

    print()
    print("=" * 50)
    print("BENCHMARK RESULTS")
    print("=" * 50)
    print(f"Total requests    : {num_requests}")
    print(f"Successful        : {len(latencies)}")
    print(f"Errors            : {errors}")
    print(f"Total time        : {total_time:.2f}s")
    print(f"Throughput        : {len(latencies) / total_time:.0f} req/s")
    print()
    print("Latency (ms):")
    print(f"  Average         : {avg:.2f}")
    print(f"  p50             : {p50:.2f}")
    print(f"  p95             : {p95:.2f}")
    print(f"  p99             : {p99:.2f}")
    print(f"  Min             : {min(latencies):.2f}")
    print(f"  Max             : {max(latencies):.2f}")
    print()
    print("Cache:")
    print(f"  Hits            : {total_hits}")
    print(f"  Misses          : {total_misses}")
    print(f"  Hit rate        : {hit_rate:.1%}")
    print("=" * 50)

    # Also fetch server-side stats
    try:
        resp = requests.get(f"{API_BASE}/stats", timeout=5)
        if resp.ok:
            stats = resp.json()
            print()
            print("Server-side stats:")
            if "latency" in stats:
                lat = stats["latency"]
                print(f"  Server p50      : {lat.get('p50', 0):.2f}ms")
                print(f"  Server p95      : {lat.get('p95', 0):.2f}ms")
                print(f"  Server p99      : {lat.get('p99', 0):.2f}ms")
            if "cache" in stats:
                c = stats["cache"]
                print(f"  Cache hit rate   : {c.get('overall_hit_rate', 0):.1%}")
            if "batch" in stats:
                b = stats["batch"]
                print(f"  Batch reduction  : {b.get('writes_saved', 0)} writes saved")
    except requests.RequestException:
        pass


def main():
    parser = argparse.ArgumentParser(description="Benchmark the typeahead suggest API.")
    parser.add_argument("--requests", type=int, default=10000, help="Number of requests to send (default: 10000)")
    parser.add_argument("--prefix-len", type=int, default=3, help="Length of random prefixes (default: 3)")
    args = parser.parse_args()

    run_benchmark(args.requests, args.prefix_len)


if __name__ == "__main__":
    main()
