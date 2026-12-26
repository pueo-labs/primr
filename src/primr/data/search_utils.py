"""
Web search integration and AI-driven query generation.

Supports DuckDuckGo (default, no API key needed) and Google Custom Search (optional).
Set SEARCH_PROVIDER env var to control: "auto" (default=DDG), "ddg", or "google".
"""

import os
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlparse

import requests

from primr.ai.llm import llm
from primr.config.config import (
    INITIAL_RETRY_DELAY,
    MAX_EXTERNAL_SEARCH_QUERIES,
    MAX_RETRIES,
    NUM_SEARCH_RESULTS,
    SEARCH_API_KEY,
    SEARCH_ENGINE_ID,
)
from primr.config.env import load_primr_env
from primr.utils.circuit_breaker import CircuitBreaker
from primr.utils.logging_config import get_logger
from primr.utils.url_helpers import normalized_hostname

load_primr_env()

logger = get_logger("search")

WEBSITE_LOOKUP_MAX_INPUT_BYTES = 20_000
WEBSITE_LOOKUP_MAX_OUTPUT_TOKENS = 256

# Circuit breaker for web search
_search_circuit = CircuitBreaker(name="web_search", failure_threshold=3, reset_timeout=60)

# --- Provider detection ---
SEARCH_PROVIDER = os.environ.get("SEARCH_PROVIDER", "auto").lower().strip()

# Google keys available?
_google_api_available = bool(SEARCH_API_KEY and SEARCH_ENGINE_ID)

if SEARCH_PROVIDER == "google" and not _google_api_available:
    logger.warning(
        "SEARCH_PROVIDER=google but missing SEARCH_API_KEY or SEARCH_ENGINE_ID — falling back to DuckDuckGo"
    )


def _get_active_provider() -> str:
    """Return the active search provider name: 'ddg' or 'google'."""
    if SEARCH_PROVIDER == "google" and _google_api_available:
        return "google"
    # auto, ddg, or google-without-keys all use DDG
    return "ddg"


# User-Agent Rotation (used by Google path)
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/113.0.0.0 Safari/537.36",
    "Mozilla/5.0 (iPhone; CPU iPhone OS 15_5 like Mac OS X) AppleWebKit/537.36 (KHTML, like Gecko) Version/15.5 Mobile/15E148 Safari/537.36",
]

# Sites to exclude after search (low value for business research)
EXCLUDED_SITES = [
    # Social media
    "reddit.com",
    "quora.com",
    "facebook.com",
    "twitter.com",
    "x.com",
    "pinterest.com",
    "tiktok.com",
    "tumblr.com",
    "instagram.com",
    "youtube.com",
    "linkedin.com",
    # Job/review sites
    "glassdoor.com",
    "indeed.com",
    "yelp.com",
    "tripadvisor.com",
    # Reference (often outdated)
    "wikipedia.org",
    # Support/forums (not news)
    "support.",
    "help.",
    "community.",
    "forum.",
    "answers.",
]

# Model-written encyclopedia domains are labeled as model_synthesis rather than
# silently treated as independent third-party coverage.
MODEL_WRITTEN_SITES: frozenset[str] = frozenset({"grokipedia.com"})

# General web engines supported by ddgs, excluding Wikipedia and Grokipedia.
GENERAL_SEARCH_ENGINES: tuple[str, ...] = (
    "duckduckgo",
    "brave",
    "yahoo",
    "startpage",
    "mojeek",
)

SearchStatus = Literal["ok", "empty", "rate_limited", "timeout", "circuit_open", "error"]
_DEGRADED_SEARCH_STATUSES: frozenset[str] = frozenset(
    {"rate_limited", "timeout", "circuit_open", "error"}
)


@dataclass(frozen=True)
class SearchOutcome:
    """Typed outcome for a single search query or connectivity probe."""

    status: SearchStatus
    results: list[dict[str, Any]]
    count: int
    engines: tuple[str, ...] = ()
    model_written_count: int = 0
    error: str | None = None

    @property
    def is_degraded(self) -> bool:
        return self.status in _DEGRADED_SEARCH_STATUSES


