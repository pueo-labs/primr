"""
Tiered scraping coordinator with per-host state.

The orchestrator manages:
- Tier escalation on soft blocks
- Per-host, per-tier circuit breaker state
- Rate limiting with try/finally release
- Caching (raw and extracted separately)
- Trace logging
- Success signal checking (uniform across all tiers)
"""

import contextlib
import logging
import random
import threading
import time

from .cache import ScrapeCache
from .config import RateLimitConfig
from .content import (
    detect_content_type,
    extract_clean_text,
    extract_main_content,
    extract_text_from_pdf_via_llm,
    is_quality_content,
)
from .headed_budget import remaining_headed_budget, try_consume_headed_budget
from .host_markers import get_positive_markers, learn_positive_markers
from .html_analysis import HtmlAnalysis, analyze_if_html
from .models import (
    Attempt,
    ErrorType,
    HostState,
    PageAccessAssessment,
    PageAccessState,
    ScrapeResult,
    ScrapeTier,
)
from .net import extract_host
from .orchestrator_helpers import (
    _equivalent_paths as _equivalent_paths,
)
from .orchestrator_helpers import (
    _normalise_path as _normalise_path,
)
from .orchestrator_helpers import (
    _paths_match as _paths_match,
)
from .orchestrator_helpers import (
    advance_consecutive_failures,
    build_cached_result,
    compute_effective_timeout,
    evaluate_extracted_quality,
    extract_tier_text,
    finalize_failed_scrape,
    order_tiers_for_host,
)
from .orchestrator_helpers import (
    detect_wrong_page as _detect_wrong_page,
)
from .orchestrator_helpers import (
    safe_for_log as _safe_for_log,
)
from .orchestrator_helpers import (
    score_extracted_text as _score_extracted_text,
)
from .page_access import classify_page_access
from .rate_limiter import RateLimiter
from .tier_registry import get_available_tiers
from .trace import TraceLogger
from .validation import ValidationResult, validate_content

logger = logging.getLogger(__name__)

ADAPTIVE_BROWSER_TIERS = {"playwright", "playwright_aggressive"}


