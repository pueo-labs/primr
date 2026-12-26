"""High-level API over Primr's modular scraping architecture."""

import os
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from primr.config.config import PROJECT_ROOT, SCRAPE_PILOT_COUNT
from primr.data.scrape_corpus import (
    ScrapePageProcessor,
    append_scrape_trace,
    apply_page_limit_and_announce,
    evaluate_homepage_access,
    extract_final_corpus,
    load_existing_raw_texts,
    load_resume_selected_links,
    persist_organization_profile,
    persist_selected_links_manifest,
    resolve_homepage_html,
    seed_homepage_content,
)
from primr.data.scrape_pilot import evaluate_scrape_pilot, pilot_validation_abort_hint

# Import from new modular scraping system
from primr.data.scraping import (
    COMMON_PAGE_PATTERNS,
    DiscoveredLink,
    RateLimitConfig,
    RateLimiter,
    ScrapeCache,
    ScrapeOrchestrator,
)
from primr.data.scraping import (
    extract_links_from_html as _extract_links_from_html_new,
)
from primr.data.scraping import (
    normalize_url as normalize_url_new,
)
from primr.data.scraping.discovery import is_probably_content_url
from primr.data.scraping.org_profile import classify_organization_type
from primr.data.scraping.tier_registry import get_available_tiers
from primr.utils import url_helpers as url_tools
from primr.utils.console import console
from primr.utils.logging_config import get_logger

logger = get_logger("scrape")


def _env_truthy(name: str) -> bool:
    return os.getenv(name, "0").lower() in {"1", "true", "yes"}


_USEFUL_SINGLE_SEGMENT_PATHS = {
    "about",
    "team",
    "news",
    "press",
    "blog",
    "careers",
    "jobs",
    "contact",
    "leadership",
    "programs",
    "services",
    "products",
    "solutions",
    "platform",
    "resources",
    "faq",
    "support",
    "help",
    "docs",
    "documentation",
    "ir",
}


def _looks_like_low_signal_wrapper_url(url: str, website: str) -> bool:
    """Drop bare wrapper paths like /acme or /fdc when they mirror the host label."""
    try:
        parsed_url = urlparse(url)
    except ValueError:
        return False

    path_parts = [part for part in parsed_url.path.lower().split("/") if part]
    if len(path_parts) != 1:
        return False

    segment = path_parts[0]
    if segment in _USEFUL_SINGLE_SEGMENT_PATHS or "-" in segment:
        return False

    host_labels = url_tools.normalized_hostname(website, strip_www=True).split(".")
    return segment in host_labels[:2]


def _filter_selected_urls(urls: list[str], website: str) -> list[str]:
    """Drop obvious non-content URLs before they count toward the scrape set."""
    filtered: list[str] = []
    homepage_normalized = normalize_url(website)
    for url in urls:
        normalized = normalize_url(url)
        if normalized == homepage_normalized:
            logger.debug("Dropping homepage self-link from scrape set: %s", url)
            continue
        if not is_probably_content_url(url):
            logger.debug("Dropping non-content URL from scrape set: %s", url)
            continue
        if _looks_like_low_signal_wrapper_url(url, website):
            logger.debug("Dropping low-signal wrapper URL from scrape set: %s", url)
            continue
        filtered.append(url)
    return filtered


def out_step(msg: object) -> None:
    console.step(msg)


def out_ok(msg: str = "", show_time: bool = True) -> None:
    console.ok(msg, show_time=show_time)


def out_warn(msg: object) -> None:
    console.warn(msg)


def out_err(msg: object) -> None:
    console.error(msg)


def out_info(msg: object) -> None:
    console.info(msg)


def out_progress(current: int, total: int, msg: str = "") -> None:
    console.progress(current, total, msg)


def out_progress_done() -> None:
    console.progress_done()


# =============================================================================
# Caching Setup
# =============================================================================

CACHE_DIR = Path(PROJECT_ROOT) / "logs" / "scrape_cache"
CACHE_DIR.mkdir(parents=True, exist_ok=True)


# =============================================================================
# Fallback content helper (used when origin is fully blocked)
# =============================================================================


