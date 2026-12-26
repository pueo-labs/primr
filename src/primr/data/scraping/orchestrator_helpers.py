"""Pure helper functions extracted from ``ScrapeOrchestrator.scrape_url``."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any
from urllib.parse import urlparse

from .content import (
    detect_content_type,
    extract_clean_text,
    extract_main_content,
    extract_text_from_pdf_via_llm,
    is_quality_content,
)
from .html_analysis import HtmlAnalysis
from .models import (
    Attempt,
    ErrorType,
    ScrapeResult,
    ScrapeTier,
)
from .validation import ValidationResult, validate_content

logger = logging.getLogger(__name__)

BROWSER_TIERS: frozenset[str] = frozenset(
    {
        "playwright",
        "playwright_aggressive",
        "drissionpage",
        "drissionpage_stealth",
        "vision",
    }
)

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_LOG_VALUE_MAX = 256

_BOILERPLATE_TEXT_PATTERNS = (
    "skip to content",
    "consent details",
    "this website uses cookies",
    "cookie policy",
    "accept all",
    "show details",
)

_CANONICAL_RE = re.compile(
    r'<link\s[^>]*?rel=["\']canonical["\'][^>]*?href=["\']([^"\']+)["\']'
    r"|"
    r'<link\s[^>]*?href=["\']([^"\']+)["\'][^>]*?rel=["\']canonical["\']',
    re.IGNORECASE,
)


def safe_for_log(value: object) -> str:
    """Render ``value`` for INFO-level logging without log-injection risk."""
    if value is None:
        return ""
    text = _CONTROL_CHARS_RE.sub("?", str(value))
    if len(text) > _LOG_VALUE_MAX:
        text = text[: _LOG_VALUE_MAX - 3] + "..."
    return text


def score_extracted_text(text: str) -> float:
    """Heuristic quality score used to choose the best extraction variant."""
    if not text:
        return 0.0
    length = min(len(text), 20000)
    sentences = len([s for s in text.split(".") if len(s.strip()) > 20])
    lower = text.lower()
    boilerplate_hits = sum(lower.count(p) for p in _BOILERPLATE_TEXT_PATTERNS)
    return (length * 0.02) + (sentences * 8.0) - (boilerplate_hits * 40.0)


def _normalise_path(url: str) -> str:
    parsed = urlparse(url)
    return parsed.path.rstrip("/").lower()


def _equivalent_paths(path: str) -> set[str]:
    variants = {path}
    if path.startswith("/fdc/"):
        variants.add(path[4:])
    elif path.startswith("/fdc"):
        variants.add(path[4:] or "/")
    elif path and path != "/":
        variants.add("/fdc" + path)
    return {variant.rstrip("/") or "/" for variant in variants}


def _paths_match(requested_path: str, candidate_path: str) -> bool:
    return bool(_equivalent_paths(requested_path) & _equivalent_paths(candidate_path))


def detect_wrong_page(
    requested_url: str,
    raw_content: bytes,
    final_url: str | None,
) -> tuple[bool, str | None]:
    """Detect if the server returned a different canonical or post-redirect page."""
    requested_path = _normalise_path(requested_url)
    if not requested_path:
        return False, None

    try:
        head = raw_content[:8192].decode("utf-8", errors="ignore")
    except Exception:
        head = ""

    match = _CANONICAL_RE.search(head)
    if match:
        canonical = match.group(1) or match.group(2)
        canonical_path = _normalise_path(canonical)
        if canonical_path and not _paths_match(requested_path, canonical_path):
            return True, canonical

    if final_url:
        final_path = _normalise_path(final_url)
        if final_path and not _paths_match(requested_path, final_path):
            return True, final_url

    return False, None


def order_tiers_for_host(
    tiers: list[ScrapeTier],
    best_tier: str | None,
    host: str,
) -> tuple[list[ScrapeTier], bool]:
    """Place a proven ``best_tier`` first and enable fast timeouts for lightweight tiers."""
    if not best_tier:
        return tiers, False
    best_tier_obj = next((t for t in tiers if t.name == best_tier), None)
    if not best_tier_obj:
        return tiers, False
    other_tiers = [t for t in tiers if t.name != best_tier]
    logger.debug("Starting with best_tier %s for %s", best_tier, host)
    return [best_tier_obj, *other_tiers], True


def compute_effective_timeout(
    tier: ScrapeTier,
    *,
    use_fast_timeout: bool,
    remaining_time: float,
) -> float:
    """Calculate bounded timeout for a single tier attempt."""
    is_browser_tier = tier.name in BROWSER_TIERS
    base_timeout = (
        min(tier.timeout, 5.0) if (use_fast_timeout and not is_browser_tier) else tier.timeout
    )
    return min(base_timeout, remaining_time)


def advance_consecutive_failures(
    last_error_type: str | None,
    consecutive_failures: int,
    error_key: str | None,
) -> tuple[int, str | None]:
    """Update consecutive-failure streak counter for a failure classification key."""
    if error_key == last_error_type:
        return consecutive_failures + 1, last_error_type
    return 1, error_key


def build_cached_result(
    url: str,
    cached_raw: bytes,
    cached_extracted: str | None,
    *,
    detect_content_type_fn: Callable[[bytes, str | None], str] = detect_content_type,
    extract_main_fn: Callable[[bytes | None], str] = extract_main_content,
    pdf_extractor_fn: Callable[[bytes | None], str | None] = extract_text_from_pdf_via_llm,
    validate_content_fn: Callable[[str, str], ValidationResult] = validate_content,
) -> ScrapeResult:
    """Construct a cache-hit ``ScrapeResult`` without touching live tiers."""
    cached_type = detect_content_type_fn(cached_raw, None)
    extracted = cached_extracted or (
        pdf_extractor_fn(cached_raw) or "" if cached_type == "pdf" else extract_main_fn(cached_raw)
    )
    validation = validate_content_fn(extracted, url) if extracted else None
    return ScrapeResult(
        url=url,
        success=True,
        raw_content=cached_raw,
        extracted_text=extracted,
        tier="cache",
        cached=True,
        content_type="application/pdf" if cached_type == "pdf" else "text/html",
        validation=validation,
    )


def extract_tier_text(
    url: str,
    tier_name: str,
    tier_result: ScrapeResult,
    html_analysis: HtmlAnalysis | None,
    *,
    score_fn: Callable[[str], float],
    detect_content_type_fn: Callable[[bytes, str | None], str] = detect_content_type,
    extract_main_fn: Callable[[bytes | None], str] = extract_main_content,
    extract_clean_fn: Callable[..., str] = extract_clean_text,
    pdf_extractor_fn: Callable[[bytes | None], str | None] = extract_text_from_pdf_via_llm,
) -> tuple[str | None, bool]:
    """Extract text for a successful tier response.

    Returns ``(extracted_text, is_binary_skip)``.
    """
    if tier_result.extracted_text and (tier_name == "vision" or tier_result.render_snapshot):
        return tier_result.extracted_text, False

    detected_type = detect_content_type_fn(
        tier_result.raw_content or b"",
        tier_result.content_type,
    )
    if detected_type == "pdf":
        extracted = pdf_extractor_fn(tier_result.raw_content) or ""
        logger.debug("PDF extraction for %s: %d chars", url, len(extracted))
        return extracted, False

    if detected_type in ("html", "text", "json", "xml", "unknown"):
        candidates = (
            [
                html_analysis.main_text,
                html_analysis.aggressive_text,
                html_analysis.conservative_text,
            ]
            if html_analysis is not None
            else [
                extract_main_fn(tier_result.raw_content) or "",
                extract_clean_fn(tier_result.raw_content, mode="aggressive") or "",
                extract_clean_fn(tier_result.raw_content, mode="conservative") or "",
            ]
        )
        return max(candidates, key=score_fn), False

    logger.debug("Skipping non-text content type '%s' for %s", detected_type, url)
    return None, True


def evaluate_extracted_quality(
    url: str,
    tier_name: str,
    extracted: str,
    start_time: float,
    *,
    validate_content_fn: Callable[[str, str], ValidationResult] = validate_content,
    is_quality_fn: Callable[[str], tuple[bool, str]] = is_quality_content,
) -> tuple[ValidationResult | None, ScrapeResult | None]:
    """Validate extracted text and return a failure ``ScrapeResult`` if too thin."""
    validation = validate_content_fn(extracted, url) if extracted else None
    is_quality, quality_reason = is_quality_fn(extracted)
    allow_structured_short = bool(
        validation and validation.valid and validation.content_class == "structured_short"
    )
    if not is_quality and not allow_structured_short:
        logger.debug("Content quality failed on %s for %s: %s", tier_name, url, quality_reason)
        if extracted and 50 < len(extracted) < 200:
            logger.debug(
                "Short content (%d chars) on %s; continuing escalation",
                len(extracted),
                tier_name,
            )
        return validation, ScrapeResult(
            url=url,
            success=False,
            error=f"Content quality failed: {quality_reason}",
            error_type=ErrorType.PARSE_ERROR,
            tier=tier_name,
            elapsed_ms=(time.time() - start_time) * 1000,
        )

    if allow_structured_short and not is_quality and validation is not None:
        logger.debug(
            "Accepting structured short page on %s for %s: %s",
            tier_name,
            url,
            validation.reason,
        )
    return validation, None


def finalize_failed_scrape(
    url: str,
    last_result: ScrapeResult | None,
    content_result: ScrapeResult | None,
    all_attempts: list[Attempt],
    start_time: float,
) -> ScrapeResult:
    """Assemble final failed ``ScrapeResult`` after all tiers are exhausted."""
    elapsed_ms = (time.time() - start_time) * 1000
    if (
        content_result
        and last_result
        and last_result.http_status is None
        and last_result.error_type in (ErrorType.TIMEOUT, ErrorType.NETWORK_ERROR)
    ):
        last_result = content_result

    fallback: Any = ScrapeResult(
        url=url,
        success=False,
        error="All tiers failed",
        error_type=ErrorType.NETWORK_ERROR,
    )
    return replace(
        last_result or fallback,
        tier=None,
        elapsed_ms=elapsed_ms,
        attempts=all_attempts,
    )
