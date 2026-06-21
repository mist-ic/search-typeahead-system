/* ==========================================================================
   Search Typeahead - Client-Side Application
   ========================================================================== */

const API_BASE = 'http://localhost:8000';
const DEBOUNCE_MS = 300;

// ---------------------------------------------------------------------------
// State
// ---------------------------------------------------------------------------

let debounceTimer = null;
let selectedIndex = -1;
let currentSuggestions = [];
let rankingMode = 'trending';
let statsInterval = null;
let trendingInterval = null;

// ---------------------------------------------------------------------------
// DOM Elements
// ---------------------------------------------------------------------------

const searchInput = document.getElementById('search-input');
const suggestionsList = document.getElementById('suggestions-list');
const loadingIndicator = document.getElementById('loading-indicator');
const searchResult = document.getElementById('search-result');
const btnBasic = document.getElementById('btn-basic');
const btnTrending = document.getElementById('btn-trending');
const trendingList = document.getElementById('trending-list');
const statsToggle = document.getElementById('stats-toggle');
const statsContent = document.getElementById('stats-content');
const statsIcon = document.getElementById('stats-icon');
const toast = document.getElementById('toast');

// ---------------------------------------------------------------------------
// Utility functions
// ---------------------------------------------------------------------------

function formatCount(n) {
    return Number(n).toLocaleString();
}

function showToast(message, duration) {
    duration = duration || 3000;
    toast.textContent = message;
    toast.hidden = false;
    setTimeout(function () {
        toast.hidden = true;
    }, duration);
}

function showLoading() {
    loadingIndicator.hidden = false;
}

function hideLoading() {
    loadingIndicator.hidden = true;
}

// ---------------------------------------------------------------------------
// Debounced suggestion fetch
// ---------------------------------------------------------------------------

searchInput.addEventListener('input', function () {
    clearTimeout(debounceTimer);
    var query = searchInput.value.trim();

    if (!query) {
        hideSuggestions();
        return;
    }

    debounceTimer = setTimeout(function () {
        fetchSuggestions(query);
    }, DEBOUNCE_MS);
});

async function fetchSuggestions(query) {
    showLoading();
    try {
        var url = API_BASE + '/suggest?q=' + encodeURIComponent(query) + '&ranking=' + rankingMode;
        var res = await fetch(url);
        if (!res.ok) throw new Error('API error: ' + res.status);
        var data = await res.json();
        currentSuggestions = data.suggestions || [];
        renderSuggestions(currentSuggestions);
    } catch (err) {
        console.error('Failed to fetch suggestions:', err);
        renderError();
    } finally {
        hideLoading();
    }
}

// ---------------------------------------------------------------------------
// Render suggestions
// ---------------------------------------------------------------------------

function renderSuggestions(suggestions) {
    selectedIndex = -1;
    suggestionsList.innerHTML = '';

    if (suggestions.length === 0) {
        suggestionsList.innerHTML = '<li class="no-results">No results found</li>';
        suggestionsList.hidden = false;
        return;
    }

    suggestions.forEach(function (item, index) {
        var li = document.createElement('li');
        li.dataset.index = index;

        var querySpan = document.createElement('span');
        querySpan.className = 'suggestion-query';
        querySpan.textContent = item.query;

        var rightSide = document.createElement('span');
        rightSide.style.display = 'flex';
        rightSide.style.alignItems = 'center';

        var countSpan = document.createElement('span');
        countSpan.className = 'suggestion-count';
        countSpan.textContent = formatCount(item.count);
        rightSide.appendChild(countSpan);

        if (rankingMode === 'trending' && item.trending_score > 0) {
            var scoreSpan = document.createElement('span');
            scoreSpan.className = 'suggestion-score';
            scoreSpan.textContent = item.trending_score.toFixed(1);
            rightSide.appendChild(scoreSpan);
        }

        li.appendChild(querySpan);
        li.appendChild(rightSide);

        li.addEventListener('click', function () {
            selectSuggestion(index);
        });

        suggestionsList.appendChild(li);
    });

    suggestionsList.hidden = false;
}

function renderError() {
    suggestionsList.innerHTML = '<li class="no-results">Could not load suggestions</li>';
    suggestionsList.hidden = false;
}

function hideSuggestions() {
    suggestionsList.hidden = true;
    suggestionsList.innerHTML = '';
    currentSuggestions = [];
    selectedIndex = -1;
}

// ---------------------------------------------------------------------------
// Keyboard navigation
// ---------------------------------------------------------------------------

searchInput.addEventListener('keydown', function (e) {
    var items = suggestionsList.querySelectorAll('li:not(.no-results)');

    if (e.key === 'ArrowDown') {
        e.preventDefault();
        if (selectedIndex < items.length - 1) {
            selectedIndex++;
            updateSelection(items);
        }
    } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        if (selectedIndex > 0) {
            selectedIndex--;
            updateSelection(items);
        }
    } else if (e.key === 'Enter') {
        e.preventDefault();
        if (selectedIndex >= 0 && selectedIndex < currentSuggestions.length) {
            selectSuggestion(selectedIndex);
        } else if (searchInput.value.trim()) {
            submitSearch(searchInput.value.trim());
        }
    } else if (e.key === 'Escape') {
        hideSuggestions();
        searchInput.blur();
    }
});