def _collect_fallback_content(
    company_name: str,
    website: str,
    raw_folder: str | None = None,
    append_trace: Callable[[str, str, str], None] | None = None,
    allow_grok_surrogate: bool = True,
) -> dict[str, str]:
    """
    Gather content from public-data fallbacks when the origin host is blocked.

    Fires Wayback / subdomain / EDGAR / Wikipedia in parallel and returns a
    url -> text dict compatible with fetch_web_content's output shape.

    Writes recovered pages to raw_folder for downstream inspection.
    """
    from primr.data.fallback_sources import gather_fallback_content

    wayback_candidates = [
        website.rstrip("/") + path
        for path in (
            "/",
            "/about",
            "/about-us",
            "/our-story",
            "/company",
            "/company/overview",
            "/history",
            "/our-history",
            "/leadership",
            "/sustainability",
            "/responsibility",
            "/investors",
            "/investor-relations",
        )
    ]

    from primr.utils.model_policy import model_calls_disabled

    grok_urls: list[str] | None = None
    surrogate_disabled = _env_truthy("PRIMR_DISABLE_GROK_SURROGATE")
    surrogate_enabled = _env_truthy("PRIMR_ENABLE_GROK_SURROGATE")
    if (
        allow_grok_surrogate
        and surrogate_enabled
        and not surrogate_disabled
        and not model_calls_disabled()
    ):
        grok_urls = [
            website.rstrip("/") + path for path in ("/about", "/our-story", "/leadership")
        ][:3]

    pages = gather_fallback_content(
        company_name=company_name,
        website=website,
        wayback_urls=wayback_candidates,
        grok_surrogate_urls=grok_urls,
        timeout_per_source=90.0,
    )

    if not pages:
        return {}

    result: dict[str, str] = {}
    for idx, page in enumerate(pages, start=1):
        text = page.content.strip()
        if not text:
            continue
        result[page.url] = text

        if append_trace is not None:
            append_trace(
                "FALLBACK_OK",
                page.url,
                f"source={page.source} chars={len(text)} title={(page.title or '')[:60]}",
            )

        if raw_folder:
            try:
                safe_source = page.source.replace("/", "_")
                raw_file = os.path.join(raw_folder, f"fb_{idx:02d}_{safe_source}.txt")
                with open(raw_file, "w", encoding="utf-8") as f:
                    f.write(f"URL: {page.url}\n")
                    f.write(f"Source: {page.source}\n")
                    f.write(f"Title: {page.title or ''}\n")
                    f.write(f"Length: {len(text)} chars\n")
                    f.write("-" * 60 + "\n\n")
                    f.write(text)
            except Exception as e:
                logger.warning("Failed to save fallback raw file: %s", e)

    return result


# Global orchestrator instance (lazy initialized)
_orchestrator: ScrapeOrchestrator | None = None


_external_orchestrator: ScrapeOrchestrator | None = None


def get_external_orchestrator(
    enable_vision: bool = False,
) -> ScrapeOrchestrator:
    """Orchestrator used for external / validation source scrapes.

    External sources are web-search results we're assessing, not the primary
    company target. They should never trigger a visible-browser popup — if a
    search hit is behind Kasada we just skip it and move on. This orchestrator
    omits the Patchright stealth tier entirely to guarantee no popup happens
    during discovery/validation passes.
    """
    global _external_orchestrator
    if _external_orchestrator is not None:
        return _external_orchestrator

    tiers = get_available_tiers()
    enable_drission = _env_truthy("PRIMR_ENABLE_DRISSION")
    excluded = {"patchright"}
    if not enable_drission:
        excluded.update({"drissionpage", "drissionpage_stealth"})
    tiers = [t for t in tiers if t.name not in excluded]

    _external_orchestrator = ScrapeOrchestrator(
        tiers=tiers,
        cache=ScrapeCache(cache_dir=str(CACHE_DIR)),
        rate_limiter=RateLimiter(RateLimitConfig(per_host_requests_per_minute=30)),
        enable_vision=enable_vision,
        max_page_time=30.0,  # external sources: don't spend long per URL
        delay_between_tiers=(0.3, 1.0),
        use_cache=False,
        circuit_breaker_threshold=3,
    )
    return _external_orchestrator


def enable_scrape_tracing(company_name: str, enable_vision: bool = True) -> None:
    """Attach a fresh per-run TraceLogger to both orchestrator singletons.

    Called at the start of each site-corpus build so per-tier attempts,
    latencies, and content metrics land in ``logs/scrape_traces/`` for
    ``primr doctor --scraper-stats``. Best-effort: tracing must never block
    a run (e.g. an unwritable logs dir on a locked-down machine).
    """
    from primr.data.scraping.trace import TraceLogger

    try:
        trace_logger = TraceLogger(company_name)
    except Exception as e:
        logger.warning("Scrape tracing disabled (could not create trace file): %s", e)
        return

    get_orchestrator(enable_vision=enable_vision).trace_logger = trace_logger
    get_external_orchestrator().trace_logger = trace_logger


def get_orchestrator(
    enable_vision: bool = True,
    use_cache: bool = False,
) -> ScrapeOrchestrator:
    """Get or create the global scrape orchestrator.

    Args:
        enable_vision: Enable vision tier for image-heavy pages (default: True)
        use_cache: Use cached content (default: False for fresh data)
    """
    global _orchestrator

    if _orchestrator is None:
        tiers = get_available_tiers()
        enable_drission = _env_truthy("PRIMR_ENABLE_DRISSION")
        if not enable_drission:
            tiers = [t for t in tiers if t.name not in {"drissionpage", "drissionpage_stealth"}]
        _orchestrator = ScrapeOrchestrator(
            tiers=tiers,
            cache=ScrapeCache(cache_dir=str(CACHE_DIR)),
            rate_limiter=RateLimiter(
                RateLimitConfig(
                    per_host_requests_per_minute=30,  # Tokens refill every 2s; actual scrapes take 2-15s
                    base_delay_seconds=0.5,  # Reduced jitter when rate-limited (0-0.5s vs 0-1.5s)
                )
            ),
            enable_vision=enable_vision,
            max_page_time=45.0,  # Allow time for quality content - we want the data
            delay_between_tiers=(0.3, 1.0),  # Avg 0.65s between failed tiers (was 1-3s)
            use_cache=use_cache,
            circuit_breaker_threshold=5,  # More lenient - sites have mixed content
        )
    elif not enable_vision:
        _orchestrator.tiers = [t for t in _orchestrator.tiers if t.name != "vision"]

    return _orchestrator