class ScrapeOrchestrator:
    """
    Coordinates tiered scraping with circuit breaker and rate limiting.

    Features:
    - Tries tiers in order from lightest to heaviest
    - Per-host, per-tier circuit breaker (skips failing tiers)
    - Rate limiting with guaranteed release (try/finally)
    - Caches raw content and extracted text separately
    - Logs all attempts to trace file
    - Applies success signal check uniformly to all tiers
    - Max time per page to avoid hanging on protected sites
    """

    def __init__(
        self,
        tiers: list[ScrapeTier] | None = None,
        cache: ScrapeCache | None = None,
        rate_limiter: RateLimiter | None = None,
        trace_logger: TraceLogger | None = None,
        rate_config: RateLimitConfig | None = None,
        enable_vision: bool = True,
        circuit_breaker_threshold: int = 3,
        delay_between_tiers: tuple = (1.0, 3.0),
        max_page_time: float = 90.0,  # 90s allows multiple tier attempts while being reasonable
        max_consecutive_failures: int = 3,  # Stop after 3 consecutive failures of same type
        use_cache: bool = False,
    ):
        """
        Initialize orchestrator.

        Args:
            tiers: List of tiers to use (default: available tiers)
            cache: Cache instance (default: new ScrapeCache)
            rate_limiter: Rate limiter (default: new RateLimiter)
            trace_logger: Trace logger (optional)
            rate_config: Rate limiting config
            enable_vision: Whether to enable vision tier (default: True - we need the content)
            circuit_breaker_threshold: Failures before skipping tier
            delay_between_tiers: Random delay range between failed tiers
            max_page_time: Max seconds to spend on a single page across all tiers (90s allows multiple attempts)
            max_consecutive_failures: Stop after N consecutive failures of same error type (prevents wasting time)
            use_cache: Whether to use cached content (default: False for fresh data)
        """
        # Use available tiers if not specified
        self.tiers = tiers if tiers is not None else get_available_tiers()

        # Filter out vision tier unless enabled
        if not enable_vision:
            self.tiers = [t for t in self.tiers if t.name != "vision"]

        # Initialize components
        self.cache = cache or ScrapeCache()
        self.rate_limiter = rate_limiter or RateLimiter(rate_config or RateLimitConfig())
        self.trace_logger = trace_logger
        self.use_cache = use_cache

        # Circuit breaker settings
        self.circuit_breaker_threshold = circuit_breaker_threshold
        self.delay_between_tiers = delay_between_tiers or (0.5, 1.5)  # Shorter delays
        self.max_page_time = max_page_time
        self.max_consecutive_failures = max_consecutive_failures

        # Per-host state tracking (guarded for concurrent scrape workers)
        self._host_states: dict[str, HostState] = {}
        self._host_states_lock = threading.Lock()

    def _get_host_state(self, host: str) -> HostState:
        """Get or create host state."""
        with self._host_states_lock:
            if host not in self._host_states:
                self._host_states[host] = HostState(host=host)
            return self._host_states[host]

    def _should_skip_tier(self, host: str, tier_name: str) -> bool:
        """Check if tier should be skipped for this host."""
        state = self._get_host_state(host)
        return state.should_skip_tier(tier_name, self.circuit_breaker_threshold)

    def _record_tier_failure(self, host: str, tier_name: str) -> None:
        """Record a tier failure for circuit breaker."""
        state = self._get_host_state(host)
        state.record_tier_failure(tier_name)

    def _mark_host_blocked(self, host: str) -> None:
        """Mark host as hard-blocked."""
        state = self._get_host_state(host)
        state.hard_blocked = True

    def _is_host_blocked(self, host: str) -> bool:
        """Check if host is hard-blocked."""
        state = self._get_host_state(host)
        return state.hard_blocked

    def _random_delay(self) -> None:
        """Add random delay between tier attempts."""
        delay = random.uniform(*self.delay_between_tiers)
        time.sleep(delay)

    @contextlib.contextmanager
    def _browser_execution_env(self, host_state: HostState, tier_name: str, headed: bool = False):
        """Temporarily apply thread-safe adaptive browser settings for Playwright tiers."""
        if tier_name not in ADAPTIVE_BROWSER_TIERS:
            yield
            return

        from .playwright_compat import browser_execution_overrides

        with browser_execution_overrides(
            headed=True if headed else None,
            session_mode="persistent",
        ):
            yield

    def _maybe_retry_browser_tier(
        self,
        host_state: HostState,
        tier: ScrapeTier,
        url: str,
        timeout: float,
        all_attempts: list[Attempt],
        start_time: float,
    ) -> ScrapeResult | None:
        """Retry browser tiers with stronger session settings before escalating away."""
        if tier.name not in ADAPTIVE_BROWSER_TIERS:
            return None
        if host_state.browser_escalations.get(tier.name, 0) >= 1:
            return None
        if not try_consume_headed_budget():
            logger.info(
                "Skipping adaptive headed browser retry for %s on %s — popup budget exhausted",
                tier.name,
                url,
            )
            all_attempts.append(
                Attempt(
                    tier=f"{tier.name}:adaptive",
                    success=False,
                    error="headed-popup budget exhausted (PRIMR_MAX_HEADED_POPUPS)",
                    error_type=ErrorType.SOFT_BLOCK,
                    elapsed_ms=(time.time() - start_time) * 1000,
                )
            )
            return None

        logger.info("Adaptive browser retry for %s on %s", tier.name, url)
        host_state.browser_escalations[tier.name] = (
            host_state.browser_escalations.get(tier.name, 0) + 1
        )
        try:
            from primr.utils.console import console

            remaining = remaining_headed_budget()
            console.warn(
                f"Browser retry needs a visible window briefly "
                f"({remaining} popup{'s' if remaining != 1 else ''} remaining this run)"
            )
        except Exception:
            logger.info("Adaptive browser retry needs a visible window briefly")

        try:
            self.rate_limiter.acquire(host_state.host)
            try:
                with self._browser_execution_env(host_state, tier.name, headed=True):
                    retry_result = tier.scrape_fn(url, max(1, int(timeout)))
            finally:
                self.rate_limiter.release(host_state.host)
        except Exception as e:
            logger.warning("Adaptive browser retry failed on %s for %s: %s", tier.name, url, e)
            all_attempts.append(
                Attempt(
                    tier=f"{tier.name}:adaptive",
                    success=False,
                    error=str(e),
                    error_type=ErrorType.NETWORK_ERROR,
                    elapsed_ms=(time.time() - start_time) * 1000,
                )
            )
            return None

        if retry_result.attempts:
            adapted_attempts = [
                Attempt(
                    tier=f"{attempt.tier}:adaptive",
                    success=attempt.success,
                    error=attempt.error,
                    error_type=attempt.error_type,
                    elapsed_ms=attempt.elapsed_ms,
                    http_status=attempt.http_status,
                )
                for attempt in retry_result.attempts
            ]
            all_attempts.extend(adapted_attempts)
        else:
            all_attempts.append(
                Attempt(
                    tier=f"{tier.name}:adaptive",
                    success=retry_result.success,
                    error=retry_result.error,
                    error_type=retry_result.error_type,
                    elapsed_ms=retry_result.elapsed_ms,
                    http_status=retry_result.http_status,
                )
            )

        return retry_result

    def _retry_browser_and_classify(
        self,
        host_state: HostState,
        tier: ScrapeTier,
        url: str,
        effective_timeout: float,
        all_attempts: list[Attempt],
        start_time: float,
        expected_markers: list[str],
        rejection_log: str,
    ) -> tuple[ScrapeResult, PageAccessAssessment, HtmlAnalysis | None] | None:
        """Run adaptive browser retry and accept only if classified as SUCCESS."""
        retry = self._maybe_retry_browser_tier(
            host_state, tier, url, effective_timeout, all_attempts, start_time
        )
        if not (retry and retry.success):
            return None
        retry_analysis = analyze_if_html(
            retry.raw_content, url=retry.final_url or url, content_type=retry.content_type
        )
        retry_assessment = classify_page_access(
            retry.raw_content or b"",
            url=url,
            http_status=retry.http_status,
            content_type=retry.content_type,
            final_url=retry.final_url,
            expected_markers=expected_markers,
            render_snapshot=retry.render_snapshot,
            analysis=retry_analysis,
        )
        if retry_assessment.state == PageAccessState.SUCCESS:
            return retry, retry_assessment, retry_analysis
        logger.debug(rejection_log, tier.name, url, retry_assessment.reason)
        host_state.browser_headed_preferred = False
        return None

    def _check_preflight_blocks(
        self,
        url: str,
        host: str,
        all_attempts: list[Attempt],
    ) -> ScrapeResult | None:
        """Check SSRF, cache, hard-block state, and host cooldown before live tiers."""
        from primr.utils.security import is_safe_url

        is_safe, ssrf_error = is_safe_url(url)
        if not is_safe:
            logger.info(f"SSRF blocked: {url} - {ssrf_error}")
            return ScrapeResult(
                url=url,
                success=False,
                error_type=ErrorType.HARD_BLOCK,
                error=f"URL blocked by SSRF protection: {ssrf_error}",
                tier=None,
                attempts=[],
            )

        if self.use_cache:
            cached_raw = self.cache.get_raw(url)
            if cached_raw is not None:
                logger.debug(f"Cache hit for {url}")
                result = build_cached_result(
                    url,
                    cached_raw,
                    self.cache.get_extracted(url),
                    detect_content_type_fn=detect_content_type,
                    extract_main_fn=extract_main_content,
                    pdf_extractor_fn=extract_text_from_pdf_via_llm,
                    validate_content_fn=validate_content,
                )
                if self.trace_logger:
                    self.trace_logger.log(result)
                return result

        if self._is_host_blocked(host):
            result = ScrapeResult(
                url=url,
                success=False,
                error_type=ErrorType.HARD_BLOCK,
                error="Host is hard-blocked from previous attempts",
                tier=None,
                attempts=all_attempts,
            )
            if self.trace_logger:
                self.trace_logger.log(result)
            return result

        from .rate_limit_state import get_rate_limit

        rl_entry = get_rate_limit(host)
        if rl_entry is not None:
            logger.info(
                "Skipping live scrape for %s (rate-limited for %ss, reason=%s)",
                host,
                rl_entry.remaining_seconds(),
                rl_entry.reason,
            )
            return ScrapeResult(
                url=url,
                success=False,
                error_type=ErrorType.SOFT_BLOCK,
                error=(
                    f"Host rate-limited for {rl_entry.remaining_seconds()}s "
                    f"(reason: {rl_entry.reason})"
                ),
                tier=None,
                attempts=all_attempts,
            )

        return None

    def _execute_tier_attempt(
        self,
        host: str,
        host_state: HostState,
        tier: ScrapeTier,
        url: str,
        effective_timeout: float,
        all_attempts: list[Attempt],
    ) -> tuple[ScrapeResult | None, Exception | None]:
        """Run one tier under the rate limiter and record attempt telemetry."""
        try:
            self.rate_limiter.acquire(host)
            try:
                with self._browser_execution_env(host_state, tier.name):
                    tier_result = tier.scrape_fn(url, max(1, int(effective_timeout)))
                if tier_result.attempts:
                    all_attempts.extend(tier_result.attempts)
                else:
                    all_attempts.append(
                        Attempt(
                            tier=tier.name,
                            success=tier_result.success,
                            error=tier_result.error,
                            error_type=tier_result.error_type,
                            elapsed_ms=tier_result.elapsed_ms,
                            http_status=tier_result.http_status,
                        )
                    )
                return tier_result, None
            finally:
                self.rate_limiter.release(host)
        except Exception as e:
            logger.warning(f"Tier {tier.name} raised exception: {e}")
            all_attempts.append(
                Attempt(
                    tier=tier.name,
                    success=False,
                    error=str(e),
                    error_type=ErrorType.NETWORK_ERROR,
                )
            )
            return None, e

    def _handle_access_assessment(
        self,
        *,
        host: str,
        host_state: HostState,
        tier: ScrapeTier,
        tier_result: ScrapeResult,
        url: str,
        effective_timeout: float,
        all_attempts: list[Attempt],
        start_time: float,
        expected_markers: list[str],
    ) -> tuple[
        ScrapeResult,
        PageAccessAssessment,
        HtmlAnalysis | None,
        ScrapeResult | None,
        ScrapeResult | None,
        str | None,
        bool,
    ]:
        """Classify page access and run adaptive browser retries when needed.

        Returns ``(tier_result, assessment, html_analysis, terminal_result,
        rejected_result, error_key, is_content_rejection)``.
        """
        html_analysis = analyze_if_html(
            tier_result.raw_content,
            url=tier_result.final_url or url,
            content_type=tier_result.content_type,
        )
        assessment = classify_page_access(
            tier_result.raw_content or b"",
            url=url,
            http_status=tier_result.http_status,
            content_type=tier_result.content_type,
            final_url=tier_result.final_url,
            expected_markers=expected_markers,
            render_snapshot=tier_result.render_snapshot,
            analysis=html_analysis,
        )

        if assessment.state == PageAccessState.SOFT_BLOCK:
            block_reason = assessment.reason or "Challenge/interstitial detected"
            logger.debug(f"Soft block detected on {tier.name} for {url}: {block_reason}")
            if "hard" in block_reason.lower() or tier_result.error_type == ErrorType.HARD_BLOCK:
                self._mark_host_blocked(host)
                terminal = ScrapeResult(
                    url=url,
                    success=False,
                    error_type=ErrorType.HARD_BLOCK,
                    error=f"Hard block detected: {block_reason}",
                    blocked_reason=block_reason,
                    tier=tier.name,
                    attempts=all_attempts,
                    elapsed_ms=(time.time() - start_time) * 1000,
                    access_assessment=assessment,
                )
                if self.trace_logger:
                    self.trace_logger.log(terminal)
                return tier_result, assessment, html_analysis, terminal, None, None, False

            adapted = self._retry_browser_and_classify(
                host_state,
                tier,
                url,
                effective_timeout,
                all_attempts,
                start_time,
                expected_markers,
                "Adaptive browser retry still rejected on %s for %s: %s",
            )
            if adapted is not None:
                return adapted[0], adapted[1], adapted[2], None, None, None, False

            host_state.record_tier_attempt(tier.name, success=False)
            rejected = ScrapeResult(
                url=url,
                success=False,
                error=f"Soft block detected: {block_reason}",
                error_type=ErrorType.SOFT_BLOCK,
                blocked_reason=block_reason,
                tier=tier.name,
                elapsed_ms=(time.time() - start_time) * 1000,
                access_assessment=assessment,
            )
            return tier_result, assessment, html_analysis, None, rejected, "soft_block", False

        if assessment.state in (PageAccessState.THIN_CONTENT, PageAccessState.UNKNOWN):
            logger.debug("Insufficient page content on %s: %s", tier.name, assessment.reason)
            adapted = self._retry_browser_and_classify(
                host_state,
                tier,
                url,
                effective_timeout,
                all_attempts,
                start_time,
                expected_markers,
                "Adaptive browser retry remained non-success on %s for %s: %s",
            )
            if adapted is not None:
                return adapted[0], adapted[1], adapted[2], None, None, None, False

            host_state.record_tier_attempt(tier.name, success=False)
            rejected = ScrapeResult(
                url=url,
                success=False,
                error=assessment.reason or "Page loaded without convincing real-content markers",
                error_type=ErrorType.SUCCESS_SIGNAL_FAILED,
                http_status=tier_result.http_status,
                tier=tier.name,
                elapsed_ms=(time.time() - start_time) * 1000,
                access_assessment=assessment,
            )
            return (
                tier_result,
                assessment,
                html_analysis,
                None,
                rejected,
                assessment.state.value,
                True,
            )

        return tier_result, assessment, html_analysis, None, None, None, False

    def _check_wrong_page(
        self,
        url: str,
        host_state: HostState,
        tier: ScrapeTier,
        tier_result: ScrapeResult,
        start_time: float,
    ) -> ScrapeResult | None:
        """Detect canonical/redirect mismatches that serve an unrelated page."""
        if not tier_result.raw_content:
            return None
        wrong, canonical = _detect_wrong_page(url, tier_result.raw_content, tier_result.final_url)
        if not wrong:
            return None
        logger.info(
            "Wrong page for %s: canonical=%s, final=%s",
            _safe_for_log(url),
            _safe_for_log(canonical),
            _safe_for_log(tier_result.final_url),
        )
        host_state.record_tier_attempt(tier.name, success=False)
        return ScrapeResult(
            url=url,
            success=False,
            error=f"Wrong page served (canonical={canonical})",
            error_type=ErrorType.SUCCESS_SIGNAL_FAILED,
            http_status=tier_result.http_status,
            tier=tier.name,
            elapsed_ms=(time.time() - start_time) * 1000,
        )

    def _finalize_tier_success(
        self,
        *,
        url: str,
        host: str,
        host_state: HostState,
        tier: ScrapeTier,
        tier_result: ScrapeResult,
        extracted: str,
        validation: ValidationResult | None,
        access_assessment: PageAccessAssessment,
        expected_markers: list[str],
        all_attempts: list[Attempt],
        start_time: float,
    ) -> ScrapeResult:
        """Persist cache/state for a validated tier win and emit trace log."""
        if tier_result.raw_content:
            self.cache.set_raw(url, tier_result.raw_content)
        if extracted:
            self.cache.set_extracted(url, extracted)

        host_state.best_tier = tier.name
        host_state.record_tier_attempt(tier.name, success=True)
        self.rate_limiter.reset_backoff(host)
        learn_positive_markers(host, access_assessment, expected_markers)

        result = ScrapeResult(
            url=url,
            success=True,
            raw_content=tier_result.raw_content,
            extracted_text=extracted,
            tier=tier.name,
            cached=False,
            http_status=tier_result.http_status,
            content_type=tier_result.content_type,
            final_url=tier_result.final_url,
            elapsed_ms=(time.time() - start_time) * 1000,
            cookies=tier_result.cookies,
            validation=validation,
            access_assessment=access_assessment,
            attempts=all_attempts,
        )
        if self.trace_logger:
            self.trace_logger.log(result)
        return result

    def scrape_url(self, url: str) -> ScrapeResult:
        """Scrape a single URL using tiered escalation, rate limiting, and content checks."""
        host = extract_host(url)
        start_time = time.time()
        all_attempts: list[Attempt] = []

        preflight_result = self._check_preflight_blocks(url, host, all_attempts)
        if preflight_result is not None:
            return preflight_result

        last_result: ScrapeResult | None = None
        content_result: ScrapeResult | None = None
        host_state = self._get_host_state(host)
        expected_markers = get_positive_markers(host)
        tiers_to_try, use_fast_timeout = order_tiers_for_host(
            self.tiers, host_state.best_tier, host
        )
        effective_max_page_time = self.max_page_time

        tier_attempts = 0
        consecutive_failures = 0
        last_error_type: str | None = None

        for tier in tiers_to_try:
            elapsed_total = time.time() - start_time
            if elapsed_total > effective_max_page_time:
                logger.info(
                    f"Page timeout after {elapsed_total:.1f}s (limit: {effective_max_page_time}s): {url} "
                    f"[tried {tier_attempts} tiers]"
                )
                break

            if consecutive_failures >= self.max_consecutive_failures:
                logger.info(
                    f"Stopping after {consecutive_failures} consecutive {last_error_type} failures for {url}"
                )
                break

            if self._should_skip_tier(host, tier.name):
                logger.debug(f"Skipping tier {tier.name} for {host} (circuit breaker)")
                continue

            tier_attempts += 1
            effective_timeout = compute_effective_timeout(
                tier,
                use_fast_timeout=use_fast_timeout,
                remaining_time=effective_max_page_time - elapsed_total,
            )
            if effective_timeout <= 0:
                break

            tier_result, exc = self._execute_tier_attempt(
                host, host_state, tier, url, effective_timeout, all_attempts
            )
            if exc is not None or tier_result is None:
                host_state.record_tier_attempt(tier.name, success=False)
                consecutive_failures, last_error_type = advance_consecutive_failures(
                    last_error_type, consecutive_failures, ErrorType.NETWORK_ERROR.value
                )
                self._random_delay()
                continue

            last_result = tier_result
            if tier_result.http_status == 429:
                from .rate_limit_state import record_rate_limit

                record_rate_limit(host, reason=f"HTTP 429 on tier {tier.name}")
                self.rate_limiter.backoff(host)

            if not tier_result.success:
                _ek = getattr(tier_result.error_type, "value", tier_result.error_type)
                err_key = str(_ek) if _ek is not None else None
                consecutive_failures, last_error_type = advance_consecutive_failures(
                    last_error_type, consecutive_failures, err_key
                )
                if tier_result.error_type == ErrorType.HARD_BLOCK:
                    self._mark_host_blocked(host)
                    hard_result = ScrapeResult(
                        url=url,
                        success=False,
                        error_type=ErrorType.HARD_BLOCK,
                        error=tier_result.error or "Hard block detected",
                        blocked_reason=tier_result.blocked_reason,
                        tier=tier.name,
                        attempts=all_attempts,
                        elapsed_ms=(time.time() - start_time) * 1000,
                    )
                    if self.trace_logger:
                        self.trace_logger.log(hard_result)
                    return hard_result

                host_state.record_tier_attempt(tier.name, success=False)
                self._random_delay()
                continue

            (
                tier_result,
                access_assessment,
                html_analysis,
                terminal,
                rejected,
                assess_key,
                is_content_rejection,
            ) = self._handle_access_assessment(
                host=host,
                host_state=host_state,
                tier=tier,
                tier_result=tier_result,
                url=url,
                effective_timeout=effective_timeout,
                all_attempts=all_attempts,
                start_time=start_time,
                expected_markers=expected_markers,
            )
            if terminal is not None:
                return terminal
            if rejected is not None:
                last_result = rejected
                if is_content_rejection:
                    content_result = rejected
                consecutive_failures, last_error_type = advance_consecutive_failures(
                    last_error_type, consecutive_failures, assess_key
                )
                self._random_delay()
                continue

            wrong_result = self._check_wrong_page(url, host_state, tier, tier_result, start_time)
            if wrong_result is not None:
                last_result = wrong_result
                break

            consecutive_failures = 0
            if tier_result.cookies:
                from datetime import datetime

                host_state.cookies = tier_result.cookies
                host_state.last_clearance_ts = datetime.now()

            extracted, is_binary_skip = extract_tier_text(
                url,
                tier.name,
                tier_result,
                html_analysis,
                score_fn=_score_extracted_text,
                detect_content_type_fn=detect_content_type,
                extract_main_fn=extract_main_content,
                extract_clean_fn=extract_clean_text,
                pdf_extractor_fn=extract_text_from_pdf_via_llm,
            )
            if is_binary_skip or extracted is None:
                host_state.record_tier_attempt(tier.name, success=False)
                consecutive_failures, last_error_type = advance_consecutive_failures(
                    last_error_type, consecutive_failures, "binary_content"
                )
                continue

            validation, quality_failure = evaluate_extracted_quality(
                url,
                tier.name,
                extracted,
                start_time,
                validate_content_fn=validate_content,
                is_quality_fn=is_quality_content,
            )
            if quality_failure is not None:
                last_result = quality_failure
                host_state.record_tier_attempt(tier.name, success=False)
                consecutive_failures, last_error_type = advance_consecutive_failures(
                    last_error_type, consecutive_failures, "quality_failure"
                )
                self._random_delay()
                continue

            return self._finalize_tier_success(
                url=url,
                host=host,
                host_state=host_state,
                tier=tier,
                tier_result=tier_result,
                extracted=extracted,
                validation=validation,
                access_assessment=access_assessment,
                expected_markers=expected_markers,
                all_attempts=all_attempts,
                start_time=start_time,
            )

        result = finalize_failed_scrape(url, last_result, content_result, all_attempts, start_time)
        if self.trace_logger:
            self.trace_logger.log(result)
        return result

    def scrape_urls(
        self,
        urls: list[str],
        max_pages: int | None = None,
    ) -> list[ScrapeResult]:
        """
        Scrape multiple URLs.

        Args:
            urls: List of URLs to scrape
            max_pages: Maximum pages to scrape (default: from rate config)

        Returns:
            List of ScrapeResult for each URL
        """
        if max_pages is None:
            max_pages = 500  # Default from RateLimitConfig

        results = []

        for i, url in enumerate(urls[:max_pages]):
            page_num = i + 1
            total = min(len(urls), max_pages)
            logger.info("Scraping %d/%d: %s", page_num, total, _safe_for_log(url))

            page_start = time.time()
            result = self.scrape_url(url)
            page_secs = time.time() - page_start
            results.append(result)

            # Log progress at INFO so it's always visible
            if result.success:
                logger.info(
                    "  [%.1fs] OK via %s (%d bytes)",
                    page_secs,
                    result.tier,
                    len(result.raw_content or b""),
                )
            else:
                logger.info("  [%.1fs] FAIL: %s", page_secs, _safe_for_log(result.error))

        return results

    def get_host_state(self, host: str) -> HostState | None:
        """Get host state for inspection."""
        with self._host_states_lock:
            return self._host_states.get(host)

    def reset_host_state(self, host: str) -> None:
        """Reset host state (clear circuit breaker)."""
        with self._host_states_lock:
            self._host_states.pop(host, None)

    def reset_all_host_states(self) -> None:
        """Reset all host states."""
        with self._host_states_lock:
            self._host_states.clear()

    def get_stats(self) -> dict:
        """Get orchestrator statistics."""
        with self._host_states_lock:
            states = list(self._host_states.values())
        return {
            "tiers": [t.name for t in self.tiers],
            "hosts_tracked": len(states),
            "hosts_blocked": sum(1 for s in states if s.hard_blocked),
            "cache_stats": {
                "raw_items": len(self.cache.raw_memory),
                "extracted_items": len(self.cache.extracted_memory),
            },
        }