@dataclass
class SearchOutcomeSummary:
    """Thread-safe, body-free aggregate of typed search outcomes for one run."""

    counts_by_status: dict[str, int] = field(default_factory=dict)
    engines_used: list[str] = field(default_factory=list)
    total_queries: int = 0
    degraded_queries: int = 0
    model_written_hits: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def record(self, outcome: SearchOutcome) -> None:
        with self._lock:
            self.total_queries += 1
            self.counts_by_status[outcome.status] = self.counts_by_status.get(outcome.status, 0) + 1
            if outcome.is_degraded:
                self.degraded_queries += 1
            self.model_written_hits += outcome.model_written_count
            for eng in outcome.engines:
                if eng and eng not in self.engines_used:
                    self.engines_used.append(eng)

    def degraded_summary(self) -> str:
        with self._lock:
            parts = [
                f"{status}={count}"
                for status in ("rate_limited", "timeout", "circuit_open", "error")
                if (count := self.counts_by_status.get(status, 0)) > 0
            ]
        return ", ".join(parts)

    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            return {
                "total_queries": self.total_queries,
                "degraded_queries": self.degraded_queries,
                "counts_by_status": dict(self.counts_by_status),
                "engines_used": list(self.engines_used),
                "model_written_hits": self.model_written_hits,
            }


def is_model_written_search_url(url: str) -> bool:
    """Return True when the URL belongs to a known model-written encyclopedia."""
    host = normalized_hostname(url, strip_www=True)
    if not host:
        return False
    return any(host == site or host.endswith(f".{site}") for site in MODEL_WRITTEN_SITES)