# =============================================================================
# URL Utilities
# =============================================================================


def normalize_url(url: str) -> str:
    """Normalize URL for deduplication."""
    if not url:
        return url
    return normalize_url_new(url)


def is_valid_url_string(s: str) -> bool:
    """Check if a string is a valid HTTP(S) URL."""
    try:
        parsed = urlparse(s)
        return parsed.scheme in ("http", "https") and bool(parsed.netloc)
    except (ValueError, AttributeError):
        return False


def validate_url(url: str, base_url: str | None = None) -> str | None:
    """Validate and normalize a URL."""
    if not isinstance(url, str) or len(url) < 5:
        return None
    parsed = urlparse(url)
    if not parsed.scheme:
        url = f"https://{url.lstrip('/')}"
        parsed = urlparse(url)
    return url if parsed.scheme in ("http", "https") else None


# =============================================================================
# Main Scraping Functions
# =============================================================================


def scrape_page(
    url: str,
    silent: bool = False,
    pbar: Any = None,
    use_vision: bool = False,
) -> tuple[str | None, str | None]:
    """
    Scrape a single page using tiered approach.

    Args:
        url: URL to scrape
        silent: Suppress console output
        pbar: Progress bar (unused, kept for compatibility)
        use_vision: Enable vision tier for hard-to-scrape pages

    Returns:
        Tuple of (extracted_text, tier_name) or (None, error_reason)
    """
    orchestrator = get_orchestrator(enable_vision=use_vision)

    result = orchestrator.scrape_url(url)

    if result.success:
        return result.extracted_text, result.tier
    else:
        return None, result.error


def _is_recoverable_selected_url(url: str, website: str) -> bool:
    """Allow high-value first-party recovery URLs, including PDFs."""
    try:
        parsed = urlparse(url)
    except ValueError:
        return False

    normalized = normalize_url(url)
    if normalized == normalize_url(website):
        return False
    if _looks_like_low_signal_wrapper_url(url, website):
        return False

    path_lower = (parsed.path or "").lower()
    if path_lower.endswith(".pdf"):
        return True

    return is_probably_content_url(url)


def _discover_first_party_recovery_urls(
    base_url: str,
    organization_type: str,
    limit: int,
) -> list[str]:
    """Probe first-party deep paths when the homepage is blocked."""
    from .scraping.discovery import discover_links
    from .scraping.net import is_in_scope

    recovery_links = discover_links(
        base_url=base_url,
        homepage_html=None,
        verify_guessed=True,
        min_links_before_sitemap=20,
        organization_type=organization_type,
    )

    # First-party recovery legitimately includes subdomains (investor.*, ir.*, newsroom.*).
    filtered_links = [
        link
        for link in recovery_links
        if is_in_scope(link.url, base_url) and _is_recoverable_selected_url(link.url, base_url)
    ]
    return [link.url for link in filtered_links[:limit]]


def _select_pages_for_crawl(
    *,
    website: str,
    company_name: str,
    homepage_html: bytes,
    homepage_access_ok: bool,
    homepage_recovery_reason: str | None,
    organization_type: str,
    max_pages: int | None,
    resume_selected_urls: list[str],
    append_trace: Callable[[str, str, str], None],
) -> tuple[list[str], int]:
    """Discover and filter candidate pages to crawl, returning ``(selected_urls, in_scope_count)``."""
    if resume_selected_urls:
        selected_urls = _filter_selected_urls(resume_selected_urls, website)
        append_trace("RESUME", website, f"loaded {len(selected_urls)} selected links from manifest")
        return selected_urls, len(selected_urls)

    if homepage_access_ok:
        from primr.data.link_selection import select_links_with_llm

        from .scraping.discovery import discover_links
        from .scraping.net import is_in_scope

        all_links = discover_links(
            base_url=website,
            homepage_html=homepage_html,
            verify_guessed=True,
            min_links_before_sitemap=20,
            organization_type=organization_type,
        )
        in_scope_links = [link for link in all_links if is_in_scope(link.url, website)]
        in_scope_count = len(in_scope_links)

        console.status(f"Selecting from {in_scope_count} pages...")
        selected_urls = select_links_with_llm(
            in_scope_links,
            company_name=company_name,
            website=website,
            max_links=max_pages or 100,
            organization_type=organization_type,
        )
        selected_urls = _filter_selected_urls(selected_urls, website)
        console.clear_line()
        return selected_urls, in_scope_count

    console.status("Homepage content insufficient - probing first-party fallback paths...")
    selected_urls = _discover_first_party_recovery_urls(
        website,
        organization_type=organization_type,
        limit=max_pages or 100,
    )
    console.clear_line()
    append_trace(
        "RECOVER",
        website,
        f"first-party recovery candidates={len(selected_urls)} "
        f"reason={homepage_recovery_reason or 'no usable homepage'}",
    )
    return selected_urls, len(selected_urls)


