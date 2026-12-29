"""Cohesive execution helpers extracted from ``primr.core.research_agent``."""

from __future__ import annotations

import asyncio
import glob
import logging
import os
import re
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

_research_agent_logger = logging.getLogger("research_agent")

STANDARD_REPORT_SECTIONS: tuple[str, ...] = (
    "Company Name",
    "Website",
    "Industry",
    "Detailed Products/Services",
    "Unique Selling Proposition (USP)",
    "Mission & Vision",
    "Company History",
    "Key Achievements",
    "Target Audience",
    "Financial Overview",
    "Potential Business Drivers & KPIs",
    "Industry Insights",
    "Potential Business Drivers",
    "Primary Apps or Sources of Data",
    "Main Types of Users",
    "Board of Directors Concerns",
    "Potential Business Value",
    "Strategic Recommendations",
)


def format_elapsed_duration(elapsed: float) -> str:
    """Format elapsed seconds as ``Xm Ys`` or ``Ys``."""
    mins = int(elapsed // 60)
    secs = int(elapsed % 60)
    return f"{mins}m {secs}s" if mins > 0 else f"{secs}s"


def resolve_runtime_plan_rejection(status: str, error_message: str | None) -> tuple[str, str]:
    """Return ``(run_status, user_message)`` when runtime preparation rejects execution."""
    messages = {
        "invalid": error_message or "Unsupported research runtime",
        "approval_required": (
            "Research was not started because no interactive input was available. "
            "After explicit approval, rerun the exact command with --skip-confirm."
        ),
        "cancelled": "Research cancelled by user at cost confirmation",
    }
    final_status = "cancelled" if status == "cancelled" else "failed"
    return final_status, messages[status]


def validate_deep_research_preflight(
    company_name: str | None,
    website: str | None,
    context_files: list[Any] | None,
    gemini_key: str | None,
) -> list[str]:
    """Validate inputs and API key before invoking paid Deep Research stages."""
    errors: list[str] = []
    if not company_name and not website:
        errors.append("Must provide company name or website")
    for f in context_files or []:
        if not os.path.exists(f):
            errors.append(f"Context file not found: {f}")
        elif not os.path.isfile(f):
            errors.append(f"Context path is not a file: {f}")
        elif os.path.getsize(f) == 0:
            errors.append(f"Context file is empty: {f}")
    if not gemini_key:
        errors.append("GEMINI_API_KEY not configured")
    return errors


def make_deep_progress_callback(
    console_obj: Any,
    log_structured_fn: Callable[..., Any],
) -> Callable[[str], None]:
    """Create throttled progress callback for Deep Research orchestration."""
    last_phase: list[str | None] = [None]
    last_update_time = [time.time()]

    def _callback(msg: str) -> None:
        phase = msg.split(" (")[0].strip() if " (" in msg else msg.strip()
        display_msg = msg.lstrip(". ")
        if msg.startswith("  "):
            console_obj.muted(f"  {msg.strip()}")
            log_structured_fn("debug", f"Deep research progress: {msg}")
            return
        if phase and phase != last_phase[0] and not phase.startswith("  "):
            last_phase[0] = phase
            last_update_time[0] = time.time()
            console_obj.info(display_msg)
        elif time.time() - last_update_time[0] > 120:
            last_update_time[0] = time.time()
            console_obj.muted(f"  Still working... {display_msg}")
        log_structured_fn("debug", f"Deep research progress: {msg}")

    return _callback


def run_domain_recon_stage(
    *,
    website: str,
    folder_path: str,
    platforms: tuple[str, ...],
    explicit_platforms: bool,
    platform_selection_source: str,
    extract_domain_fn: Callable[[str], str | None],
    console_obj: Any,
    update_run_state_fn: Callable[..., Any],
    append_run_event_fn: Callable[..., Any],
) -> tuple[tuple[str, ...], str, str | None]:
    """Run tenant reconnaissance and return updated ``(platforms, source, recon_context_path)``."""
    domain = extract_domain_fn(website)
    if not domain:
        return platforms, platform_selection_source, None

    try:
        update_run_state_fn(folder_path, current_phase="recon")
        append_run_event_fn(folder_path, "recon", "started", f"Running recon on {domain}")

        from recon_tool.resolver import resolve_tenant

        from primr.core.platform_mapper import map_platforms, select_strategy_platforms
        from primr.core.recon_context import format_recon_context

        # Python 3.14+ raises on get_event_loop() when no loop is running.
        info, _recon_results = asyncio.run(asyncio.wait_for(resolve_tenant(domain), timeout=15.0))
        detected_platforms = tuple(map_platforms(info.slugs))
        platforms, recon_detected_platforms, platform_selection_source, message = (
            select_strategy_platforms(
                detected_platforms, tuple(platforms) if explicit_platforms else None
            )
        )
        console_obj.info(message)

        recon_text = format_recon_context(info)
        recon_context_path = os.path.join(folder_path, "_recon_context.txt")
        with open(recon_context_path, "w", encoding="utf-8") as f:
            f.write(recon_text)

        console_obj.ok(
            f"Recon: {len(info.services)} services, "
            f"{len(info.insights)} insights, "
            f"strategy platform: {', '.join(platforms)}"
        )
        update_run_state_fn(
            folder_path,
            cloud_vendors=list(platforms),
            strategy_platform_source=platform_selection_source,
            recon_detected_platforms=list(recon_detected_platforms),
            recon_service_count=len(info.services),
            recon_signal_count=len(info.insights),
        )
        append_run_event_fn(
            folder_path, "recon", "completed", f"{len(info.services)} services detected"
        )
        return platforms, platform_selection_source, recon_context_path
    except Exception as exc:
        console_obj.warn(f"Recon: {exc} - continuing without domain intelligence")
        append_run_event_fn(folder_path, "recon", "failed", str(exc))
        return platforms, platform_selection_source, None


def run_post_generation_qa_pass(
    *,
    no_qa: bool,
    docx_path: str | None,
    ai_strategy_path: str | None,
    diagnostics_dir: Path | None,
    display_name: str,
    console_obj: Any,
    logger_obj: Any,
) -> tuple[Any, Any]:
    """Run optional post-generation QA on the standard overview and AI strategy outputs."""
    if no_qa:
        return None, None

    qa_result = None
    ai_strategy_qa_result = None
    try:
        from primr.qa.integration import QAIntegration
        from primr.qa.models import QAOptions

        verbose_mode = hasattr(console_obj, "verbose") and console_obj.verbose
        qa_integration = QAIntegration(
            QAOptions(enabled=True, save_detailed=True, verbose_cli=verbose_mode)
        )

        if docx_path:
            txt_report_path = Path(docx_path).with_suffix(".txt")
            if not txt_report_path.exists() and diagnostics_dir is not None:
                txt_report_path = diagnostics_dir / txt_report_path.name
            if txt_report_path.exists():
                qa_result = qa_integration.run_post_generation_qa(txt_report_path, display_name)

        if ai_strategy_path:
            ai_strategy_txt = Path(ai_strategy_path).with_suffix(".txt")
            if not ai_strategy_txt.exists() and diagnostics_dir is not None:
                ai_strategy_txt = diagnostics_dir / ai_strategy_txt.name
            if ai_strategy_txt.exists():
                ai_strategy_qa_result = qa_integration.run_post_generation_qa(
                    ai_strategy_txt, f"{display_name} (AI Strategy)"
                )
    except Exception as e:
        logger_obj.warning(f"QA analysis failed: {e}")
    return qa_result, ai_strategy_qa_result


def display_standard_qa_grades(
    console_obj: Any, qa_result: Any, ai_strategy_qa_result: Any
) -> None:
    """Display non-zero QA grades inline after standard report generation."""
    qa_grades: list[tuple[str, int]] = []
    if qa_result and qa_result.grade > 0:
        qa_grades.append(("Overview", qa_result.grade))
    if ai_strategy_qa_result and ai_strategy_qa_result.grade > 0:
        qa_grades.append(("AI Strategy", ai_strategy_qa_result.grade))
    if qa_grades:
        console_obj.grades(qa_grades)


def display_deep_strategy_boxes(console_obj: Any, strategy_paths: dict[str, str]) -> None:
    """Display summary boxes for each strategy module generated by Deep Research."""
    if not strategy_paths:
        return
    from primr.prompts.registry import get_registry

    registry = get_registry()
    for strat_key, strategy_path in strategy_paths.items():
        if "_" in strat_key and strat_key.split("_", 1)[0] == "ai":
            base_name = "ai"
            vendor_suffix = f" ({strat_key.split('_', 1)[1].upper()})"
        else:
            base_name = strat_key
            vendor_suffix = ""
        strategy_module = registry.get(base_name)
        strat_display_name = (
            strategy_module.display_name if strategy_module else base_name.replace("_", " ").title()
        )
        console_obj.success_box(
            f"{strat_display_name}{vendor_suffix}", str(Path(strategy_path).resolve())
        )


def run_deep_strategies_stage(
    *,
    strategies_to_run: list[str],
    platforms: tuple[str, ...],
    mode: str,
    company_name: str | None,
    display_name: str,
    raw_md_path: str | None,
    discovery_notes_content: str | None,
    lite_strategy: bool,
    run_output_dir: Path,
    diagnostics_dir: Path | None,
    write_txt: bool,
    folder_path: str,
    refresh_vendor_research: bool,
    generate_strategy_fn: Callable[..., str | None],
    update_run_state_fn: Callable[..., Any],
    append_run_event_fn: Callable[..., Any],
    console_obj: Any,
) -> tuple[dict[str, str], int, Any, Any]:
    """Generate configured strategy modules after Deep Research overview completion."""
    from primr.core.deep_budget import skip_optional_strategy_if_over_budget
    from primr.core.deep_vendor_refresh import prepare_deep_strategy_vendor_refreshes
    from primr.core.strategy_loop import (
        count_strategy_phases,
        record_strategy_completion,
        strategy_display_labels,
        strategy_vendors,
    )
    from primr.core.strategy_outcome import (
        StrategyOutcomeTracker,
        StrategyTaskTracker,
        expected_strategy_targets,
        persist_strategy_outcome,
        strategy_target,
    )
    from primr.core.strategy_prompt_parts import write_strategy_context_bundle

    strategy_paths: dict[str, str] = {}
    strategy_outcome_tracker = StrategyOutcomeTracker(
        expected_strategy_targets(strategies_to_run, platforms)
    )
    strategy_task_tracker = StrategyTaskTracker()
    vendor_refresh_result = prepare_deep_strategy_vendor_refreshes(
        refresh_vendor_research, strategies_to_run, platforms, mode, folder_path
    )

    if strategies_to_run:
        update_run_state_fn(folder_path, current_phase="strategy_generation", status="running")
        append_run_event_fn(
            folder_path,
            "strategy_generation",
            "started",
            "Strategy generation started",
            strategies=strategies_to_run,
        )
        base_phase = 3
        total_phase_count = count_strategy_phases(strategies_to_run, platforms)
        strategy_context_path = write_strategy_context_bundle(folder_path, raw_md_path)

        phase_offset = 0
        for strategy_name in strategies_to_run:
            skip_remaining = False
            for vendor in strategy_vendors(strategy_name, platforms):
                target = strategy_target(strategy_name, vendor)
                if skip_optional_strategy_if_over_budget(
                    mode=mode,
                    optional_strategy_tasks_started=strategy_task_tracker.started_count,
                    vendor_refresh_tasks_started=vendor_refresh_result.started_count,
                    folder_path=folder_path,
                    strategy_name=strategy_name,
                    platform=vendor,
                ):
                    strategy_outcome_tracker.mark_skipped(target)
                    strategy_outcome_tracker.mark_remaining_skipped()
                    skip_remaining = True
                    break

                phase_num = base_phase + phase_offset
                total_phases = base_phase + total_phase_count - 1
                display_strategy_name, vendor_label = strategy_display_labels(
                    strategy_name, vendor, platforms
                )
                console_obj.phase_banner(
                    phase_num,
                    total_phases,
                    f"{display_strategy_name}{vendor_label} Analysis",
                    f"Generating {display_strategy_name.lower()} recommendations{vendor_label.lower()}",
                    "5-10 min",
                )
                strategy_path = generate_strategy_fn(
                    strategy_name=strategy_name,
                    company_name=company_name or display_name,
                    platform=vendor,
                    company_research_path=strategy_context_path or raw_md_path,
                    force_refresh_vendor=False,
                    discovery_notes_content=discovery_notes_content,
                    lite_strategy=lite_strategy,
                    output_dir=run_output_dir,
                    diagnostics_dir=diagnostics_dir,
                    write_txt=write_txt,
                    strategy_task_observer=strategy_task_tracker.observe,
                )
                if strategy_path:
                    record_strategy_completion(
                        strategy_paths=strategy_paths,
                        strategy_name=strategy_name,
                        vendor=vendor,
                        platforms=platforms,
                        output_path=strategy_path,
                        folder_path=folder_path,
                        display_strategy_name=display_strategy_name,
                        vendor_label=vendor_label,
                    )
                    strategy_outcome_tracker.mark_completed(target)
                else:
                    strategy_outcome_tracker.mark_failed(target)
                    append_run_event_fn(
                        folder_path,
                        "strategy_generation",
                        "failed",
                        f"{display_strategy_name}{vendor_label} failed",
                        strategy=strategy_name,
                        platform=vendor,
                    )
                phase_offset += 1
            if skip_remaining:
                break

    strategy_outcome = strategy_outcome_tracker.snapshot()
    persist_strategy_outcome(folder_path, strategy_outcome)
    return (
        strategy_paths,
        strategy_task_tracker.started_count,
        strategy_outcome,
        vendor_refresh_result,
    )


def consolidate_working_folder(folder_path: str) -> str:
    """Consolidate all ``.txt`` files from a working folder into one temp context file."""
    if not os.path.isdir(folder_path):
        raise ValueError(f"Working folder not found: {folder_path}")

    txt_files = glob.glob(os.path.join(folder_path, "*.txt"))
    if not txt_files:
        raise ValueError(f"No .txt files found in {folder_path}")

    basename = os.path.basename(folder_path)
    if re.match(r"^\d{4}-\d{2}-\d{2}", basename):
        company_name = os.path.basename(os.path.dirname(folder_path)).replace("_", " ")
    else:
        company_name = basename.replace("_", " ")

    lines = [
        f"# Research Context: {company_name}",
        f"Source: {folder_path}",
        "",
        "This document contains research findings from the Structured Pipeline.",
        "",
        "---",
        "",
    ]
    for txt_file in sorted(txt_files):
        filename = os.path.basename(txt_file)
        section_name = filename.replace(".txt", "").replace("_", " ").title()
        try:
            with open(txt_file, encoding="utf-8") as f:
                content = f.read().strip()
            if content:
                lines.extend([f"## {section_name}", "", content, "", "---", ""])
        except Exception as e:
            _research_agent_logger.warning(f"Failed to read {txt_file}: {e}")

    # Close mkstemp descriptor before opening path so Windows file writes succeed cleanly.
    content = "\n".join(lines)
    fd, filepath = tempfile.mkstemp(
        suffix=".txt", prefix=f"{company_name.replace(' ', '_')}_context_"
    )
    os.close(fd)
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(content)

    _research_agent_logger.info(f"Consolidated {len(txt_files)} files into {filepath}")
    return filepath


def warn_degraded_search_outcomes(
    context: str,
    search_outcomes: Any,
    *,
    console_obj: Any,
    log_fn: Callable[..., Any],
) -> None:
    """Emit a concise warning when external search queries degrade."""
    if search_outcomes.degraded_queries <= 0:
        return
    detail = search_outcomes.degraded_summary()
    suffix = f" ({detail})" if detail else ""
    console_obj.warn(
        f"{context}: {search_outcomes.degraded_queries}/{search_outcomes.total_queries} "
        f"search queries failed{suffix}"
    )
    log_fn(
        "warning",
        "External search degraded",
        context=context,
        degraded_queries=search_outcomes.degraded_queries,
        total_queries=search_outcomes.total_queries,
        detail=detail,
    )


def collect_standard_external_sources(
    company_name: str,
    website: str | None,
    *,
    max_queries: int,
    max_sources: int,
    query_generator: Callable[..., list[str]],
    search_fn: Callable[..., Any],
    scraper: Callable[..., dict[str, str]],
    url_is_external: Callable[[str, str | None], bool],
    console_obj: Any,
    log_fn: Callable[..., Any],
) -> dict[str, str]:
    """Collect validated external sources for standard mode with typed search visibility."""
    from primr.data.search_utils import SearchOutcomeSummary, search_web_outcome_compat

    external_queries = query_generator(company_name, website, max_queries=max_queries)
    fallback_queries = [
        "news OR press release OR announcement",
        "funding OR acquisition OR partnership",
    ]
    all_queries = list(external_queries)
    for fallback in fallback_queries:
        if len(all_queries) >= max_queries:
            break
        if fallback not in all_queries:
            all_queries.append(fallback)

    external_data: dict[str, str] = {}
    search_outcomes = SearchOutcomeSummary()
    for query in all_queries:
        if len(external_data) >= max_sources:
            break
        outcome = search_web_outcome_compat(query, company_name, website, search_fn=search_fn)
        search_outcomes.record(outcome)
        results = outcome.results
        if not results:
            continue
        filtered = [r for r in results[:5] if url_is_external(r.get("url", ""), website)]
        remaining_slots = max_sources - len(external_data)
        scraped = scraper(
            filtered,
            company_name=company_name,
            website=website,
            max_sources=min(2, remaining_slots),
        )
        external_data.update(scraped)
    warn_degraded_search_outcomes(
        "External source collection",
        search_outcomes,
        console_obj=console_obj,
        log_fn=log_fn,
    )
    return external_data


def gather_strategy_enrichment_evidence(
    section_title: str,
    queries: list[str],
    company_name: str,
    website: str | None,
    source_urls: list[str],
    source_urls_seen: set[str],
    *,
    search_fn: Callable[..., Any],
    scraper: Callable[..., dict[str, str]],
    url_is_external: Callable[[str, str | None], bool],
    console_obj: Any,
    log_fn: Callable[..., Any],
) -> list[str]:
    """Run bounded strategy-enrichment searches with typed outcome warning visibility."""
    from primr.data.search_utils import SearchOutcomeSummary, search_web_outcome_compat

    new_evidence_parts: list[str] = []
    strategy_search_outcomes = SearchOutcomeSummary()
    for q in queries[:2]:
        outcome = search_web_outcome_compat(q, company_name, website, search_fn=search_fn)
        strategy_search_outcomes.record(outcome)
        results = outcome.results
        if not results:
            continue
        filtered = [
            r
            for r in results[:3]
            if url_is_external(r.get("url", ""), website)
            and r.get("url", "") not in source_urls_seen
        ]
        scraped = scraper(
            filtered,
            company_name=company_name,
            website=website,
            max_sources=3,
        )
        for url, content in scraped.items():
            if url not in source_urls_seen:
                source_urls.append(url)
                source_urls_seen.add(url)
                new_evidence_parts.append(f"[Source: {url}]\n{content[:12_000]}")
    warn_degraded_search_outcomes(
        f"Strategy enrichment ({section_title})",
        strategy_search_outcomes,
        console_obj=console_obj,
        log_fn=log_fn,
    )
    return new_evidence_parts
