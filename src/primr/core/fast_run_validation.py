"""Fast-run cross-validation + enrichment stage (roadmap #23, Batch E).

Extracted from stage 6 (Phase 5 banner) of ``perform_fast_research``. Reviews
the assembled report for weak sections and contradictions, enriches flagged
sections with targeted external evidence under a per-section deadline, splices
regenerated sections back into the report serially, and resolves contradictions
with a structure-preservation guard.

The one behavioral addition over the original verbatim extraction is the
``--budget`` checkpoints (see inline notes): this phase is optional quality
polish on an already-assembled report, so when an active run budget reaches its
ceiling, the remaining enrichment and the contradiction-resolution call are
skipped and the report ships. Gates the irreversible act (spend), never the
reasoning, mirroring the Phase-2 deepening and Phase-6 strategy checkpoints.

Tangle points handled here (refactor map #2 and #4):

- ``_enrich_section_work`` binds its queries as a default argument to defeat
  the late-binding-in-closure trap, and returns its URL discoveries
  explicitly; the merge back into the caller's ``source_urls`` /
  ``source_urls_seen`` happens in the outer loop. Those two collections are
  MUTATED IN PLACE; the caller's objects accumulate the new URLs, exactly as
  the inline code did.
- The regex splice loop is strictly serial: each regenerated section is
  spliced into ``report_content`` before the next pattern is searched, so
  later matches depend on earlier splices. Never parallelize or reorder.

Precision note: the enrichment workers call ``search_web`` /
``scrape_external_sources_validated`` with the RAW ``company_name`` (possibly
None), not the display label. This is preserved exactly, which is why this function
takes both ``company_name`` and ``company_label``.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from primr.core.report_cleanup import _preserves_report_structure
from primr.core.run_state_io import _update_run_state
from primr.core.section_regeneration import _fast_regenerate_section
from primr.data.scrape import scrape_external_sources_validated
from primr.data.search_utils import SearchOutcomeSummary, search_web_with_outcome
from primr.pipeline.llm_failover import LLMRole, call_with_failover
from primr.utils.async_utils import detach_running_workers
from primr.utils.atomic_io import atomic_write_text
from primr.utils.console import console
from primr.utils.logging_config import get_logger
from primr.utils.observability import log_structured
from primr.utils.run_budget import (
    get_run_budget,
    observed_session_spend,
    skip_stage_if_over_budget,
)
from primr.utils.url_helpers import web_url_is_external

logger = get_logger("core.fast_run_validation")


@dataclass(frozen=True)
class CrossValidationResult:
    """Outputs of the cross-validation stage that the orchestrator threads onward."""

    report_content: str
    unresolved_contradictions: int
    sections_enriched: int
    cv_search_count: int


def _apply_surgical_contradiction_edits(
    report_content: str,
    response: str,
) -> tuple[str | None, int]:
    """Apply a JSON list of ``{"find": ..., "replace": ...}`` surgical edits.

    Returns ``(patched_content, applied_count)`` when ``response`` parses as a
    JSON list of edit objects, or ``(None, 0)`` when ``response`` is not a JSON
    edit list (allowing callers to fall back to full-report validation).
    """
    text = response.strip()
    if text.startswith("```"):
        first_nl = text.find("\n")
        text = text[first_nl + 1 :] if first_nl != -1 else text[3:]
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
        text = text.strip()
    if not text.startswith("["):
        return None, 0
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None, 0
    if not isinstance(parsed, list):
        return None, 0

    patched = report_content
    applied = 0
    for item in parsed:
        if not isinstance(item, Mapping):
            continue
        find_text = item.get("find")
        replace_text = item.get("replace")
        if not isinstance(find_text, str) or not isinstance(replace_text, str):
            continue
        if not find_text or find_text == replace_text:
            continue
        if patched.count(find_text) != 1:
            continue
        # Never allow a surgical edit to drop or alter ## section headings.
        orig_headings = re.findall(r"^##\s+.+$", find_text, re.MULTILINE)
        new_headings = re.findall(r"^##\s+.+$", replace_text, re.MULTILINE)
        if orig_headings != new_headings:
            continue
        patched = patched.replace(find_text, replace_text, 1)
        applied += 1
    return patched, applied


def _normalize_review_output(
    output: object,
) -> tuple[dict[str, object], bool, list[dict[str, object]], list[str]]:
    """Return bounded, type-safe findings from an untrusted model response."""
    if isinstance(output, Mapping):
        review = dict(output)
        failed = bool(review.pop("_failed", False))
    else:
        logger.warning(
            "Cross-validation returned %s instead of an object; ignoring findings",
            type(output).__name__,
        )
        review = {}
        failed = True

    raw_weak_sections = review.get("weak_sections", [])
    weak_sections = (
        [dict(item) for item in raw_weak_sections if isinstance(item, Mapping)][:3]
        if isinstance(raw_weak_sections, list)
        else []
    )
    raw_contradictions = review.get("contradictions", [])
    contradictions = (
        [item.strip() for item in raw_contradictions if isinstance(item, str) and item.strip()][:3]
        if isinstance(raw_contradictions, list)
        else []
    )
    review["weak_sections"] = weak_sections
    review["contradictions"] = contradictions
    return review, failed, weak_sections, contradictions


def _record_cv_search_outcomes(
    folder_path: str,
    cv_result: dict[str, object],
    search_outcomes: SearchOutcomeSummary,
) -> None:
    """Warn on degraded cross-validation searches and persist typed counts."""
    if search_outcomes.total_queries <= 0:
        return
    summary = search_outcomes.to_dict()
    cv_result["search_outcomes"] = summary
    if search_outcomes.degraded_queries > 0:
        degraded_detail = search_outcomes.degraded_summary()
        suffix = f" ({degraded_detail})" if degraded_detail else ""
        console.warn(
            f"{search_outcomes.degraded_queries}/{search_outcomes.total_queries} "
            f"cross-validation search queries failed{suffix} - enrichment coverage may be reduced"
        )
        log_structured(
            "warning",
            "Cross-validation search queries failed",
            failed=search_outcomes.degraded_queries,
            total=search_outcomes.total_queries,
            search_outcomes=summary,
        )
    try:
        _update_run_state(folder_path, cv_search_outcomes=summary)
    except (OSError, TypeError, ValueError) as exc:
        logger.warning("Cross-validation search outcomes could not be persisted: %s", exc)


def _is_external_candidate(candidate: object, website: str | None) -> bool:
    """Return whether a search result is a valid URL outside the company site."""
    if not isinstance(candidate, dict):
        return False
    url = candidate.get("url")
    if not isinstance(url, str) or not url.strip():
        return False
    return web_url_is_external(url, website)


def _resolve_cv_stage_models(
    folder_path: str,
    grok_reasoning: str,
    grok_writing: str,
    cv_route_start: float,
) -> tuple[str, str, Any, Any, bool]:
    """Resolve routing overrides for cross-validation; signal unavailability."""
    from primr.ai import stage_routing

    reasoning_model = grok_reasoning
    writing_model = grok_writing
    cv_route = None
    cv_usage_before = None
    try:
        cv_route = stage_routing.resolve_stage_model(
            "fast.cross_validation",
            legacy_model_type="reasoning",
        )
        log_structured("info", "Cross-validation route selected", **cv_route.log_metadata())
        if getattr(cv_route, "execution_mode", "llm") == "unavailable":
            failure = stage_routing.stage_route_failure_class(cv_route)
            stage_routing.record_stage_route_usage(
                folder_path,
                cv_route,
                outcome="fallback",
                input_items=1,
                output_items=0,
                duration_seconds=time.monotonic() - cv_route_start,
                failure_class=failure,
            )
            console.warn(f"Cross-validation skipped ({failure}); report not quality-checked")
            return reasoning_model, writing_model, cv_route, cv_usage_before, True
        if cv_route.model_name:
            reasoning_model = cv_route.model_name
        # Writing-side regeneration reuses the writing legacy type when available.
        writing_route = stage_routing.resolve_stage_model(
            "fast.report_sections",
            legacy_model_type="writing",
        )
        if (
            writing_route.model_name
            and getattr(writing_route, "execution_mode", "llm") != "unavailable"
        ):
            writing_model = writing_route.model_name
        cv_usage_before = stage_routing.capture_stage_usage()
    except Exception as exc:
        logger.warning("Cross-validation route resolution failed: %s", exc, exc_info=True)
    return reasoning_model, writing_model, cv_route, cv_usage_before, False


def _enrich_single_weak_section(
    ws: dict[str, object],
    *,
    company_name: str | None,
    company_label: str,
    website: str | None,
    report_content: str,
    heading_lookup: dict[str, str],
    source_urls: list[str],
    source_urls_seen: set[str],
    analysis_workbook: str,
    writing_model: str,
    cv_search_outcomes: SearchOutcomeSummary,
    enriched_records: list[dict[str, object]],
    deadline_seconds: float,
) -> tuple[str, int, int]:
    """Enrich one flagged weak section within a bounded thread deadline."""
    raw_title = str(ws.get("title", "")).lstrip("#").strip()
    raw_queries = ws.get("queries", [])
    queries = [str(q) for q in raw_queries[:3]] if isinstance(raw_queries, list) else []
    if not raw_title or not queries:
        return report_content, 0, 0

    section_title = heading_lookup.get(raw_title.lower(), raw_title)

    # Bind `_queries` as a default arg to defeat late-binding-in-closure traps.
    def _enrich_section_work(
        _queries: list[str] = queries,
    ) -> tuple[list[str], int, list[str]]:
        local_evidence: list[str] = []
        local_new_sources = 0
        local_urls: list[str] = []
        local_urls_seen: set[str] = set()
        for q in _queries:
            outcome = search_web_with_outcome(q, company_name, website)
            cv_search_outcomes.record(outcome)
            results = outcome.results
            if not results:
                continue
            filtered = [
                r
                for r in results[:3]
                if _is_external_candidate(r, website)
                and r["url"] not in source_urls_seen
                and r["url"] not in local_urls_seen
            ]
            scraped = scrape_external_sources_validated(
                filtered,
                company_name=company_name,
                website=website,
                max_sources=3,
            )
            for url, content in scraped.items():
                if url in source_urls_seen or url in local_urls_seen:
                    continue
                local_urls.append(url)
                local_urls_seen.add(url)
                local_evidence.append(f"[Source: {url}]\n{content[:12_000]}")
                local_new_sources += 1
        return local_evidence, local_new_sources, local_urls

    from concurrent.futures import ThreadPoolExecutor, as_completed
    from concurrent.futures import TimeoutError as _FutTimeout

    new_evidence_parts: list[str] = []
    cv_new_sources = 0
    _enrich_pool = ThreadPoolExecutor(max_workers=1)
    search_delta = len(queries)  # count queries even if abandoned
    with console.timed_operation(f"Enriching: {section_title}"):
        fut = _enrich_pool.submit(_enrich_section_work)
        try:
            for completed in as_completed([fut], timeout=deadline_seconds):
                _evidence, _new_count, _urls = completed.result()
                new_evidence_parts = _evidence
                cv_new_sources = _new_count
                for url in _urls:
                    if url not in source_urls_seen:
                        source_urls.append(url)
                        source_urls_seen.add(url)
        except _FutTimeout:
            console.warn(
                f"Enrichment deadline ({int(deadline_seconds)}s) "
                f"exceeded for '{section_title}'; abandoning this section "
                f"and continuing"
            )
            return report_content, search_delta, 0
        except Exception as exc:
            logger.warning("Enrichment worker for %s failed: %s", section_title, exc)
            return report_content, search_delta, 0
        finally:
            _enrich_pool.shutdown(wait=False, cancel_futures=True)
            detach_running_workers(_enrich_pool)

    if not new_evidence_parts:
        return report_content, search_delta, 0

    enriched_records.append(
        {
            "section_title": section_title,
            "queries": list(queries),
            "new_evidence_parts": list(new_evidence_parts),
            "new_urls": list(source_urls[-cv_new_sources:]) if cv_new_sources else [],
        }
    )
    new_evidence = "\n\n".join(new_evidence_parts)

    section_pattern = re.compile(
        rf"(^## {re.escape(section_title)}\r?\n.*?)(?=\r?\n## |\Z)",
        re.DOTALL | re.MULTILINE,
    )
    match = section_pattern.search(report_content)
    if not match:
        log_structured(
            "warning",
            "Cross-validation: section not found in report",
            section=section_title,
        )
        return report_content, search_delta, 0

    original_section = match.group(1)
    with console.timed_operation(f"Rewriting: {section_title}"):
        regenerated = _fast_regenerate_section(
            company_label,
            website,
            section_title,
            original_section,
            analysis_workbook,
            new_evidence,
            source_urls,
            model=writing_model,
        )

    if regenerated and regenerated != original_section:
        if not regenerated.endswith("\n"):
            regenerated += "\n"
        updated = report_content[: match.start()] + regenerated + report_content[match.end() :]
        console.ok(f"Enriched: {section_title} ({cv_new_sources} new source(s))")
        return updated, search_delta, 1
    return report_content, search_delta, 0


def _resolve_report_contradictions(
    company_label: str,
    report_content: str,
    contradictions: list[str],
    writing_model: str,
) -> tuple[str, int]:
    """Attempt surgical contradiction fixes while preserving report structure."""
    contradiction_list = "\n".join(f"- {c}" for c in contradictions)
    resolve_prompt = f"""You are editing a strategic report about {company_label}.

