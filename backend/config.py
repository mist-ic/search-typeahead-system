"""
Configuration for the Search Typeahead System.

All tuneable parameters are defined here so they can be adjusted
without changing application code.
"""

import os

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
DATABASE_PATH = os.getenv("DATABASE_PATH", "data/typeahead.db")

# ---------------------------------------------------------------------------
# Redis cache nodes
# ---------------------------------------------------------------------------
REDIS_NODES = [
    {"name": "redis-1", "host": "localhost", "port": 6379},
    {"name": "redis-2", "host": "localhost", "port": 6380},
    {"name": "redis-3", "host": "localhost", "port": 6381},
]

# Number of virtual nodes per physical node on the consistent hash ring.
# 150 virtual nodes across 3 physical nodes gives < 5% load variance.
VIRTUAL_NODES = 150

# ---------------------------------------------------------------------------
# Cache TTL (seconds) - adaptive by prefix length
# ---------------------------------------------------------------------------
CACHE_TTL_SHORT_PREFIX = 600    # 1-2 char prefixes: 10 minutes
CACHE_TTL_MEDIUM_PREFIX = 300   # 3-4 char prefixes: 5 minutes
CACHE_TTL_LONG_PREFIX = 120     # 5+ char prefixes: 2 minutes

CACHE_KEY_PREFIX = "suggest"

# ---------------------------------------------------------------------------
# Batch writer
# ---------------------------------------------------------------------------
BATCH_FLUSH_INTERVAL = 10       # seconds between periodic flushes
BATCH_FLUSH_THRESHOLD = 50      # flush when this many unique queries are buffered

# ---------------------------------------------------------------------------
# Trending engine
# ---------------------------------------------------------------------------
TRENDING_HALF_LIFE = 3600       # seconds (1 hour)
TRENDING_HISTORY_WEIGHT = 0.3   # weight for log(historical_count) in combined score
TRENDING_MAX_EVENTS = 1000      # max recent timestamps to keep per query
TRENDING_TOP_K = 10             # number of trending results to return

# ---------------------------------------------------------------------------
# Suggestion
# ---------------------------------------------------------------------------
SUGGESTION_LIMIT = 10           # max suggestions returned per request

# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------
METRICS_WINDOW_SIZE = 10000     # number of latency samples to keep in the sliding window

# ---------------------------------------------------------------------------
# Frontend
# ---------------------------------------------------------------------------
FRONTEND_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "frontend")
