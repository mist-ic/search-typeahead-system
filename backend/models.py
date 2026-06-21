"""
Pydantic models for API request validation and response serialization.
"""

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Suggestion models
# ---------------------------------------------------------------------------

class SuggestionItem(BaseModel):
    """A single suggestion entry."""
    query: str
    count: int
    trending_score: float = 0.0


class SuggestResponse(BaseModel):
    """Response for GET /suggest."""
    suggestions: list[SuggestionItem]
    source: str = Field(description="Where the result came from: 'cache' or 'trie'")
    node: str = Field(default="", description="Which cache node served this request")
    latency_ms: float = Field(description="Server-side latency in milliseconds")


# ---------------------------------------------------------------------------
# Search models
# ---------------------------------------------------------------------------

class SearchRequest(BaseModel):
    """Request body for POST /search."""
    query: str = Field(min_length=1, max_length=500)


class SearchResponse(BaseModel):
    """Response for POST /search."""
    message: str = "Searched"
    query: str = ""
    buffered: bool = True


# ---------------------------------------------------------------------------
# Cache debug models
# ---------------------------------------------------------------------------

class CacheDebugResponse(BaseModel):
    """Response for GET /cache/debug."""
    prefix: str
    hash_value: str
    assigned_node: str
    port: int
    cache_hit: bool
    cached_results: int = 0
    ttl_remaining_seconds: int = -1


# ---------------------------------------------------------------------------
# Trending models
# ---------------------------------------------------------------------------

class TrendingItem(BaseModel):
    """A single trending query."""
    query: str
    score: float
    count: int
    recent_searches: int = 0


class TrendingResponse(BaseModel):
    """Response for GET /trending."""
    trending: list[TrendingItem]


# ---------------------------------------------------------------------------
# Stats models
# ---------------------------------------------------------------------------

class CacheNodeStats(BaseModel):
    """Stats for a single cache node."""
    name: str
    hits: int = 0
    misses: int = 0
    hit_rate: float = 0.0
    keys_stored: int = 0


class CacheStats(BaseModel):
    """Aggregated cache stats."""
    total_hits: int = 0
    total_misses: int = 0
    overall_hit_rate: float = 0.0
    nodes: list[CacheNodeStats] = []


class BatchStats(BaseModel):
    """Batch writer stats."""
    total_search_events: int = 0
    total_db_writes: int = 0
    writes_saved: int = 0
    flush_count: int = 0
    buffer_size: int = 0


class LatencyStats(BaseModel):
    """Latency percentiles."""
    p50: float = 0.0
    p95: float = 0.0
    p99: float = 0.0
    count: int = 0
    avg: float = 0.0


class StatsResponse(BaseModel):
    """Response for GET /stats."""
    cache: CacheStats = CacheStats()
    batch: BatchStats = BatchStats()
    latency: LatencyStats = LatencyStats()
    trie_size: int = 0