The cross-validation pass found these contradictions between sections:

{contradiction_list}

For EACH contradiction:
1. Determine which value has the strongest source/evidence
2. Standardize the report to use that value consistently
3. Add a confidence label if the value is uncertain

RULES:
- Do NOT delete, summarize, or condense any sections, paragraphs, or content
- Make ONLY surgical edits to the specific contradictory passages/values
- Do NOT rewrite prose; change only the conflicting data points or claims
- When sources disagree and neither is a filing, keep the more conservative labeled estimate. Do not replace a filing figure with a band.
- Add "(Estimated)" or "(Reported)" labels to standardized values
- Preserve all ## headings, [cite: N] references, and structure

Return ONLY a JSON array of surgical edits:
[{{"find": "<exact unique passage from report>", "replace": "<corrected passage>"}}]
If no safe surgical edit is needed, return []. No preamble.

--- REPORT ---
{report_content}
--- END ---"""

    try:
        resolved = call_with_failover(
            LLMRole.WRITING,
            resolve_prompt,
            preferred_model=writing_model,
            max_tokens=4096,
            temperature=0.2,
            system_prompt=(
                "You are a fact-checker standardizing contradictory data points across report sections."
            ),
        )
        if not resolved or not resolved.strip():
            return report_content, len(contradictions)
        patched, applied_edits = _apply_surgical_contradiction_edits(report_content, resolved)
        if patched is not None:
            if applied_edits > 0 and _preserves_report_structure(report_content, patched):
                console.ok(
                    f"Resolved {len(contradictions)} contradiction(s) ({applied_edits} surgical edit(s))"
                )
                return patched, 0
            if applied_edits == 0:
                logger.warning(
                    "Contradiction resolution returned no applicable unique surgical edits, keeping original"
                )
            else:
                logger.warning(
                    "Contradiction surgical edits altered report structure, keeping original"
                )
            return report_content, len(contradictions)

        resolved_words = len(resolved.split())
        original_words = len(report_content.split())
        if _preserves_report_structure(report_content, resolved):
            console.ok(f"Resolved {len(contradictions)} contradiction(s)")
            return resolved, 0
        logger.warning(
            "Contradiction resolution changed structure too much (%d to %d words or headings changed), keeping original",
            original_words,
            resolved_words,
        )
    except Exception as resolve_err:
        logger.warning("Contradiction resolution failed: %s", resolve_err)
    return report_content, len(contradictions)


def _persist_cv_diagnostics_and_usage(
    *,
    folder_path: str,
    cv_result: dict[str, object],
    enriched_records: list[dict[str, object]],
    report_content: str,
    sections_enriched: int,
    unresolved_contradictions: int,
    cv_failed: bool,
    cv_route: Any,
    cv_route_start: float,
    cv_usage_before: Any,
) -> None:
    """Persist cross-validation diagnostics and record stage route telemetry."""
    cv_output_path = Path(folder_path) / "cross_validation.json"
    try:
        atomic_write_text(cv_output_path, json.dumps(cv_result, indent=2) + "\n")
    except (OSError, TypeError, ValueError) as exc:
        logger.warning("Cross-validation diagnostic could not be persisted: %s", exc)
    frozen_cv_path = Path(folder_path) / "_frozen_cv_enrichment.json"
    try:
        atomic_write_text(
            frozen_cv_path,
            json.dumps(
                {"version": 1, "sections": enriched_records},
                ensure_ascii=False,
            ),
        )
    except (OSError, TypeError, ValueError) as exc:
        logger.warning("Frozen cross-validation enrichment could not be persisted: %s", exc)

    report_section_count = len(re.findall(r"^## ", report_content, re.MULTILINE))
    cv_stats = [
        ("Sections reviewed", str(report_section_count)),
        ("Enriched", str(sections_enriched)),
    ]
    if cv_failed:
        cv_stats.append(("Status", "FAILED"))
    console.phase_complete("Cross-Validation", cv_stats)

    if cv_route is not None:
        from primr.ai import stage_routing as stage_routing_mod

        stage_routing_mod.record_stage_route_usage(
            folder_path,
            cv_route,
            outcome="fallback" if cv_failed else "selected",
            input_items=1,
            output_items=sections_enriched + (0 if unresolved_contradictions else 1),
            duration_seconds=time.monotonic() - cv_route_start,
            failure_class="cross_validation_failed" if cv_failed else None,
            usage_delta=stage_routing_mod.stage_usage_delta(cv_usage_before)
            if cv_usage_before is not None
            else None,
        )


def cross_validate_and_enrich(
    *,
    company_name: str | None,
    company_label: str,
    website: str | None,
    report_content: str,
    source_urls: list[str],
    source_urls_seen: set[str],
    review_report: Callable[..., dict[str, object]],
    analysis_workbook: str,
    grok_reasoning: str,
    grok_writing: str,
    reasoning_session: Any,
    recovery_executor: Any,
    folder_path: str,
    total_phases: int,
) -> CrossValidationResult:
    """Review the report, enrich weak sections, resolve contradictions."""

    def _over_budget(stage_label: str) -> bool:
        """True when an active ``--budget`` has been reached.

        Spend is computed lazily only when a budget is active, so the no-budget
        path (the default) does not inspect provider usage at all.
        """
        if get_run_budget() is None:
            return False
        return skip_stage_if_over_budget(observed_session_spend(), stage_label)

    console.phase_banner(
        5,
        total_phases,
        "Cross-Validation",
        "Reviewing report for gaps and weak sections",
        "2-4 min",
    )

    cv_route_start = time.monotonic()
    reasoning_model, writing_model, cv_route, cv_usage_before, cv_unavailable = (
        _resolve_cv_stage_models(
            folder_path=folder_path,
            grok_reasoning=grok_reasoning,
            grok_writing=grok_writing,
            cv_route_start=cv_route_start,
        )
    )
    if cv_unavailable:
        return CrossValidationResult(
            report_content=report_content,
            unresolved_contradictions=0,
            sections_enriched=0,
            cv_search_count=0,
        )

    from primr.core.cli_labels import model_provider_label

    with console.timed_operation(
        f"Reviewing report quality via {model_provider_label(reasoning_model)}"
    ):
        from primr.pipeline.integration import cross_validate_with_recovery

        def _do_cross_validate() -> dict[str, object]:
            return review_report(
                company_label,
                website,
                report_content,
                source_urls,
                model=reasoning_model,
                reasoning_session=reasoning_session,
            )

        _cv_stage_result = cross_validate_with_recovery(
            recovery_executor, _do_cross_validate, folder_path
        )
        if _cv_stage_result.success:
            review_output = _cv_stage_result.output
        else:
            logger.info("Cross-validation skipped: %s", _cv_stage_result.skip_reason)
            review_output = {"weak_sections": [], "contradictions": [], "_failed": True}

    cv_result, cv_failed, weak_sections, contradictions = _normalize_review_output(review_output)
    unresolved_contradictions = len(contradictions)
    sections_enriched = 0
    cv_search_count = 0
    cv_search_outcomes = SearchOutcomeSummary()
    enriched_records: list[dict[str, object]] = []

    if cv_failed:
        console.warn("Cross-validation failed; report was not quality-checked")
    elif weak_sections:
        console.ok(f"Review complete: {len(weak_sections)} section(s) flagged for enrichment")
        report_headings = re.findall(r"^## (.+)$", report_content, re.MULTILINE)
        heading_lookup = {h.lower().strip(): h for h in report_headings}
        _enrich_section_deadline_s = 300.0  # 5 min hard cap per section
        for ws in weak_sections:
            if _over_budget("remaining cross-validation enrichment"):
                break
            report_content, search_delta, enriched_delta = _enrich_single_weak_section(
                ws,
                company_name=company_name,
                company_label=company_label,
                website=website,
                report_content=report_content,
                heading_lookup=heading_lookup,
                source_urls=source_urls,
                source_urls_seen=source_urls_seen,
                analysis_workbook=analysis_workbook,
                writing_model=writing_model,
                cv_search_outcomes=cv_search_outcomes,
                enriched_records=enriched_records,
                deadline_seconds=_enrich_section_deadline_s,
            )
            cv_search_count += search_delta
            sections_enriched += enriched_delta
    else:
        console.ok("Review complete: no sections flagged for enrichment")

    _record_cv_search_outcomes(folder_path, cv_result, cv_search_outcomes)

    for c in contradictions:
        console.info(f"Contradiction noted: {c[:100]}")

    if contradictions and not _over_budget("contradiction resolution"):
        report_content, unresolved_contradictions = _resolve_report_contradictions(
            company_label, report_content, contradictions, writing_model
        )

    _persist_cv_diagnostics_and_usage(
        folder_path=folder_path,
        cv_result=cv_result,
        enriched_records=enriched_records,
        report_content=report_content,
        sections_enriched=sections_enriched,
        unresolved_contradictions=unresolved_contradictions,
        cv_failed=cv_failed,
        cv_route=cv_route,
        cv_route_start=cv_route_start,
        cv_usage_before=cv_usage_before,
    )

    return CrossValidationResult(
        report_content=report_content,
        unresolved_contradictions=unresolved_contradictions,
        sections_enriched=sections_enriched,
        cv_search_count=cv_search_count,
    )