def _handle_rate_limited_host(
    *,
    domain: str,
    website: str,
    company_name: str,
    raw_folder: str | None,
    allow_model_fallbacks: bool,
    append_trace: Callable[[str, str, str], None],
) -> dict[str, str] | None:
    """Short-circuit live scraping with public fallbacks when the host is in 429 cooldown."""
    from primr.data.scraping.rate_limit_state import get_rate_limit

    rl_entry = get_rate_limit(domain)
    if rl_entry is None:
        return None

    mins = rl_entry.remaining_seconds() // 60
    secs = rl_entry.remaining_seconds() % 60
    time_str = f"{mins}m {secs}s" if mins else f"{secs}s"
    console.warn(
        f"{domain} rate-limited for {time_str} ({rl_entry.reason}) - "
        "skipping live scrape, using public fallbacks"
    )
    append_trace(
        "RATE_LIMIT_SKIP",
        website,
        f"remaining={rl_entry.remaining_seconds()}s reason={rl_entry.reason}",
    )
    fallback_content = _collect_fallback_content(
        company_name=company_name,
        website=website,
        raw_folder=raw_folder,
        append_trace=append_trace,
        allow_grok_surrogate=allow_model_fallbacks,
    )
    if fallback_content:
        console.done(f"Recovered {len(fallback_content)} page(s) from public fallbacks")
    return fallback_content