function updateSelection(items) {
    items.forEach(function (item, i) {
        if (i === selectedIndex) {
            item.classList.add('selected');
            item.scrollIntoView({ block: 'nearest' });
        } else {
            item.classList.remove('selected');
        }
    });
}

function selectSuggestion(index) {
    if (index >= 0 && index < currentSuggestions.length) {
        var query = currentSuggestions[index].query;
        searchInput.value = query;
        hideSuggestions();
        submitSearch(query);
    }
}

// ---------------------------------------------------------------------------
// Submit search
// ---------------------------------------------------------------------------

async function submitSearch(query) {
    try {
        var res = await fetch(API_BASE + '/search', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ query: query }),
        });
        if (!res.ok) throw new Error('Search failed: ' + res.status);
        showToast('Searched: ' + query);
    } catch (err) {
        console.error('Search submit error:', err);
        showToast('Search failed');
    }
}

// Close suggestions when clicking outside
document.addEventListener('click', function (e) {
    if (!searchInput.contains(e.target) && !suggestionsList.contains(e.target)) {
        hideSuggestions();
    }
});

// ---------------------------------------------------------------------------
// Ranking toggle
// ---------------------------------------------------------------------------

btnBasic.addEventListener('click', function () {
    rankingMode = 'basic';
    btnBasic.classList.add('active');
    btnTrending.classList.remove('active');
    // Refresh suggestions if there's a query
    if (searchInput.value.trim()) {
        fetchSuggestions(searchInput.value.trim());
    }
});

btnTrending.addEventListener('click', function () {
    rankingMode = 'trending';
    btnTrending.classList.add('active');
    btnBasic.classList.remove('active');
    if (searchInput.value.trim()) {
        fetchSuggestions(searchInput.value.trim());
    }
});

// ---------------------------------------------------------------------------
// Trending section
// ---------------------------------------------------------------------------

async function fetchTrending() {
    try {
        var res = await fetch(API_BASE + '/trending');
        if (!res.ok) throw new Error('Trending fetch failed');
        var data = await res.json();
        renderTrending(data.trending || []);
    } catch (err) {
        console.error('Trending error:', err);
    }
}

function renderTrending(items) {
    trendingList.innerHTML = '';

    if (items.length === 0) {
        trendingList.innerHTML = '<p style="color: var(--text-muted); font-size: 0.85rem;">No trending data yet</p>';
        return;
    }

    items.forEach(function (item) {
        var card = document.createElement('div');
        card.className = 'trending-card';

        var queryDiv = document.createElement('div');
        queryDiv.className = 'trending-query';
        queryDiv.textContent = item.query;
        queryDiv.title = item.query;

        var metaDiv = document.createElement('div');
        metaDiv.className = 'trending-meta';

        var countSpan = document.createElement('span');
        countSpan.textContent = formatCount(item.count) + ' views';

        var scoreSpan = document.createElement('span');
        scoreSpan.className = 'trending-score';
        scoreSpan.textContent = 'score ' + item.score.toFixed(1);

        metaDiv.appendChild(countSpan);
        metaDiv.appendChild(scoreSpan);

        card.appendChild(queryDiv);
        card.appendChild(metaDiv);

        card.addEventListener('click', function () {
            searchInput.value = item.query;
            searchInput.focus();
            fetchSuggestions(item.query);
        });

        trendingList.appendChild(card);
    });
}

// ---------------------------------------------------------------------------
// Stats panel
// ---------------------------------------------------------------------------

statsToggle.addEventListener('click', function () {
    var isHidden = statsContent.hidden;
    statsContent.hidden = !isHidden;
    statsIcon.classList.toggle('open', isHidden);

    if (isHidden) {
        fetchStats();
        statsInterval = setInterval(fetchStats, 10000);
    } else {
        clearInterval(statsInterval);
        statsInterval = null;
    }
});

async function fetchStats() {
    try {
        var res = await fetch(API_BASE + '/stats');
        if (!res.ok) throw new Error('Stats fetch failed');
        var data = await res.json();
        renderStats(data);
    } catch (err) {
        console.error('Stats error:', err);
    }
}

function renderStats(data) {
    // Cache hit rate
    var hitRate = data.cache ? data.cache.overall_hit_rate : 0;
    document.getElementById('stat-cache-hit-rate').textContent =
        (hitRate * 100).toFixed(1) + '%';

    // p95 latency
    var p95 = data.latency ? data.latency.p95 : 0;
    document.getElementById('stat-p95').textContent = p95.toFixed(1) + 'ms';

    // Batch write reduction
    var events = data.batch ? data.batch.total_search_events : 0;
    var writes = data.batch ? data.batch.total_db_writes : 0;
    var reduction = events > 0 ? ((1 - writes / events) * 100) : 0;
    document.getElementById('stat-batch-reduction').textContent =
        reduction.toFixed(0) + '%';

    // Trie size
    document.getElementById('stat-trie-size').textContent =
        formatCount(data.trie_size || 0);

    // Total searches
    document.getElementById('stat-total-searches').textContent =
        formatCount(events);

    // DB writes
    document.getElementById('stat-db-writes').textContent =
        formatCount(writes);
}

// ---------------------------------------------------------------------------
// Initialize
// ---------------------------------------------------------------------------

fetchTrending();
trendingInterval = setInterval(fetchTrending, 30000);
