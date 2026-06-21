# ⚡ Search Typeahead System

![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)
![FastAPI](https://img.shields.io/badge/FastAPI-005571?style=flat&logo=fastapi)
![Redis](https://img.shields.io/badge/redis-%23DD0031.svg?style=flat&logo=redis&logoColor=white)

A high-performance prefix-based search suggestion system built with a custom distributed caching layer, exponential decay trending scores, and buffered batch writes to drastically reduce database pressure.

## 📐 Architecture

```mermaid
graph TD
    classDef default fill:#F9FAFB,stroke:#E5E7EB,stroke-width:2px,color:#1F2937
    classDef primary fill:#EFF6FF,stroke:#3B82F6,stroke-width:2px,color:#1E3A8A,font-weight:bold
    classDef storage fill:#FEFCE8,stroke:#EAB308,stroke-width:2px,color:#713F12,font-weight:bold

    User([User Types 'iph']):::default -->|Debounced GET| API(FastAPI Server):::primary
    API --> Hash{Consistent Hash Ring}:::default
    Hash -->|MD5 Routing| Redis[(Redis Cluster x3)]:::storage
    
    Redis -- Hit --> Return[Return Cached Top-K]:::primary
    Redis -- Miss --> Trie{In-Memory Trie}:::primary
    
    Trie -->|Walk Prefix| Precomputed[Return Precomputed Top-K]:::primary
    Precomputed --> UpdateCache[Update Redis TTL]:::default
    
    UserSubmit([User Submits Search]):::default -->|POST /search| Buffer(Memory Buffer: Batch Writer):::primary
    Buffer -->|Periodic 10s Flush| DB[(SQLite WAL Database)]:::storage
    Buffer -->|Rebuild Affected Paths| Trie
```

### Components

| Component | Purpose |
|-----------|---------|
| **Trie** | In-memory prefix tree with pre-computed top-10 at every node. O(prefix_length) lookup. |
| **Consistent Hash Ring** | Routes cache keys to 1 of 3 Redis nodes using MD5 + 150 virtual nodes per physical node. |
| **Redis Cache (x3)** | Three independent Redis instances. Adaptive TTL based on prefix length. LRU eviction at 50MB. |
| **Batch Writer** | Buffers search events in a Counter, flushes every 10s or at 50 unique queries. |
| **Trending Engine** | Exponential decay scoring blending historical popularity with recent activity. 1-hour half-life. |
| **SQLite** | Persistent storage with WAL mode for concurrent reads during batch writes. |

## Tech Stack

- **Backend:** Python 3.11+ / FastAPI
- **Database:** SQLite (WAL mode)
- **Cache:** 3 Redis instances (Docker Compose)
- **Frontend:** Vanilla HTML/CSS/JS
- **Dataset:** Wikipedia pageview dumps (CC0 license)

## Setup

### Prerequisites

- Python 3.11+
- Docker and Docker Compose (for Redis)
- pip

### 1. Clone and install dependencies

```bash
git clone <repo-url>
cd HLD
pip install -r requirements.txt
```

### 2. Start Redis nodes

```bash
docker-compose up -d
```

This starts 3 Redis instances on ports 6379, 6380, and 6381.

### 3. Ingest the dataset

Download Wikipedia pageview data and load it into the database:

```bash
python scripts/ingest_data.py
```

For a faster test run with fewer hours:

```bash
python scripts/ingest_data.py --hours 3 --top 50000
```

### 4. Start the server

```bash
uvicorn backend.main:app --reload --host 0.0.0.0 --port 8000
```

### 5. Open the UI

Navigate to `http://localhost:8000` in your browser.

### 6. API documentation

FastAPI auto-generates interactive API docs at `http://localhost:8000/docs`.

## API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/suggest?q={prefix}` | GET | Get up to 10 suggestions matching the prefix. Supports `&ranking=basic` or `&ranking=trending` (default). |
| `/search` | POST | Submit a search query. Body: `{"query": "..."}`. Returns `{"message": "Searched"}`. |
| `/cache/debug?prefix={prefix}` | GET | Debug which Redis node owns the prefix, cache hit/miss status, and TTL remaining. |
| `/trending` | GET | Get the top 10 globally trending queries. |
| `/stats` | GET | System metrics: cache hit rate, p50/p95/p99 latency, batch write reduction. |

## Design Choices and Trade-offs

### Why a Trie with pre-computed top-K?

SQL `LIKE 'prefix%'` queries scan rows even with indexes. A Trie gives O(prefix_length) lookups. By pre-computing the top-10 results at every node during startup, we avoid sorting at query time entirely. The trade-off is higher memory usage and slightly slower trie updates (need to rebuild top-K along the affected path), but updates only happen during batch flushes, not on every request.

### Why 3 Redis instances instead of in-memory dicts?

The assignment requires a "distributed cache." In-memory dictionaries in the same process are not truly distributed - if the process dies, all "nodes" die together. With 3 Redis instances:
- Each is an independent process with its own memory
- We can demo node failure by stopping a container
- Real serialization overhead produces realistic latency numbers
- Built-in TTL and LRU eviction avoid reimplementing cache primitives

### Why consistent hashing instead of modulo?

With `hash % 3`, adding a 4th node remaps nearly all keys. Consistent hashing with 150 virtual nodes per physical node remaps only ~1/N keys when a node is added or removed. Each node handles roughly 33% of keys with less than 5% variance.

### Why batch writes?

Without batching, 1000 searches for "iphone" in 10 seconds means 1000 individual UPDATE statements. The batch writer aggregates these into a single Counter, then flushes one `UPDATE SET count = count + 1000` per unique query. This typically reduces DB writes by 70-85%.

The trade-off: if the process crashes before a flush, we lose at most 10 seconds of count data. For a typeahead system, losing a few count increments is acceptable. On clean shutdown, the buffer is flushed first.

### Why exponential decay for trending?

A simple "most searched in the last hour" approach creates cliff edges where queries suddenly drop off. Exponential decay provides a smooth transition: each search event's contribution decreases continuously over time. With a 1-hour half-life, a search from 5 minutes ago counts almost fully, while one from 3 hours ago barely registers.

### Why SQLite instead of PostgreSQL?

At our scale (200K queries, single-machine deployment), SQLite is sufficient and has zero operational overhead. WAL mode enables concurrent reads while the batch writer flushes. For a multi-machine deployment with millions of queries, PostgreSQL or a distributed store would be the right choice.

## Running Benchmarks

With the server running:

```bash
python scripts/benchmark.py
```

This fires 10,000 random prefix requests and reports:
- p50, p95, p99 latency
- Cache hit rate
- Throughput (requests/second)

## Running Tests

```bash
pytest tests/ -v
```

Tests cover:
- Trie: insert, search, top-K, case insensitivity, updates
- Consistent hash: distribution uniformity, deterministic routing, node changes
- Batch writer: aggregation, flush triggers, stats tracking
- Trending: decay math, ranking order, event pruning

## Project Structure

```
HLD/
|-- README.md
|-- requirements.txt
|-- docker-compose.yml
|-- scripts/
|   |-- ingest_data.py          # Dataset download and ingestion
|   |-- benchmark.py            # Performance benchmarking
|-- backend/
|   |-- main.py                 # FastAPI app and routes
|   |-- config.py               # All tuneable parameters
|   |-- models.py               # Pydantic request/response models
|   |-- trie.py                 # Trie with pre-computed top-K
|   |-- consistent_hash.py      # Hash ring with virtual nodes
|   |-- cache.py                # Redis-backed distributed cache
|   |-- batch_writer.py         # Buffered write aggregation
|   |-- trending.py             # Exponential decay scoring
|   |-- database.py             # SQLite connection and queries
|   |-- metrics.py              # Latency tracking and counters
|-- frontend/
|   |-- index.html
|   |-- styles.css
|   |-- app.js
|-- tests/
|   |-- test_trie.py
|   |-- test_consistent_hash.py
|   |-- test_batch_writer.py
|   |-- test_trending.py
|-- docs/
    |-- architecture.md         # Detailed design documentation
```