def fetch_web_content(
    website: str,
    company_name: str | None,
    max_pages: int | None = None,
    use_vision: bool = False,
    working_folder: str | None = None,
    allow_model_fallbacks: bool = True,
    *,
    suggest_skip_validation: bool = True,
) -> dict[str, str]:
    """
    build_site_corpus: Discover and scrape pages from a company website.

    This is THE ONLY function that performs site-level scraping.
    All modes that need a corpus call this function.
    """
    import sys

    from .scraping import extract_main_content
    from .scraping.blocked_summary import emit_blocked_site_summary

    company_label = company_name or ""
    enable_scrape_tracing(company_label or "run", use_vision)

    raw_folder = os.path.join(working_folder, "_raw_scrapes") if working_folder else None
    trace_file: str | None = None
    if raw_folder:
        os.makedirs(raw_folder, exist_ok=True)
        trace_file = os.path.join(raw_folder, "_scrape_trace.log")

    def _append_trace(status: str, url: str, detail: str = "") -> None:
        append_scrape_trace(trace_file, status, url, detail)

    domain = url_tools.normalized_hostname(website, strip_www=True) or "website"
    orchestrator = get_orchestrator(enable_vision=use_vision)
    resume_selected_urls_prefetch = load_resume_selected_links(raw_folder)
    resumed_text_pages_prefetch = load_existing_raw_texts(
        raw_folder, normalize_url_fn=normalize_url
    )

    console.status(f"Scanning {domain}...")
    rate_limited_fallback = _handle_rate_limited_host(
        domain=domain,
        website=website,
        company_name=company_label,
        raw_folder=raw_folder,
        allow_model_fallbacks=allow_model_fallbacks,
        append_trace=_append_trace,
    )
    if rate_limited_fallback is not None:
        return rate_limited_fallback

    result = orchestrator.scrape_url(website)
    result, homepage_access_ok, homepage_tier, homepage_recovery_reason = evaluate_homepage_access(
        result,
        website=website,
        company_name=company_label,
        append_trace=_append_trace,
    )
    homepage_html, homepage_access_ok, homepage_tier, homepage_recovery_reason = (
        resolve_homepage_html(
            result,
            homepage_access_ok,
            homepage_tier,
            homepage_recovery_reason,
            website=website,
            resume_selected_urls_prefetch=resume_selected_urls_prefetch,
            resumed_text_pages_prefetch=resumed_text_pages_prefetch,
            normalize_url_fn=normalize_url,
            append_trace=_append_trace,
        )
    )

    homepage_text = extract_main_content(homepage_html) if homepage_html else ""
    organization_profile = classify_organization_type(
        website,
        homepage_text=homepage_text,
        company_name=company_label,
    )
    organization_type = organization_profile.organization_type
    persist_organization_profile(working_folder, organization_profile)

    if homepage_access_ok and homepage_tier and homepage_tier != "resume-local":
        from .scraping.net import extract_host

        host = extract_host(website)
        orchestrator._get_host_state(host).best_tier = homepage_tier
        logger.debug(f"Set best_tier={homepage_tier} for {host} based on homepage success")

    selected_urls, in_scope_count = _select_pages_for_crawl(
        website=website,
        company_name=company_label,
        homepage_html=homepage_html,
        homepage_access_ok=homepage_access_ok,
        homepage_recovery_reason=homepage_recovery_reason,
        organization_type=organization_type,
        max_pages=max_pages,
        resume_selected_urls=resume_selected_urls_prefetch,
        append_trace=_append_trace,
    )
    pages_to_scrape = apply_page_limit_and_announce(
        selected_urls,
        in_scope_count=in_scope_count,
        max_pages=max_pages,
        homepage_access_ok=homepage_access_ok,
        console_obj=console,
    )

    if not homepage_access_ok and not pages_to_scrape:
        emit_blocked_site_summary(
            console, domain, result, homepage_recovery_reason, len(selected_urls)
        )
        _append_trace(
            "FALLBACK",
            website,
            f"no usable homepage ({homepage_recovery_reason or 'unknown'}) - collecting public-data fallbacks",
        )
        fallback_content = _collect_fallback_content(
            company_name=company_label,
            website=website,
            raw_folder=raw_folder,
            append_trace=_append_trace,
            allow_grok_surrogate=allow_model_fallbacks,
        )
        if fallback_content:
            console.done(f"Recovered {len(fallback_content)} page(s) from public fallbacks")
            return fallback_content
        console.muted("  No public fallbacks returned content either")
        return {}

    persist_selected_links_manifest(
        raw_folder,
        company_name=company_label,
        website=website,
        organization_type=organization_type,
        homepage_access_ok=homepage_access_ok,
        pages_to_scrape=pages_to_scrape,
    )
    sys.stdout.flush()

    scrape_start = time.time()
    write_executor = ThreadPoolExecutor(max_workers=1) if raw_folder else None
    try:
        resumed_text_pages = resumed_text_pages_prefetch
        if resumed_text_pages:
            _append_trace(
                "RESUME", website, f"loaded {len(resumed_text_pages)} existing local pages"
            )

        scraped_results, raw_pages, structured_cache, seen_content_hashes, success_count = (
            seed_homepage_content(
                homepage_html,
                website=website,
                result=result,
                homepage_access_ok=homepage_access_ok,
                raw_folder=raw_folder,
                write_executor=write_executor,
                normalize_url_fn=normalize_url,
            )
        )
        homepage_normalized = normalize_url(website)
        resumed_non_home = [u for u in resumed_text_pages if u != homepage_normalized]
        if homepage_access_ok and homepage_normalized in resumed_text_pages:
            success_count = max(success_count, 1)
        if resumed_non_home:
            success_count += len(resumed_non_home)

        total = len(pages_to_scrape) + (1 if homepage_access_ok else 0)
        attempted_urls: set[str] = {homepage_normalized} if homepage_access_ok else set()
        attempted_urls.update(resumed_text_pages.keys())

        pilot_count = min(max(0, SCRAPE_PILOT_COUNT), len(pages_to_scrape))
        if pages_to_scrape:
            initial_completed = 1 if homepage_access_ok else 0
            initial_label = "homepage" if homepage_access_ok else "recovery"
            console.scrape_progress(
                initial_completed, total, initial_label, scrape_start, ok_count=success_count
            )
            logger.info(
                "Starting to scrape %s pages (%s)",
                total,
                (
                    f"homepage + {len(pages_to_scrape)} discovered"
                    if homepage_access_ok
                    else f"{len(pages_to_scrape)} recovery candidates"
                ),
            )

        processor = ScrapePageProcessor(
            website=website,
            total=total,
            pilot_count=pilot_count,
            scrape_start=scrape_start,
            suggest_skip_validation=suggest_skip_validation,
            homepage_access_ok=homepage_access_ok,
            raw_folder=raw_folder,
            trace_file=trace_file,
            normalize_url_fn=normalize_url,
            evaluate_pilot_fn=evaluate_scrape_pilot,
            abort_hint_fn=pilot_validation_abort_hint,
            console_obj=console,
            scraped_results=scraped_results,
            raw_pages=raw_pages,
            structured_cache=structured_cache,
            seen_content_hashes=seen_content_hashes,
            success_count=success_count,
            write_executor=write_executor,
        )
        if processor.run_pilot_and_concurrent_scrape(pages_to_scrape, orchestrator, attempted_urls):
            return {}
        success_count = processor.success_count
        dup_count = processor.dup_count
    finally:
        if write_executor:
            write_executor.shutdown(wait=True)

    console.clear_line()
    scrape_elapsed = time.time() - scrape_start
    time_str = (
        f"{int(scrape_elapsed)}s"
        if scrape_elapsed < 60
        else f"{int(scrape_elapsed // 60)}m {int(scrape_elapsed % 60)}s"
    )
    dup_note = f", {dup_count} duplicates skipped" if dup_count else ""
    console.done(f"{success_count}/{total} pages scraped ({time_str}{dup_note})")

    scraped_content = extract_final_corpus(raw_pages, structured_cache, resumed_text_pages)
    if len(scraped_content) == 0:
        logger.info("Origin produced no content — supplementing with public fallbacks")
        _append_trace(
            "FALLBACK",
            website,
            "origin produced 0 pages — firing public fallbacks",
        )
        supplementary = _collect_fallback_content(
            company_name=company_label,
            website=website,
            raw_folder=raw_folder,
            append_trace=_append_trace,
            allow_grok_surrogate=allow_model_fallbacks,
        )
        for url, text in supplementary.items():
            scraped_content[url] = text
        if supplementary:
            console.done(f"Added {len(supplementary)} page(s) from public fallbacks")

    return scraped_content


