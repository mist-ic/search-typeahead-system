"""
Search Typeahead System - FastAPI Application.

Provides the following endpoints:
  GET  /suggest       - prefix-based suggestions with caching
  POST /search        - submit a search query (buffered via batch writer)
  GET  /cache/debug   - debug which cache node owns a prefix
  GET  /trending      - top trending queries globally
  GET  /stats         - system metrics (latency, cache, batch)

The frontend is served as static files from the frontend/ directory.
"""

import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend import config
from backend.batch_writer import BatchWriter
from backend.cache import DistributedCache
from backend.consistent_hash import ConsistentHashRing
from backend.database import get_connection, init_db, load_all_queries, get_recent_events
from backend.metrics import metrics
from backend.models import (
    CacheDebugResponse,
    SearchRequest,
    SearchResponse,
    SuggestResponse,
    SuggestionItem,
    TrendingItem,
    TrendingResponse,
    StatsResponse,
    CacheStats,
    CacheNodeStats,
    BatchStats,
    LatencyStats,
)
from backend.trending import TrendingEngine
from backend.trie import Trie

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Global state (initialised in the lifespan handler)
# ---------------------------------------------------------------------------
trie: Trie | None = None
cache: DistributedCache | None = None
batch_writer: BatchWriter | None = None
trending_engine: TrendingEngine | None = None
db_conn = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown logic for the application."""
    global trie, cache, batch_writer, trending_engine, db_conn

    logger.info("Starting up...")

    # Database
    db_conn = init_db()
    logger.info("Database initialised at %s", config.DATABASE_PATH)

    # Load data into trie
    trie = Trie(k=config.SUGGESTION_LIMIT)
    rows = load_all_queries(db_conn)
    if rows:
        trie.bulk_insert(rows)
        logger.info("Loaded %d queries into trie", len(rows))
    else:
        logger.warning("No queries found in database. Run ingest_data.py first.")

    # Trending engine
    trending_engine = TrendingEngine(
        half_life=config.TRENDING_HALF_LIFE,
        history_weight=config.TRENDING_HISTORY_WEIGHT,
        max_events=config.TRENDING_MAX_EVENTS,
    )
    # Load historical events for trending
    try:
        recent = get_recent_events(db_conn, since_hours=48)
        if recent:
            events = []
            for query_text, count, hour_str in recent:
                try:
                    from datetime import datetime
                    ts = datetime.fromisoformat(hour_str).timestamp()
                    events.append((query_text, count, ts))
                except (ValueError, TypeError):
                    continue
            trending_engine.load_historical_events(events)
            logger.info("Loaded %d historical events for trending", len(events))
    except Exception as e:
        logger.warning("Could not load historical events: %s", e)

    # Distributed cache
    try:
        cache = DistributedCache(
            redis_nodes=config.REDIS_NODES,
            num_virtual_nodes=config.VIRTUAL_NODES,
        )
        logger.info("Distributed cache connected with %d Redis nodes", len(config.REDIS_NODES))
    except Exception as e:
        logger.warning("Could not connect to Redis: %s. Running without cache.", e)
        cache = None

    # Batch writer
    batch_writer = BatchWriter(
        db_conn=db_conn,
        trie=trie,
        cache=cache,
        trending_engine=trending_engine,
        flush_interval=config.BATCH_FLUSH_INTERVAL,
        flush_threshold=config.BATCH_FLUSH_THRESHOLD,
    )
    await batch_writer.start()
    logger.info("Batch writer started (interval=%ds, threshold=%d)",
                config.BATCH_FLUSH_INTERVAL, config.BATCH_FLUSH_THRESHOLD)

    logger.info("Startup complete. Ready to serve requests.")

    yield

    # Shutdown
    logger.info("Shutting down...")
    if batch_writer:
        await batch_writer.stop()
        logger.info("Batch writer stopped and flushed.")
    if cache:
        cache.close()
        logger.info("Redis connections closed.")
    if db_conn:
        db_conn.close()
        logger.info("Database connection closed.")
    logger.info("Shutdown complete.")


# ---------------------------------------------------------------------------
# App
# ---------------------------------------------------------------------------
app = FastAPI(
    title="Search Typeahead System",
    description="A typeahead suggestion system with distributed caching, "
                "trending searches, and batch writes.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Serve frontend static files
frontend_dir = config.FRONTEND_DIR
if os.path.isdir(frontend_dir):
    app.mount("/static", StaticFiles(directory=frontend_dir), name="static")


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.get("/")
async def root():
    """Serve the frontend index page."""
    index_path = os.path.join(frontend_dir, "index.html")
    if os.path.isfile(index_path):
        return FileResponse(index_path)
    return {"message": "Search Typeahead API. Visit /docs for API documentation."}


@app.get("/suggest", response_model=SuggestResponse)
async def suggest(
    q: str = Query(default="", description="Search prefix"),
    ranking: str = Query(default="trending", description="Ranking mode: 'basic' or 'trending'"),
):
    """
    Return up to 10 suggestions matching the given prefix.

    With ranking=basic, results are sorted by all-time search count.
    With ranking=trending (default), results are sorted using a
    recency-aware scoring formula that favors recently searched queries.
    """
    start_time = time.perf_counter()
    prefix = q.strip().lower()

    source = "trie"
    node_name = ""
    suggestions_data = None

    # Try cache first
    if cache is not None and prefix:
        try:
            cached, node_name, hit = cache.get(prefix)
            if hit and cached is not None:
                source = "cache"
                suggestions_data = cached
                metrics.record_cache_hit()
            else:
                metrics.record_cache_miss()
        except Exception:
            metrics.record_cache_miss()

    # Fall back to trie
    if suggestions_data is None and trie is not None:
        raw = trie.search(prefix)
        # raw is list of (query, count) tuples

        if ranking == "trending" and trending_engine is not None:
            ranked = trending_engine.rank_suggestions(raw)
            suggestions_data = [
                {"query": q_text, "count": count, "trending_score": score}
                for q_text, count, score in ranked
            ]
        else:
            suggestions_data = [
                {"query": q_text, "count": count, "trending_score": 0.0}
                for q_text, count in raw
            ]

        # Store in cache
        if cache is not None and prefix:
            try:
                node_name = cache.put(prefix, suggestions_data)
            except Exception:
                pass

    if suggestions_data is None:
        suggestions_data = []

    elapsed = (time.perf_counter() - start_time) * 1000
    metrics.record_suggest_latency(elapsed)

    return SuggestResponse(
        suggestions=[SuggestionItem(**s) for s in suggestions_data],
        source=source,
        node=node_name,
        latency_ms=round(elapsed, 3),
    )


@app.post("/search", response_model=SearchResponse)
async def search(body: SearchRequest):
    """
    Submit a search query. Returns a confirmation response and
    buffers the query for batch processing.
    """
    start_time = time.perf_counter()
    query = body.query.strip().lower()

    if batch_writer:
        await batch_writer.add(query)

    elapsed = (time.perf_counter() - start_time) * 1000
    metrics.record_search_latency(elapsed)

    return SearchResponse(
        message="Searched",
        query=query,
        buffered=True,
    )


@app.get("/cache/debug", response_model=CacheDebugResponse)
async def cache_debug(
    prefix: str = Query(description="Prefix to look up in cache"),
):
    """
    Show which cache node is responsible for a prefix and whether
    the result is currently cached.
    """
    prefix = prefix.strip().lower()

    if cache is None:
        return CacheDebugResponse(
            prefix=prefix,
            hash_value="",
            assigned_node="none",
            port=0,
            cache_hit=False,
        )

    info = cache.get_debug_info(prefix)
    return CacheDebugResponse(**info)


@app.get("/trending", response_model=TrendingResponse)
async def get_trending():
    """Return the top 10 globally trending queries."""
    if trending_engine is None or trie is None:
        return TrendingResponse(trending=[])

    # Build a query->count mapping from trie for scoring
    # Use the root's top_k as a starting pool, but also check trending events
    all_queries = {}
    # Get queries from trie's root top_k
    root_results = trie.search("")
    for q_text, count in root_results:
        all_queries[q_text] = count

    # Also include any queries with recent events
    for q_text in trending_engine.recent_events:
        if q_text not in all_queries:
            # Try to look up the count from trie
            results = trie.search(q_text)
            for rq, rc in results:
                if rq == q_text:
                    all_queries[q_text] = rc
                    break
            else:
                all_queries[q_text] = 0

    trending = trending_engine.get_top_trending(all_queries, limit=config.TRENDING_TOP_K)

    return TrendingResponse(
        trending=[TrendingItem(**t) for t in trending]
    )


@app.get("/stats", response_model=StatsResponse)
async def get_stats():
    """Return system metrics including cache, batch, and latency stats."""
    # Cache stats
    cache_stats = CacheStats()
    if cache is not None:
        raw = cache.get_stats()
        node_stats = []
        for node in raw.get("nodes", []):
            node_stats.append(CacheNodeStats(**node))
        cache_stats = CacheStats(
            total_hits=metrics.cache_hits,
            total_misses=metrics.cache_misses,
            overall_hit_rate=metrics.cache_hit_rate,
            nodes=node_stats,
        )

    # Batch stats
    batch_stats = BatchStats()
    if batch_writer:
        bs = batch_writer.get_stats()
        batch_stats = BatchStats(**bs)

    # Latency stats
    latency = metrics.suggest_latency.summary()
    latency_stats = LatencyStats(**latency)

    trie_size = trie.size() if trie else 0

    return StatsResponse(
        cache=cache_stats,
        batch=batch_stats,
        latency=latency_stats,
        trie_size=trie_size,
    )
