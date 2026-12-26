"""Pure corpus-building helpers extracted from ``primr.data.scrape``."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import primr.data.scraping as scraping_pkg
from primr.utils.files import get_safe_path, sanitize_filename
from primr.utils.model_policy import submit_with_model_policy

logger = logging.getLogger(__name__)


def write_raw_scrape_file(
    file_path: str | Path,
    url: str,
    tier: str | None,
    structured: Any,
) -> None:
    """Persist one raw scrape record to disk."""
    try:
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(f"URL: {url}\n")
            f.write(f"Tier: {tier}\n")
            f.write(f"Title: {structured.title or 'N/A'}\n")
            f.write(f"Quality: {structured.quality.score:.2f} {structured.quality.flags}\n")
            f.write(f"Metrics: {structured.metrics.char_count} chars, ")
            f.write(f"{structured.metrics.heading_count} headings, ")
            f.write(f"{structured.metrics.paragraph_count} paragraphs, ")
            f.write(f"link_density={structured.metrics.link_density:.2f}, ")
            f.write(f"boilerplate_ratio={structured.metrics.boilerplate_ratio:.2f}\n")
            f.write("-" * 60 + "\n\n")
            f.write(structured.raw_text)
    except Exception as e:
        logger.warning(f"Failed to save raw scrape: {e}")


def load_resume_selected_links(raw_folder: str | None) -> list[str]:
    """Load previously selected links from ``_selected_links.txt`` if present."""
    if not raw_folder:
        return []
    selected_links_file = os.path.join(raw_folder, "_selected_links.txt")
    if not os.path.exists(selected_links_file):
        return []
    links: list[str] = []
    try:
        with open(selected_links_file, encoding="utf-8") as f:
            for raw_line in f:
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                if ". http" in line:
                    links.append(line.split(". ", 1)[1].strip())
                elif line.startswith(("http://", "https://")):
                    links.append(line)
    except Exception as e:
        logger.debug(f"Failed loading selected links resume manifest: {e}")
        return []
    return links


def load_existing_raw_texts(
    raw_folder: str | None,
    *,
    normalize_url_fn: Callable[[str], str],
) -> dict[str, str]:
    """Load previously saved raw scrape text outputs for local resume."""
    if not raw_folder:
        return {}
    existing: dict[str, str] = {}
    try:
        for name in os.listdir(raw_folder):
            if not name.endswith(".txt") or name.startswith("_"):
                continue
            file_path = os.path.join(raw_folder, name)
            try:
                with open(file_path, encoding="utf-8") as f:
                    text = f.read()
                url = ""
                url_marker = "URL:"
                sep_marker = "-" * 60
                for line in text.splitlines()[:6]:
                    if line.startswith(url_marker):
                        url = line.replace(url_marker, "", 1).strip()
                        break
                if not url:
                    continue
                body = text.split(sep_marker, 1)[1].strip() if sep_marker in text else text.strip()
                if body:
                    existing[normalize_url_fn(url)] = body
            except Exception as e:
                logger.debug("Failed parsing raw scrape file %s: %s", name, e)
                continue
    except Exception as e:
        logger.debug(f"Failed loading existing raw scrapes: {e}")
    return existing


def append_scrape_trace(trace_file: str | None, status: str, url: str, detail: str = "") -> None:
    """Append a compact per-page scrape outcome line when tracing is active."""
    if not trace_file:
        return
    try:
        with open(trace_file, "a", encoding="utf-8") as f:
            line = f"{status} | {url}"
            if detail:
                line += f" | {detail}"
            f.write(line + "\n")
    except Exception as e:
        logger.warning(f"Failed to write scrape trace: {e}")


def format_failure_detail(result: scraping_pkg.ScrapeResult) -> str:
    """Extract a readable failure reason when ``result.error`` is empty."""
    if result.error:
        return result.error
    if result.attempts:
        last = result.attempts[-1]
        if last.error:
            return last.error
        if last.error_type:
            return str(last.error_type)
        if last.http_status:
            return f"http_status={last.http_status}"
    if result.error_type:
        return str(result.error_type)
    return "unknown"


def structured_to_clean_text(structured: Any, raw_html: bytes) -> str:
    """Recover usable page text even when structured block rendering is empty."""
    plain_text = str(structured.to_plain_text(include_cta=False)).strip()
    if plain_text:
        return plain_text

    cleaned_text = str(structured.text or "").strip()
    if cleaned_text:
        return cleaned_text

    raw_text = str(structured.raw_text or "").strip()
    if raw_text:
        return raw_text

    return str(scraping_pkg.extract_main_content(raw_html)).strip()


def persist_organization_profile(working_folder: str | None, organization_profile: Any) -> None:
    """Record detected organization classification in ``_run_state.json``."""
    if not working_folder:
        return
    run_state_path = os.path.join(working_folder, "_run_state.json")
    state: dict[str, Any] = {}
    if os.path.exists(run_state_path):
        try:
            with open(run_state_path, encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                state = loaded
        except Exception as e:
            logger.debug("Failed to load run state for org type persistence: %s", e)
            state = {}
    state["organization_type"] = organization_profile.organization_type
    state["organization_type_confidence"] = organization_profile.confidence
    state["organization_type_signals"] = list(organization_profile.signals)
    try:
        with open(run_state_path, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
    except Exception as e:
        logger.warning(f"Failed to persist organization type: {e}")


def persist_selected_links_manifest(
    raw_folder: str | None,
    *,
    company_name: str,
    website: str,
    organization_type: str,
    homepage_access_ok: bool,
    pages_to_scrape: list[str],
) -> None:
    """Persist selected URLs for reproducibility and resume."""
    if not raw_folder:
        return
    selected_links_file = os.path.join(raw_folder, "_selected_links.txt")
    try:
        with open(selected_links_file, "w", encoding="utf-8") as f:
            f.write(f"# Selected links for {company_name}\n")
            f.write(f"# Website: {website}\n")
            f.write(f"# Organization type: {organization_type}\n")
            homepage_note = "excluding homepage" if homepage_access_ok else "recovery mode only"
            f.write(f"# Selected count: {len(pages_to_scrape)} ({homepage_note})\n\n")
            for idx, link in enumerate(pages_to_scrape, start=1):
                f.write(f"{idx:03d}. {link}\n")
    except Exception as e:
        logger.warning(f"Failed to save selected links manifest: {e}")


def evaluate_homepage_access(
    result: scraping_pkg.ScrapeResult,
    *,
    website: str,
    company_name: str,
    append_trace: Callable[[str, str, str], None],
) -> tuple[scraping_pkg.ScrapeResult, bool, str | None, str | None]:
    """Validate homepage content markers and classify page accessibility."""
    homepage_tier = result.tier if result.success else None
    homepage_recovery_reason: str | None = None

    if result.success and result.raw_content:
        expected_markers: list[str] = []
        if company_name:
            expected_markers.extend(
                token.lower()
                for token in re.split(r"[^a-zA-Z0-9]+", company_name)
                if len(token) >= 4
            )
        host = (urlparse(website).hostname or "").lower().removeprefix("www.")
        host_tokens = [token for token in host.split(".") if len(token) >= 4]
        expected_markers.extend(
            [*host_tokens[:2], *scraping_pkg.host_markers.get_positive_markers(host)]
        )

        homepage_assessment = scraping_pkg.classify_page_access(
            result.raw_content,
            url=website,
            final_url=getattr(result, "final_url", website),
            http_status=getattr(result, "http_status", None),
            content_type=getattr(result, "content_type", None),
            expected_markers=expected_markers,
        )
        if homepage_assessment.state != scraping_pkg.PageAccessState.SUCCESS:
            homepage_recovery_reason = homepage_assessment.reason or "Homepage blocked"
            append_trace(
                "BLOCK",
                website,
                "homepage via orchestrator rejected: "
                f"{homepage_assessment.state.value} ({homepage_assessment.reason or 'inconclusive'})",
            )
            rejected = scraping_pkg.ScrapeResult(
                url=website,
                success=False,
                error=homepage_assessment.reason or "Homepage blocked",
                error_type=(
                    scraping_pkg.ErrorType.SOFT_BLOCK
                    if homepage_assessment.state == scraping_pkg.PageAccessState.SOFT_BLOCK
                    else scraping_pkg.ErrorType.SUCCESS_SIGNAL_FAILED
                ),
                tier=result.tier,
                access_assessment=homepage_assessment,
            )
            return rejected, False, None, homepage_recovery_reason

        scraping_pkg.host_markers.learn_positive_markers(
            host, homepage_assessment, expected_markers
        )
        return result, True, homepage_tier, homepage_recovery_reason

    access_assessment = getattr(result, "access_assessment", None)
    if access_assessment and getattr(access_assessment, "reason", None):
        homepage_recovery_reason = access_assessment.reason
    return result, False, homepage_tier, homepage_recovery_reason


def resolve_homepage_html(
    result: scraping_pkg.ScrapeResult,
    homepage_access_ok: bool,
    homepage_tier: str | None,
    homepage_recovery_reason: str | None,
    *,
    website: str,
    resume_selected_urls_prefetch: list[str],
    resumed_text_pages_prefetch: dict[str, str],
    normalize_url_fn: Callable[[str], str],
    append_trace: Callable[[str, str, str], None],
) -> tuple[bytes, bool, str | None, str | None]:
    """Resolve usable homepage HTML bytes or local resume state."""
    if not result.success or not result.raw_content:
        homepage_norm = normalize_url_fn(website)
        if resume_selected_urls_prefetch and homepage_norm in resumed_text_pages_prefetch:
            append_trace("RESUME", website, "using local homepage content after live fetch failure")
            return b"", False, "resume-local", homepage_recovery_reason
        reason = homepage_recovery_reason or result.error or "Homepage blocked"
        append_trace(
            "RECOVER",
            website,
            f"homepage unavailable, trying first-party fallback: {reason}",
        )
        return b"", False, None, reason

    append_trace("OK", website, f"homepage via {homepage_tier or result.tier}")
    return result.raw_content, homepage_access_ok or True, homepage_tier, homepage_recovery_reason


def apply_page_limit_and_announce(
    selected_urls: list[str],
    *,
    in_scope_count: int,
    max_pages: int | None,
    homepage_access_ok: bool,
    console_obj: Any,
) -> list[str]:
    """Trim selected URLs to ``max_pages`` while accounting for the homepage slot."""
    total_found = len(selected_urls)
    homepage_slot = 1 if homepage_access_ok else 0
    if max_pages and max_pages < total_found + homepage_slot:
        allowed_pages = max_pages - homepage_slot
        console_obj.found(f"{in_scope_count} links {console_obj._arrow} {max_pages} selected")
        return selected_urls[:allowed_pages]
    if total_found == 0:
        console_obj.found(
            "1 page (homepage only)" if homepage_access_ok else "0 recovery pages found"
        )
        return []
    if homepage_access_ok:
        console_obj.found(f"{in_scope_count} links {console_obj._arrow} {total_found} selected")
    else:
        console_obj.found(f"{in_scope_count} recovery links selected")
    return selected_urls


def seed_homepage_content(
    homepage_html: bytes,
    *,
    website: str,
    result: scraping_pkg.ScrapeResult,
    homepage_access_ok: bool,
    raw_folder: str | None,
    write_executor: ThreadPoolExecutor | None,
    normalize_url_fn: Callable[[str], str],
) -> tuple[
    dict[str, scraping_pkg.ScrapeResult],
    list[tuple[str, bytes]],
    dict[str, Any],
    set[str],
    int,
]:
    """Seed initial scrape state and duplicate-content hashes with homepage output."""
    scraped_results: dict[str, scraping_pkg.ScrapeResult] = {}
    raw_pages: list[tuple[str, bytes]] = []
    structured_cache: dict[str, Any] = {}
    seen_content_hashes: set[str] = set()
    success_count = 0

    homepage_normalized = normalize_url_fn(website)
    if homepage_access_ok and homepage_html:
        scraped_results[homepage_normalized] = scraping_pkg.ScrapeResult(
            url=website,
            success=True,
            raw_content=homepage_html,
            tier=result.tier,
        )
        raw_pages.append((homepage_normalized, homepage_html))
        success_count = 1

        if raw_folder and write_executor is not None:
            try:
                structured = scraping_pkg.extract_structured_content(homepage_html, website)
                structured_cache[homepage_normalized] = structured
                raw_file = os.path.join(raw_folder, "homepage.txt")
                write_executor.submit(
                    write_raw_scrape_file, raw_file, website, result.tier, structured
                )
            except Exception as e:
                logger.warning(f"Failed to save homepage raw scrape: {e}")

        try:
            hp_text = scraping_pkg.extract_main_content(homepage_html)
            if hp_text and hp_text.strip():
                seen_content_hashes.add(
                    hashlib.md5(hp_text.encode(), usedforsecurity=False).hexdigest()
                )
        except Exception as e:
            logger.warning("Homepage content hash failed: %s", e)

    return scraped_results, raw_pages, structured_cache, seen_content_hashes, success_count


def _scrape_one_page(
    page_url: str, orchestrator: scraping_pkg.ScrapeOrchestrator
) -> tuple[scraping_pkg.ScrapeResult, float]:
    page_start = time.time()
    result = orchestrator.scrape_url(page_url)
    return result, time.time() - page_start


class ScrapePageProcessor:
    """Manage pilot validation, concurrent scraping, deduplication, and raw persistence."""

    def __init__(
        self,
        *,
        website: str,
        total: int,
        pilot_count: int,
        scrape_start: float,
        suggest_skip_validation: bool,
        homepage_access_ok: bool,
        raw_folder: str | None,
        trace_file: str | None,
        normalize_url_fn: Callable[[str], str],
        evaluate_pilot_fn: Callable[..., dict[str, Any]],
        abort_hint_fn: Callable[..., str],
        console_obj: Any,
        scraped_results: dict[str, scraping_pkg.ScrapeResult],
        raw_pages: list[tuple[str, bytes]],
        structured_cache: dict[str, Any],
        seen_content_hashes: set[str],
        success_count: int,
        write_executor: ThreadPoolExecutor | None,
    ) -> None:
        self.website = website
        self.total = total
        self.pilot_count = pilot_count
        self.scrape_start = scrape_start
        self.suggest_skip_validation = suggest_skip_validation
        self.homepage_access_ok = homepage_access_ok
        self.raw_folder = raw_folder
        self.trace_file = trace_file
        self.normalize_url_fn = normalize_url_fn
        self.evaluate_pilot_fn = evaluate_pilot_fn
        self.abort_hint_fn = abort_hint_fn
        self.console_obj = console_obj
        self.scraped_results = scraped_results
        self.raw_pages = raw_pages
        self.structured_cache = structured_cache
        self.seen_content_hashes = seen_content_hashes
        self.success_count = success_count
        self.write_executor = write_executor
        self.page_times: list[float] = []
        self.dup_count = 0
        self.pilot_attempts = 0
        self.pilot_success = 0
        self.pilot_chars_total = 0

    def _handle_pilot_completion(self) -> bool:
        if self.pilot_attempts >= self.pilot_count:
            return False
        self.pilot_attempts += 1
        if self.pilot_attempts != self.pilot_count:
            return False

        pilot_eval = self.evaluate_pilot_fn(
            pilot_success=self.pilot_success,
            pilot_attempts=self.pilot_attempts,
            pilot_chars_total=self.pilot_chars_total,
        )
        success_rate = float(pilot_eval["success_rate"])
        avg_chars = int(pilot_eval["avg_chars"])
        append_scrape_trace(
            self.trace_file,
            "PILOT",
            self.website,
            (
                f"attempts={self.pilot_attempts}, success={self.pilot_success}, "
                f"success_rate={success_rate:.2f}, avg_chars={avg_chars}"
            ),
        )
        if pilot_eval["rich_content_relief"]:
            logger.info(
                f"Pilot success rate low ({success_rate:.0%}) but content "
                f"is rich ({avg_chars} avg chars from {self.pilot_success} pages) - proceeding"
            )
            return False
        if pilot_eval["should_abort"]:
            self.console_obj.clear_line()
            self.console_obj.fail(
                "Pilot scrape validation failed "
                f"({self.pilot_success}/{self.pilot_attempts} ok, avg {avg_chars} chars)"
            )
            self.console_obj.muted(
                "  Defensive stop: initial sample quality too low to trust full crawl"
            )
            self.console_obj.muted(
                "  " + self.abort_hint_fn(suggest_skip_validation=self.suggest_skip_validation)
            )
            self.console_obj.muted(
                "  Or tune SCRAPE_PILOT_* env vars (ex: SCRAPE_PILOT_MIN_CHARS=700)"
            )
            return True
        return False

    def _record_success(
        self, page_url: str, normalized: str, result: scraping_pkg.ScrapeResult, path: str
    ) -> None:
        text_for_hash = result.extracted_text or ""
        content_hash = (
            hashlib.md5(text_for_hash.encode(), usedforsecurity=False).hexdigest()
            if text_for_hash
            else ""
        )
        if content_hash and content_hash in self.seen_content_hashes:
            self.dup_count += 1
            logger.info(f"Duplicate content for {page_url} - skipping")
            append_scrape_trace(self.trace_file, "DUP", page_url, f"tier={result.tier}")
            return

        if content_hash:
            self.seen_content_hashes.add(content_hash)

        self.scraped_results[normalized] = result
        assert result.raw_content is not None
        self.raw_pages.append((normalized, result.raw_content))
        self.success_count += 1
        logger.debug(f"Scraped {page_url} via {result.tier}")
        append_scrape_trace(self.trace_file, "OK", page_url, f"tier={result.tier}")
        if self.pilot_attempts < self.pilot_count:
            self.pilot_success += 1
            self.pilot_chars_total += len(result.extracted_text or "")

        if self.raw_folder and self.write_executor is not None:
            try:
                structured = scraping_pkg.extract_structured_content(result.raw_content, page_url)
                self.structured_cache[normalized] = structured
                url_tag = hashlib.md5(normalized.encode(), usedforsecurity=False).hexdigest()[:8]
                raw_file = get_safe_path(
                    Path(self.raw_folder),
                    f"page_{sanitize_filename(path, max_length=42)}_{url_tag}.txt",
                )
                self.write_executor.submit(
                    write_raw_scrape_file, raw_file, page_url, result.tier, structured
                )
            except Exception as e:
                logger.warning(f"Failed to save raw scrape: {e}")

    def process_result(
        self,
        page_url: str,
        normalized: str,
        result: scraping_pkg.ScrapeResult,
        page_elapsed: float,
    ) -> bool:
        """Process one completed page scrape and return True if pilot validation aborts."""
        path = urlparse(page_url).path or "/"
        path_display = path[:30] + "..." if len(path) > 30 else path
        self.page_times.append(page_elapsed)

        if not result.success:
            logger.debug(f"Failed {page_url}: {result.error}")
            append_scrape_trace(self.trace_file, "FAIL", page_url, format_failure_detail(result))
        elif result.raw_content:
            self._record_success(page_url, normalized, result, path)
        else:
            logger.warning(f"Failed to scrape {page_url}: {result.error}")
            append_scrape_trace(self.trace_file, "FAIL", page_url, format_failure_detail(result))

        if self._handle_pilot_completion():
            return True

        completed = len(self.scraped_results)
        avg_time = sum(self.page_times) / len(self.page_times) if self.page_times else 0
        remaining_pages = self.total - completed
        eta_seconds = avg_time * remaining_pages if remaining_pages > 0 else 0
        self.console_obj.scrape_progress(
            completed,
            self.total,
            path_display,
            self.scrape_start,
            eta_seconds=eta_seconds,
            ok_count=self.success_count,
        )
        return False

    def run_pilot_and_concurrent_scrape(
        self,
        pages_to_scrape: list[str],
        orchestrator: scraping_pkg.ScrapeOrchestrator,
        attempted_urls: set[str],
    ) -> bool:
        """Run sequential pilot validation followed by bounded 3-worker concurrent scraping."""
        pilot_pages = pages_to_scrape[: self.pilot_count]
        post_pilot_pages = pages_to_scrape[self.pilot_count :]

        for i, page_url in enumerate(pilot_pages):
            normalized = self.normalize_url_fn(page_url)
            if normalized in self.scraped_results or normalized in attempted_urls:
                continue
            attempted_urls.add(normalized)

            display_index = i + 2 if self.homepage_access_ok else i + 1
            logger.debug(f"Scraping page {display_index}/{self.total}: {page_url}")
            append_scrape_trace(
                self.trace_file, "TRY", page_url, f"attempt {display_index}/{self.total}"
            )
            path = urlparse(page_url).path or "/"
            path_display = path[:30] + "..." if len(path) > 30 else path
            self.console_obj.scrape_progress(
                display_index,
                self.total,
                path_display,
                self.scrape_start,
                ok_count=self.success_count,
            )

            result, page_elapsed = _scrape_one_page(page_url, orchestrator)
            if self.process_result(page_url, normalized, result, page_elapsed):
                return True

        if not post_pilot_pages:
            return False

        with ThreadPoolExecutor(max_workers=3) as scrape_pool:
            futures: dict[Any, tuple[str, str]] = {}
            for i, page_url in enumerate(post_pilot_pages, start=self.pilot_count):
                normalized = self.normalize_url_fn(page_url)
                if normalized in self.scraped_results or normalized in attempted_urls:
                    continue
                attempted_urls.add(normalized)

                display_index = i + 2 if self.homepage_access_ok else i + 1
                logger.debug(f"Scraping page {display_index}/{self.total}: {page_url}")
                append_scrape_trace(
                    self.trace_file, "TRY", page_url, f"attempt {display_index}/{self.total}"
                )
                future = submit_with_model_policy(
                    scrape_pool, _scrape_one_page, page_url, orchestrator
                )
                futures[future] = (page_url, normalized)

            for future in as_completed(futures):
                page_url, normalized = futures[future]
                try:
                    result, page_elapsed = future.result()
                except Exception as e:
                    logger.warning(f"Scrape worker error for {page_url}: {e}")
                    append_scrape_trace(self.trace_file, "FAIL", page_url, f"worker error: {e}")
                    continue
                self.process_result(page_url, normalized, result, page_elapsed)

        return False


def extract_final_corpus(
    raw_pages: list[tuple[str, bytes]],
    structured_cache: dict[str, Any],
    resumed_text_pages: dict[str, str],
) -> dict[str, str]:
    """Build final clean-text mapping with boilerplate removal and local resume merge."""
    scraped_content: dict[str, str] = {}
    if len(raw_pages) >= 3:
        bp_filter = scraping_pkg.BoilerplateFilter()
        for url, raw_html in raw_pages:
            structured = structured_cache.get(url) or scraping_pkg.extract_structured_content(
                raw_html, url
            )
            bp_filter.add_page(structured.raw_text)
        bp_filter.compute_boilerplate(threshold=0.3)
        if len(bp_filter.boilerplate_lines) > 0:
            logger.debug(f"Detected {len(bp_filter.boilerplate_lines)} boilerplate patterns")
        for url, raw_html in raw_pages:
            structured = scraping_pkg.extract_structured_content(raw_html, url, bp_filter)
            clean_text = structured_to_clean_text(structured, raw_html)
            if clean_text.strip():
                scraped_content[url] = clean_text
    else:
        for url, raw_html in raw_pages:
            structured = structured_cache.get(url) or scraping_pkg.extract_structured_content(
                raw_html, url
            )
            clean_text = structured_to_clean_text(structured, raw_html)
            if clean_text.strip():
                scraped_content[url] = clean_text

    for url, text in resumed_text_pages.items():
        if url not in scraped_content and text.strip():
            scraped_content[url] = text

    return scraped_content