def scrape_external_sources(
    search_results: list[dict],
    max_sources: int = 2,
    allowed_domains: list[str] | None = None,
) -> dict[str, str]:
    """
    Scrape external sources from search results.

    Args:
        search_results: List of search result dicts with 'url' key
        max_sources: Maximum sources to scrape
        allowed_domains: Optional exact domains whose subdomains are also allowed

    Returns:
        Dict mapping URL -> extracted text
    """
    # External sources use a no-popup orchestrator — these are discovery
    # candidates, not worth prompting the user to solve Kasada challenges for.
    orchestrator = get_external_orchestrator()
    scraped_sources = {}
    count = 0

    for result in search_results:
        url = url_tools.public_web_url(str(result.get("url") or ""))
        if not url:
            continue

        # Filter by allowed domains if specified
        if allowed_domains and not any(
            url_tools.hostname_is_same_or_subdomain(url, allowed) for allowed in allowed_domains
        ):
            continue

        scrape_result = orchestrator.scrape_url(url)

        if scrape_result.success and scrape_result.extracted_text:
            text = scrape_result.extracted_text.strip()
            if len(text) > 100:
                scraped_sources[url] = text
                count += 1

        if count >= max_sources:
            break

    return scraped_sources


def scrape_external_sources_validated(
    search_results: list[dict],
    company_name: str | None,
    website: str | None,
    max_sources: int = 2,
    working_folder: str | None = None,
) -> dict[str, str]:
    """
    Scrape external sources with LLM validation to ensure they're about the right company.

    This prevents including content from similarly-named but unrelated companies
    (e.g., a SaaS vendor and a senior-living operator that share the same trade name).

    The LLM is instructed to be DEFENSIVE - assume it's wrong unless clearly right.
    But it's also smart about mergers, subsidiaries, investors, and name changes.

    Args:
        search_results: List of search result dicts with 'url' key
        company_name: Name of the target company. ``None`` is tolerated and
            treated as an empty string for prompt-context purposes.
        website: Target company's website (for context). ``None`` is tolerated
            and treated as an empty string.
        max_sources: Maximum validated sources to return
        working_folder: If provided, save raw scrapes to _raw_scrapes subfolder

    Returns:
        Dict mapping URL -> extracted text (only for validated sources)
    """
    import os

    from primr.ai.llm import llm

    # Normalize None inputs so prompt-building f-strings don't render
    # the literal string "None" into the validation prompt.
    company_name = company_name or ""
    website = website or ""

    # Use the popup-free orchestrator for external validation sources.
    orchestrator = get_external_orchestrator()
    validated_sources = {}
    count = 0

    # Create raw scrapes folder if working_folder provided
    raw_folder = None
    if working_folder:
        raw_folder = os.path.join(working_folder, "_raw_scrapes")
        os.makedirs(raw_folder, exist_ok=True)

    # Extract domain from website for context
    target_domain = url_tools.normalized_hostname(website, strip_www=True)

    external_idx = 0
    for result in search_results:
        url = result.get("url")
        title = result.get("title", "")
        if not url:
            continue

        # Skip if it's the company's MAIN website (exact match only)
        # We want to KEEP subdomains like investors.company.com, blog.company.com
        # Only filter: company.com, www.company.com
        source_domain = url_tools.normalized_hostname(url, strip_www=True)
        if target_domain and source_domain == target_domain:
            # Exact match - this is the main site, skip it
            continue

        # Scrape the content
        scrape_result = orchestrator.scrape_url(url)

        if not scrape_result.success or not scrape_result.extracted_text:
            continue

        text = scrape_result.extracted_text.strip()
        if len(text) < 100:
            continue

        external_idx += 1

        # Save raw scrape incrementally if working folder provided
        if raw_folder:
            safe_name = url_tools.safe_hostname_token(url)
            raw_file = os.path.join(raw_folder, f"ext_{external_idx:03d}_{safe_name}.txt")
            try:
                with open(raw_file, "w", encoding="utf-8") as f:
                    f.write(f"URL: {url}\n")
                    f.write(f"Title: {title}\n")
                    f.write("Source: External (web search)\n")
                    f.write(f"Length: {len(text)} chars\n")
                    f.write("-" * 60 + "\n\n")
                    f.write(text)
            except Exception as e:
                logger.warning(f"Failed to save external raw scrape: {e}")

        # Use LLM to validate this is about the RIGHT company (fence untrusted article)
        from primr.utils.content_sanitizer import fence_untrusted

        fenced_article = fence_untrusted(
            "EXTERNAL_ARTICLE", f"Title: {title}\nURL: {url}\n\n{text[:2000]}"
        )
        validation_prompt = f"""You are a fact-checker. Determine if this article is about a SPECIFIC company.

TARGET COMPANY:
- Full Name: {company_name}
- Website: {website}
- Domain: {target_domain}

ARTICLE TO CHECK:
{fenced_article}

VALIDATION RULES:

VALID (answer YES) - article must have at least one of these:
- Mentions {target_domain} or {website}
- Discusses products/services that {company_name} offers
- From investors or PE firms about {company_name}
- Press release about {company_name}'s deals, funding, or partnerships
- Names leadership known to work at {company_name}

INVALID (answer NO):
- About a DIFFERENT company that happens to have a similar name
- Mentions a different website/domain than {target_domain}
- About a company in a completely different industry
- Generic industry news without specific identifiers for {company_name}

KEY: The domain {target_domain} is the definitive identifier. If the article references a different domain, it's the wrong company.

ANSWER:
Line 1: YES or NO
Line 2: Why (cite the specific identifier you found)"""

        try:
            response = llm(validation_prompt, model_type="research", streaming=False).strip()
            lines = response.split("\n", 1)
            decision = lines[0].strip().upper()
            reason = lines[1].strip() if len(lines) > 1 else "No reason provided"

            if decision.startswith("YES"):
                validated_sources[url] = text
                count += 1
                logger.info(f"External source VALIDATED: {url[:60]}... - {reason[:80]}")
            else:
                # Log rejections at INFO level so users can see why sources were skipped
                logger.info(
                    f"External source REJECTED (wrong company): {url[:60]}... - {reason[:80]}"
                )

        except Exception as e:
            # Log validation failures at WARNING level - these are unexpected
            logger.warning(f"Failed to validate external source {url}: {e}")
            # Skip on validation failure - better to miss a source than include wrong company
            continue

        if count >= max_sources:
            break

    return validated_sources