def _ddgs_exception_is_empty(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "no results" in msg or "empty" in msg


def _is_excluded_search_url(url: str) -> bool:
    """Return True when the URL's host matches an excluded domain or subdomain prefix."""
    host = normalized_hostname(url, strip_www=True)
    if not host:
        return False
    for site in EXCLUDED_SITES:
        if site.endswith("."):
            if host.startswith(site):
                return True
        elif host == site or host.endswith(f".{site}"):
            return True
    return False


def generate_search_queries(
    company_name: str | None,
    website: str | None,
    section_name: str,
    context_snippet: Any = None,
) -> list[str]:
    """
    Uses LLM to generate search queries for business research.
    """
    from primr.utils.content_sanitizer import fence_untrusted

    context_text = (
        f"Here's what we already know:\n{fence_untrusted('COMPANY_CONTEXT', str(context_snippet))}"
        if context_snippet
        else ""
    )

    prompt = f"""
You are assisting in researching {company_name} for a professional business report.

We need more information on: {section_name}.

{context_text}

- Keep the search queries concise and effective.
- Do NOT use quotes or OR statements.
- Just return a list of three plain, direct Google-style search queries.
"""

    response = llm(prompt.strip(), model_type="research", streaming=False).strip()
    raw_queries = [line.strip("1234567890.- ") for line in response.split("\n") if line.strip()]

    cleaned_queries = []
    for q in raw_queries:
        q = q.replace('"', "")
        if " OR " in q.upper():
            parts = [part.strip() for part in q.split(" OR ")]
            cleaned_queries.extend(parts)
        else:
            cleaned_queries.append(q.strip())

    if not any("news" in q.lower() for q in cleaned_queries):
        cleaned_queries.append(f"{company_name} news")

    return cleaned_queries[:3] if cleaned_queries else [f"{company_name} {section_name} insights"]


def generate_external_search_queries(
    company_name: str | None,
    website: str | None = None,
    max_queries: int = MAX_EXTERNAL_SEARCH_QUERIES,
) -> list[str]:
    """Generate diverse search queries for external company intelligence.

    Unlike generate_search_queries() which targets a specific report section,
    this generates broad queries covering multiple angles of company research
    for the scrape phase's external source gathering.

    Args:
        company_name: Name of the company to research. ``None`` is tolerated
            and rendered as an empty placeholder in the prompt.
        website: Optional company website URL for context.

    Returns:
        List of up to max_queries search queries covering news, funding, tech,
        leadership, competitive landscape, industry analysis, and financials.
    """
    company_name = company_name or ""
    domain = ""
    domain_hint = ""
    if website:
        domain = normalized_hostname(website, strip_www=True)
        domain_hint = f"\nTheir website is: {domain}"

    max_queries = max(1, max_queries)
    current_year = datetime.now().year

    prompt = f"""Generate {max_queries} web search queries to research {company_name} for a business intelligence brief.{domain_hint}

Cover these angles:
- Recent news, press releases, announcements
- Funding, acquisitions, partnerships
- Technology stack, digital transformation, IT strategy
- Leadership team, CEO, executive bios, board of directors
- Competitive landscape, market position
- Industry analysis, analyst coverage, industry outlook and trends
- Financial performance, revenue, earnings, investor relations
- Industry regulatory changes upcoming legislation affecting their sector
- Executive interviews, conference presentations, earnings calls

Rules:
- One query per line, no numbering
- Plain Google-style queries, no quotes or OR operators
- Include the company name in each query
- Make queries specific enough to find high-quality sources
- Include at least 3 queries specifically focused on latest updates and announcements
- Include at least 2 queries specifically about industry trends and outlook
- Include at least 1 query about executives, board members, or leadership team"""

    try:
        response = llm(prompt.strip(), model_type="fast", streaming=False).strip()
        raw_queries = [
            line.strip() for line in response.split("\n") if line.strip() and len(line.strip()) > 5
        ]
    except Exception as e:
        logger.warning(f"LLM query generation failed: {e}")
        raw_queries = []

    # Normalize and deduplicate LLM output
    llm_queries: list[str] = []
    seen_queries: set[str] = set()
    for line in raw_queries:
        cleaned = line.strip("1234567890.- ").replace('"', "").replace(" OR ", " ")
        if company_name.lower() not in cleaned.lower():
            cleaned = f"{company_name} {cleaned}".strip()
        key = cleaned.lower()
        if cleaned and key not in seen_queries:
            seen_queries.add(key)
            llm_queries.append(cleaned)

    # Force a recency lane so each run includes current-event coverage.
    recency_queries = [
        f"{company_name} latest news {current_year}",
        f"{company_name} press release {current_year}",
        f"{company_name} announcements {current_year}",
        f"{company_name} partnerships acquisitions {current_year}",
    ]
    if domain:
        recency_queries.append(f"{company_name} {domain} newsroom")

    coverage_fallbacks = [
        f"{company_name} leadership executive team",
        f"{company_name} financial performance revenue earnings",
        f"{company_name} industry outlook trends",
        f"{company_name} analyst coverage market position",
    ]

    combined = recency_queries + llm_queries + coverage_fallbacks
    final_queries: list[str] = []
    final_seen: set[str] = set()

    for query in combined:
        key = query.lower().strip()
        if not key or key in final_seen:
            continue
        final_seen.add(key)
        final_queries.append(query.strip())
        if len(final_queries) >= max_queries:
            break

    return final_queries


# =============================================================================
# DuckDuckGo search (default provider)
# =============================================================================


def _search_ddg_with_outcome(
    query: str,
    company_name: str | None,
    website: str | None,
    num_results: int = NUM_SEARCH_RESULTS,
    *,
    backend: str | None = None,
) -> SearchOutcome:
    """Search using pinned general engines via ddgs and return a typed outcome."""
    from ddgs import DDGS
    from ddgs.exceptions import DDGSException, RatelimitException, TimeoutException

    selected_backend = backend or ",".join(GENERAL_SEARCH_ENGINES)
    engines = tuple(part.strip() for part in selected_backend.split(",") if part.strip())

    if not _search_circuit.can_execute():
        logger.warning("Search circuit breaker open, skipping search")
        return SearchOutcome(
            status="circuit_open",
            results=[],
            count=0,
            engines=engines,
            error="circuit breaker open",
        )

    formatted_query = f"{company_name or ''} {query}".strip()

    # Extract company domain for post-filtering (DDG has no -site: operator)
    company_domain = None
    if website:
        company_domain = normalized_hostname(website, strip_www=True)

    try:
        # Small delay to be polite to search backends
        time.sleep(0.5)

        results = DDGS().text(
            formatted_query,
            max_results=min(num_results + 5, 20),
            backend=selected_backend,
        )

        structured_results: list[dict[str, Any]] = []
        model_written_count = 0
        for item in results:
            url = item.get("href", "").strip()
            title = item.get("title", "No Title").strip()

            # Exclude low-value sites using host boundary matching (not raw substring)
            if _is_excluded_search_url(url):
                continue

            # Exclude company's own domain
            if company_domain:
                result_domain = normalized_hostname(url, strip_www=True)
                if result_domain == company_domain or result_domain.endswith(f".{company_domain}"):
                    continue

            entry: dict[str, Any] = {"title": title, "url": url}
            if is_model_written_search_url(url):
                entry["source_class"] = "model_synthesis"
                model_written_count += 1
            structured_results.append(entry)

            if len(structured_results) >= num_results:
                break

        # Record success even with empty results -- the API call worked fine,
        # we just got no matches. Don't penalize the circuit for that.
        _search_circuit.record_success()
        if structured_results:
            logger.debug(
                f"DDG: Found {len(structured_results)} results for '{formatted_query[:50]}'"
            )
            return SearchOutcome(
                status="ok",
                results=structured_results,
                count=len(structured_results),
                engines=engines,
                model_written_count=model_written_count,
            )

        return SearchOutcome(
            status="empty",
            results=[],
            count=0,
            engines=engines,
            model_written_count=0,
        )

    except RatelimitException as e:
        logger.warning("DuckDuckGo rate limited, backing off")
        _search_circuit.record_failure()
        return SearchOutcome(
            status="rate_limited", results=[], count=0, engines=engines, error=str(e)
        )
    except TimeoutException as e:
        logger.warning("DuckDuckGo search timed out")
        _search_circuit.record_failure()
        return SearchOutcome(status="timeout", results=[], count=0, engines=engines, error=str(e))
    except DDGSException as e:
        if _ddgs_exception_is_empty(e):
            _search_circuit.record_success()
            return SearchOutcome(status="empty", results=[], count=0, engines=engines, error=str(e))
        logger.warning(f"DuckDuckGo search error: {e}")
        _search_circuit.record_failure()
        return SearchOutcome(status="error", results=[], count=0, engines=engines, error=str(e))


def _search_ddg(
    query: str,
    company_name: str | None,
    website: str | None,
    num_results: int = NUM_SEARCH_RESULTS,
) -> list[dict[str, Any]]:
    """Search using DuckDuckGo via the ddgs library."""
    return _search_ddg_with_outcome(query, company_name, website, num_results).results


def probe_search_engine(query: str = "test") -> SearchOutcome:
    """Probe pinned general engines one by one so the answering engine is named."""
    from ddgs import DDGS
    from ddgs.exceptions import DDGSException, RatelimitException, TimeoutException

    last_outcome: SearchOutcome = SearchOutcome(status="empty", results=[], count=0)
    for engine in GENERAL_SEARCH_ENGINES:
        try:
            results = DDGS().text(query, max_results=1, backend=engine)
        except RatelimitException as exc:
            last_outcome = SearchOutcome(
                status="rate_limited", results=[], count=0, engines=(engine,), error=str(exc)
            )
            continue
        except TimeoutException as exc:
            last_outcome = SearchOutcome(
                status="timeout", results=[], count=0, engines=(engine,), error=str(exc)
            )
            continue
        except DDGSException as exc:
            status: SearchStatus = "empty" if _ddgs_exception_is_empty(exc) else "error"
            last_outcome = SearchOutcome(
                status=status, results=[], count=0, engines=(engine,), error=str(exc)
            )
            continue
        except Exception as exc:
            return SearchOutcome(
                status="error",
                results=[],
                count=0,
                engines=(engine,),
                error=f"{type(exc).__name__}: {exc}",
            )
        if results:
            return SearchOutcome(
                status="ok", results=list(results), count=len(results), engines=(engine,)
            )
        last_outcome = SearchOutcome(status="empty", results=[], count=0, engines=(engine,))
    return last_outcome


# =============================================================================
# Google Custom Search (optional provider)
# =============================================================================


def _search_google_with_outcome(
    query: str,
    company_name: str | None,
    website: str | None,
    num_results: int = NUM_SEARCH_RESULTS,
) -> SearchOutcome:
    """Performs a structured Google search and returns a typed outcome."""
    if not _google_api_available:
        logger.error("Google Search API not available - missing SEARCH_API_KEY or SEARCH_ENGINE_ID")
        return SearchOutcome(
            status="error",
            results=[],
            count=0,
            engines=("google",),
            error="missing SEARCH_API_KEY or SEARCH_ENGINE_ID",
        )

    if not _search_circuit.can_execute():
        logger.warning("Search circuit breaker open, skipping search")
        return SearchOutcome(
            status="circuit_open",
            results=[],
            count=0,
            engines=("google",),
            error="circuit breaker open",
        )

    formatted_query = f"{company_name or ''} {query}".strip()
    if website:
        domain = normalized_hostname(website, strip_www=True)
        if domain:
            formatted_query += f" -site:{domain}"

    search_url = "https://www.googleapis.com/customsearch/v1"
    params: dict[str, str | int | None] = {
        "q": formatted_query,
        "key": SEARCH_API_KEY,
        "cx": SEARCH_ENGINE_ID,
        "num": min(num_results, 10),
    }

    retry_delay = INITIAL_RETRY_DELAY
    attempt = 0
    last_status: SearchStatus = "error"
    last_error: str | None = None

    while attempt < MAX_RETRIES:
        try:
            response = requests.get(search_url, params=params, timeout=15)
            response.raise_for_status()
            search_results = response.json()

            if "items" not in search_results or not search_results["items"]:
                logger.debug("No items in API response, retrying with fallback")
                fallback_query = (
                    f"{company_name or ''} {query}".strip().replace('"', "").replace(" OR ", " ")
                )
                params["q"] = fallback_query
                attempt += 1
                time.sleep(retry_delay)
                retry_delay *= 2
                last_status = "empty"
                continue

            structured_results: list[dict[str, Any]] = []
            model_written_count = 0
            for item in search_results["items"]:
                url = item.get("link", "").strip()
                title = item.get("title", "No Title").strip()

                if _is_excluded_search_url(url):
                    continue

                entry: dict[str, Any] = {"title": title, "url": url}
                if is_model_written_search_url(url):
                    entry["source_class"] = "model_synthesis"
                    model_written_count += 1
                structured_results.append(entry)

            if structured_results:
                logger.debug(f"Found {len(structured_results)} search results")
                _search_circuit.record_success()
                return SearchOutcome(
                    status="ok",
                    results=structured_results,
                    count=len(structured_results),
                    engines=("google",),
                    model_written_count=model_written_count,
                )
            logger.debug("Search API returned items but all were excluded by domain filter")
            _search_circuit.record_success()
            return SearchOutcome(status="empty", results=[], count=0, engines=("google",))

        except requests.exceptions.Timeout as e:
            last_status = "timeout"
            last_error = str(e)
            logger.warning("API request timed out: %s", e)
            time.sleep(retry_delay)
            retry_delay *= 2
        except requests.exceptions.RequestException as e:
            from primr.utils.security import mask_sensitive_data

            last_status = (
                "rate_limited" if getattr(e.response, "status_code", None) == 429 else "error"
            )
            last_error = mask_sensitive_data(str(e))
            logger.warning("API request failed: %s", last_error)
            time.sleep(retry_delay)
            retry_delay *= 2

        attempt += 1

    # Only record a single failure after exhausting all retries
    logger.debug("All searches failed")
    _search_circuit.record_failure()
    return SearchOutcome(
        status=last_status, results=[], count=0, engines=("google",), error=last_error
    )


def _search_google(
    query: str,
    company_name: str | None,
    website: str | None,
    num_results: int = NUM_SEARCH_RESULTS,
) -> list[dict[str, Any]]:
    """Performs a structured Google search using the Custom Search API."""
    return _search_google_with_outcome(query, company_name, website, num_results).results


# =============================================================================
# Public API -- dispatches to active provider
# =============================================================================


def search_web_with_outcome(
    query: str,
    company_name: str | None,
    website: str | None,
    num_results: int = NUM_SEARCH_RESULTS,
) -> SearchOutcome:
    """Search the web using the active provider and return a typed outcome."""
    provider = _get_active_provider()
    if provider == "google":
        return _search_google_with_outcome(query, company_name, website, num_results)
    return _search_ddg_with_outcome(query, company_name, website, num_results)


def search_web(
    query: str,
    company_name: str | None,
    website: str | None,
    num_results: int = NUM_SEARCH_RESULTS,
) -> list[dict[str, Any]]:
    """
    Search the web using the active provider.

    Returns list of dicts with 'title' and 'url' keys.
    Provider is determined by SEARCH_PROVIDER env var:
      - "auto" (default) or "ddg": DuckDuckGo / pinned general engines (no API key needed)
      - "google": legacy Google Custom Search (retires 2027-01-01)
    """
    provider = _get_active_provider()
    if provider == "google":
        return _search_google(query, company_name, website, num_results)
    return _search_ddg(query, company_name, website, num_results)


# Backward compatibility alias
search_google = search_web


def active_search_cost_per_query() -> float:
    """Per-query billing rate for the active search provider.

    DDG (the default) is free; only Google Custom Search bills per query.
    Usage records price searches with this rate so free-provider runs do
    not persist phantom search cost into the history that feeds estimates.
    """
    from primr.config.models import SEARCH_COST_PER_QUERY

    return SEARCH_COST_PER_QUERY if _get_active_provider() == "google" else 0.0


def _truncate_utf8(value: str, byte_limit: int) -> str:
    """Return text truncated to a valid UTF-8 byte boundary."""
    return value.encode()[: max(0, byte_limit)].decode("utf-8", errors="ignore")


def _fence_within_budget(label: str, text: str, byte_budget: int) -> bytes:
    """Truncate raw untrusted text BEFORE fencing so the closing fence stays intact."""
    if not text or not text.strip() or byte_budget <= 0:
        return b""
    from primr.utils.content_sanitizer import fence_untrusted

    overhead = len(fence_untrusted(label, "x").encode()) - 1
    raw_budget = byte_budget - overhead
    if raw_budget <= 0:
        return b""
    fenced = fence_untrusted(label, _truncate_utf8(text, raw_budget)).encode()
    if len(fenced) > byte_budget:
        excess = len(fenced) - byte_budget
        raw_budget = max(0, raw_budget - excess - 16)
        if raw_budget <= 0:
            return b""
        fenced = fence_untrusted(label, _truncate_utf8(text, raw_budget)).encode()
        if len(fenced) > byte_budget:
            return b""
    return fenced


def build_website_lookup_prompt(
    company_name: str,
    context_hint: str,
    results_text: str,
) -> str:
    """Build the bounded prompt priced by batch enrichment planning."""
    header = f'What is the official corporate website for "{company_name}"?\n'.encode()
    suffix = b"""

Instructions:
- Return ONLY the root domain URL (e.g. https://example.com/).
- If the company has rebranded, return the CURRENT website.
- Do not return news sites, directories, government pages, or social media.
- If you truly cannot determine the website, return NONE.
- Return only the URL, nothing else."""
    if len(header) + len(suffix) >= WEBSITE_LOOKUP_MAX_INPUT_BYTES:
        safe_name = _truncate_utf8(company_name, 1_000)
        header = f'What is the official corporate website for "{safe_name}"?\n'.encode()

    remaining = WEBSITE_LOOKUP_MAX_INPUT_BYTES - len(header) - len(suffix)
    context_bytes = _fence_within_budget(
        "COMPANY_CONTEXT", context_hint, min(remaining // 3, 5_000)
    )
    remaining -= len(context_bytes)
    results_prefix = b"\nHere are web search results that may help:\n"
    result_budget = max(0, remaining - len(results_prefix))
    result_bytes = _fence_within_budget("WEB_SEARCH_RESULTS", results_text, result_budget)
    prompt = header + context_bytes + results_prefix + result_bytes + suffix
    if len(prompt) > WEBSITE_LOOKUP_MAX_INPUT_BYTES:
        raise AssertionError("Website lookup prompt exceeded its governed byte limit")
    return prompt.decode()


def lookup_company_website(
    company_name: str,
    context: dict | None = None,
    *,
    model: str | None = None,
    retries: int | None = None,
    allow_failover: bool = True,
) -> str | None:
    """
    Search DDG for a company, then use an LLM to pick the correct homepage URL.

    DDG provides candidate results; the LLM identifies which domain is the
    company's actual website using the company name plus any extra context
    (industry, revenue, location, etc.) to disambiguate.

    Args:
        company_name: Name of the company to look up
        context: Optional dict of extra info about the company from the
                 source spreadsheet (e.g. {"industry": "Utilities",
                 "Annual Revenue": "$2B"})
        model: Optional exact model override for a governed caller.
        retries: Optional provider retry count.
        allow_failover: Whether a routed xAI call may use another provider.

    Returns:
        Root domain URL (e.g. https://enbridge.com/) or None
    """
    from ddgs import DDGS
    from ddgs.exceptions import DDGSException

    # Build context hint from spreadsheet columns.
    # The caller already filters to only useful context columns (via _ColumnMap),
    # so we pass everything we receive.
    context_hint = ""
    context_for_query = ""

    # Keywords in column names that help narrow the DDG search
    _query_keywords = {"industry", "sector", "region", "country", "state", "location"}

    if context:
        query_parts = []
        llm_parts = []
        for k, v in context.items():
            if not v or str(v).lower() == "nan":
                continue
            llm_parts.append(f"{k}: {v}")
            if any(kw in k.lower() for kw in _query_keywords):
                query_parts.append(str(v))

        if query_parts:
            context_for_query = " " + " ".join(query_parts)
        if llm_parts:
            context_hint = "\nAdditional info about the company:\n" + "\n".join(
                f"  - {p}" for p in llm_parts
            )

    try:
        time.sleep(0.5)
        query_company = company_name[:200]
        query_context = context_for_query[:300]
        query = f"{query_company}{query_context} official website"
        results = list(DDGS().text(query, max_results=10))

        # Build a numbered list of search results for the LLM
        result_lines = []
        for i, item in enumerate(results or [], 1):
            title = item.get("title", "").strip()
            url = item.get("href", "").strip()
            if url:
                result_lines.append(f"{i}. {title} — {url}")

        results_text = "\n".join(result_lines) if result_lines else "(no search results)"

        prompt = build_website_lookup_prompt(company_name, context_hint, results_text)

        response = llm(
            prompt,
            model_type="fast",
            streaming=False,
            model=model,
            max_tokens=WEBSITE_LOOKUP_MAX_OUTPUT_TOKENS,
            retries=retries,
            allow_failover=allow_failover,
        ).strip()

        # Validate the response looks like a safe public http(s) URL
        if response.upper() == "NONE" or not response.startswith(("http://", "https://")):
            return None

        # Normalize to root domain and reject credentials / unsafe hosts
        parsed = urlparse(response)
        if (
            parsed.scheme.lower() not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
        ):
            return None
        host = parsed.hostname
        port_part = f":{parsed.port}" if parsed.port else ""
        url = f"{parsed.scheme.lower()}://{host}{port_part}/"
        from primr.utils.security import is_safe_url

        is_safe, _reason = is_safe_url(url)
        if not is_safe:
            logger.warning("Rejected unsafe website lookup URL for '%s'", company_name)
            return None
        logger.debug(f"LLM identified website for '{company_name}': {url}")
        return url

    except DDGSException as e:
        logger.warning(f"DDG lookup failed for '{company_name}': {e}")
    except Exception as e:
        logger.warning(f"Website lookup failed for '{company_name}': {e}")

    return None


if __name__ == "__main__":
    # CLI Testing Mode
    company = input("\nEnter company name: ").strip()
    website = input("Enter company website (optional): ").strip()
    report_section = input("Enter research focus: ").strip()

    if not company or not report_section:
        print("Missing input. Exiting.")
        raise SystemExit(1)

    print(f"\nUsing search provider: {_get_active_provider()}")
    queries = generate_search_queries(company, website, report_section)

    for query in queries:
        print(f"\nQuery: {query}")
        results = search_web(query, company, website)

        if results:
            print("Results:")
            for i, result in enumerate(results, 1):
                print(f"  {i}. {result['title']} - {result['url']}")
        else:
            print("No results found.")
