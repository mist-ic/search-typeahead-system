# Architecture

## System Overview

The system has four main layers:

1. **Frontend** - Vanilla HTML/CSS/JS served as static files
2. **API Layer** - FastAPI with five endpoints
3. **Cache Layer** - 3 independent Redis instances routed via consistent hashing
4. **Data Layer** - In-memory Trie for fast reads, SQLite for durable writes

## Request Flow: Suggestion

```
1. User types "iph" in the search box
2. Frontend debounces (300ms) then sends GET /suggest?q=iph&ranking=trending
3. Backend normalizes to lowercase: "iph"
4. Consistent hash ring: MD5("iph") -> find next clockwise node -> redis-2
5. Check redis-2 for key "suggest:iph"
   - Cache HIT:  parse JSON, return cached suggestions
   - Cache MISS: query the Trie
6. Trie: walk root -> i -> p -> h, return pre-computed top_k list
7. If trending mode: re-rank using exponential decay scores
8. Store result in redis-2 with adaptive TTL (5 min for 3-char prefix)
9. Return response with suggestions, source ("cache" or "trie"), and latency
```

## Request Flow: Search Submission

```
1. User presses Enter or clicks a suggestion
2. Frontend sends POST /search with {"query": "iphone"}
3. Backend adds "iphone" to batch writer buffer (Counter)
4. Backend records timestamp in trending engine
5. Returns {"message": "Searched"} immediately
6. Every 10 seconds (or when buffer has 50 unique queries):
   a. Lock and swap buffer with empty Counter
   b. For each (query, delta): UPDATE queries SET count = count + delta
   c. Update trie counts and rebuild top-K along affected paths
   d. Invalidate cache keys for all prefixes of each updated query
```

## Consistent Hashing

The hash ring distributes cache keys across 3 Redis nodes:

- Each node gets 150 virtual positions on the ring (450 total)
- Virtual node keys: `"redis-1:0"`, `"redis-1:1"`, ..., `"redis-1:149"`
- Hash function: MD5 (not for security, just for uniform distribution)
- Lookup: `bisect_right` on sorted hash list, wrap around at end

### Why virtual nodes?

Without them, 3 physical points on the ring create very uneven segments. One node might handle 60% of keys. With 150 virtual nodes each, the load variance drops below 5%.

### What happens when a node is added or removed?

- Adding a 4th node: only ~25% of keys remap (one quarter of the ring)
- Removing a node: only that node's keys remap to their new clockwise neighbor
- Compare to modulo: adding a 4th node to `hash % 3` -> `hash % 4` remaps nearly all keys

## Cache Design

### Adaptive TTL

| Prefix Length | TTL | Reason |
|--------------|-----|--------|
| 1-2 chars | 10 minutes | Very stable results, heavily queried |
| 3-4 chars | 5 minutes | Moderately stable |
| 5+ chars | 2 minutes | More specific, changes with individual query counts |

### Eviction

Each Redis node is configured with:
- `maxmemory 50mb` - memory cap per node
- `maxmemory-policy allkeys-lru` - evict the least recently used key when full

### Invalidation

On batch flush, for each updated query like "iphone charger":
- Generate all prefixes: "i", "ip", "iph", ..., "iphone charger"
- Hash each prefix to find its owning Redis node
- DEL the key from that node

### Node Failure

If a Redis node is unreachable:
- The exception is caught
- The request falls back to the Trie directly
- Only keys on the failed node are affected (~33%)
- The other 2 nodes continue serving normally

## Batch Writer

### Why batch?

| Scenario | Without batching | With batching |
|----------|-----------------|---------------|
| 1000 searches for "iphone" in 10s | 1000 UPDATE statements | 1 UPDATE with `count + 1000` |
| 50 different queries in 10s | 50 UPDATE statements | 50 UPDATE statements (same, but in one transaction) |
| Mixed: 500 events, 80 unique queries | 500 UPDATE statements | 80 UPDATE statements |

### Failure trade-off

If the process crashes before a flush, buffered events are lost. Maximum data loss is 10 seconds of count increments. For a typeahead system where suggestions are based on counts in the hundreds of thousands, losing 50 increments is invisible to the user.

On clean shutdown (SIGTERM/SIGINT), the batch writer flushes the remaining buffer before exiting.

## Trending Engine

### Scoring Formula

```
score(q) = 0.3 * log2(1 + total_count) + sum(e^(-lambda * age_i))
```

Where:
- `lambda = ln(2) / 3600` (1-hour half-life)
- `age_i` = seconds since each recent search event

### Decay over time

| Age of event | Contribution |
|-------------|-------------|
| Just now | ~1.0 |
| 30 minutes | ~0.71 |
| 1 hour | ~0.50 |
| 2 hours | ~0.25 |
| 3 hours | ~0.125 |
| 5 hours | ~0.03 |

### Why log2 on historical count?

Without the log, "iphone" with 100,000 searches would dominate everything permanently. Log compresses the range: log2(100,001) = 17, log2(1,001) = 10. This allows recent activity to actually shift rankings.

## Scaling Considerations

| Component | Current (200K queries) | At 2M queries | At 20M queries |
|-----------|----------------------|---------------|----------------|
| Trie | ~50MB memory | ~500MB | Shard by first character |
| SQLite | Trivial | Fine with indexes | Move to PostgreSQL |
| Redis (3 nodes) | 150MB total | Add more nodes | Redis Cluster |
| Batch writer | 10s flush | Decrease interval | Kafka for message queue |