# =============================================================================
# Legacy Compatibility Exports
# =============================================================================

# Import the new tier functions (they return ScrapeResult with raw_content)
from primr.data.scraping import extract_clean_text as _extract_text
from primr.data.scraping import scrape_with_curl_cffi as _scrape_with_curl_cffi_new
from primr.data.scraping import scrape_with_drissionpage as _scrape_with_drissionpage_new
from primr.data.scraping import (
    scrape_with_drissionpage_stealth as _scrape_with_drissionpage_stealth_new,
)
from primr.data.scraping import scrape_with_httpx as _scrape_with_httpx_new
from primr.data.scraping import scrape_with_playwright as _scrape_with_playwright_new
from primr.data.scraping import (
    scrape_with_playwright_aggressive as _scrape_with_playwright_aggressive_new,
)
from primr.data.scraping import scrape_with_requests as _scrape_with_requests_new
from primr.data.scraping import scrape_with_vision as _scrape_with_vision_new


def _wrap_tier_function(
    tier_fn: Callable[[str, int], Any],
) -> Callable[[str, int], tuple[str | None, str | None]]:
    """Wrap a new-style tier function to return old-style tuple with extracted text."""

    def wrapper(url: str, timeout: int = 30) -> tuple[str | None, str | None]:
        result = tier_fn(url, timeout)
        if result.success and result.raw_content:
            # Extract text from raw content
            text = _extract_text(result.raw_content)
            if text:
                return text, None
            else:
                return None, "Failed to extract text"
        elif result.success and result.extracted_text:
            # Vision tier returns extracted_text directly
            return result.extracted_text, None
        else:
            return None, result.error

    return wrapper


# Wrapped tier functions that return tuple[str | None, str | None]
scrape_with_requests = _wrap_tier_function(_scrape_with_requests_new)
scrape_with_httpx = _wrap_tier_function(_scrape_with_httpx_new)
scrape_with_curl_cffi = _wrap_tier_function(_scrape_with_curl_cffi_new)
scrape_with_playwright = _wrap_tier_function(_scrape_with_playwright_new)
scrape_with_playwright_aggressive = _wrap_tier_function(_scrape_with_playwright_aggressive_new)
scrape_with_drissionpage = _wrap_tier_function(_scrape_with_drissionpage_new)
scrape_with_drissionpage_stealth = _wrap_tier_function(_scrape_with_drissionpage_stealth_new)
scrape_with_vision = _wrap_tier_function(_scrape_with_vision_new)

# Re-export detection functions (with signature adaptation)
from primr.data.scraping import (
    detect_soft_block as _detect_soft_block_new,
)


def detect_soft_block(text: str, url: str = "") -> tuple[bool, str | None]:
    """
    Detect if response is a soft block.

    Wrapper for new detection function that accepts bytes.
    """
    if not text:
        return True, "Empty response"

    # Convert string to bytes for new function
    raw_content = text.encode("utf-8", errors="ignore")
    return _detect_soft_block_new(raw_content, host=url)


# Re-export discovery functions (with signature adaptation)
from primr.data.scraping import fetch_sitemap_links as _fetch_sitemap_links_new
from primr.data.scraping import guess_common_urls as _guess_common_urls_new
from primr.data.scraping import verify_urls_exist as _verify_urls_exist_new


def fetch_sitemap_links(base_url: str) -> set[str]:
    """Fetch links from sitemap."""
    links = _fetch_sitemap_links_new(base_url)
    return {link.url for link in links}


def guess_common_urls(base_url: str) -> set[str]:
    """Generate common business page URLs."""
    links = _guess_common_urls_new(base_url)
    return {link.url for link in links}


def verify_urls_exist(urls: set[str], timeout_per_url: float = 3.0) -> set[str]:
    """Verify which URLs exist."""
    links = [DiscoveredLink(url=url, source="verify") for url in urls]
    verified = _verify_urls_exist_new(links, timeout_per_url=timeout_per_url)
    return {link.url for link in verified}


def extract_links_from_html(html_content: str, base_url: str) -> set[str]:
    """Extract links from HTML content."""
    # Convert string to bytes
    if isinstance(html_content, str):
        html_bytes = html_content.encode("utf-8", errors="ignore")
    else:
        html_bytes = html_content
    links = _extract_links_from_html_new(html_bytes, base_url)
    return {link.url for link in links}


# Re-export extract_links_from_homepage
from primr.data.scraping import extract_links_from_homepage as _extract_links_from_homepage_new


def extract_links_from_homepage(base_url: str, company_name: str = "") -> list[str]:
    """Extract links from homepage."""
    return [link.url for link in _extract_links_from_homepage_new(base_url)]


from primr.data.scraping import LRUCache


def get_cached_content(url: str) -> str | None:
    """Get cached content for a URL."""
    orchestrator = get_orchestrator()
    cached = orchestrator.cache.get_extracted(url)
    return cached


def cache_content(url: str, content: str) -> None:
    """Cache content for a URL."""
    orchestrator = get_orchestrator()
    orchestrator.cache.set_extracted(url, content)


def clear_cache(max_age_hours: float | None = None) -> None:
    """Clear the scrape cache (all entries when max_age_hours is None, else older disk entries)."""
    cache = _orchestrator.cache if _orchestrator else ScrapeCache(cache_dir=str(CACHE_DIR))
    if max_age_hours is None:
        cache.clear_all()
    else:
        cache.clear_disk(max_age_hours=int(max_age_hours))


# =============================================================================
# Cleanup
# =============================================================================


def cleanup_browser() -> None:
    """Clean up shared browser resources.

    Runs the actual close() in a daemon thread with a bounded join so a
    stuck Playwright Node.js subprocess (e.g., when an abandoned validation
    worker is mid-CDP-call) can't keep the interpreter from exiting. After
    the timeout, we drop on the floor — the OS will reap the orphan
    Chromium/Node processes when the parent exits.
    """
    import threading

    def _do_close() -> None:
        try:
            from primr.data.scraping.browsers import SharedBrowser

            SharedBrowser.get().close()
        except Exception:
            pass  # atexit — don't crash on shutdown

    t = threading.Thread(target=_do_close, name="primr-cleanup-browser", daemon=True)
    t.start()
    t.join(timeout=5.0)


# Register cleanup
import atexit

atexit.register(cleanup_browser)


# =============================================================================
# Additional Legacy Exports (for test compatibility)
# =============================================================================

from primr.config.config import EXCLUDED_SITES

# Re-export from new modules
from primr.data.scraping import WAF_SIGNATURES
from primr.data.scraping.profiles import HTTP_PROFILES

# Legacy names
SOFT_BLOCK_INDICATORS = [sig[0] for sig in WAF_SIGNATURES]
USER_AGENTS = [p.user_agent for p in HTTP_PROFILES]


def is_excluded_site(url: str) -> bool:
    """Check if URL is in excluded sites list."""
    url_lower = url.lower()
    host = (urlparse(url_lower).hostname or "").rstrip(".")
    for excluded in EXCLUDED_SITES:
        if "." in excluded and "/" not in excluded:
            if host == excluded or host.endswith(f".{excluded}"):
                return True
        elif excluded in url_lower:
            return True
    return False


# Re-export COMMON_PAGE_PATTERNS
__all__ = [
    "COMMON_PAGE_PATTERNS",
    "SOFT_BLOCK_INDICATORS",
    "USER_AGENTS",
    "LRUCache",
    "cache_content",
    "clear_cache",
    "detect_soft_block",
    "detect_waf_block",
    "extract_clean_text",
    "extract_links_from_homepage",
    "extract_links_from_html",
    "fetch_sitemap_links",
    "fetch_web_content",
    "get_cached_content",
    "guess_common_urls",
    "is_excluded_site",
    "is_valid_url_string",
    "normalize_url",
    "scrape_page",
    "validate_url",
    "verify_urls_exist",
]


def detect_waf_block(html_content: str) -> tuple[bool, str]:
    """
    Detect if we're seeing a WAF/bot protection page.

    Wrapper for new detection function.
    """
    if not html_content:
        return True, "Empty response"

    raw_content = html_content.encode("utf-8", errors="ignore")
    is_blocked, reason = _detect_soft_block_new(raw_content)
    return is_blocked, reason or ""


def extract_clean_text(soup_or_bytes: Any) -> str:
    """Extract clean text from BeautifulSoup object or bytes."""
    if hasattr(soup_or_bytes, "get_text"):
        # It's a BeautifulSoup object
        for tag in soup_or_bytes(
            [
                "script",
                "style",
                "noscript",
                "meta",
                "header",
                "footer",
                "form",
                "aside",
                "nav",
                "iframe",
                "svg",
                "canvas",
            ]
        ):
            tag.extract()
        text = soup_or_bytes.get_text(separator="\n")
        lines = [line.strip() for line in text.split("\n") if line.strip()]
        cleaned = []
        prev_line = None
        for line in lines:
            if line != prev_line:
                cleaned.append(line)
                prev_line = line
        return "\n".join(cleaned)
    else:
        # It's bytes, use new function
        return _extract_text(soup_or_bytes)
