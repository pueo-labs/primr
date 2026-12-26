"""Research-command completion assessment and structured handoff."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from primr.core.strategy_outcome import StrategyOutcome
from primr.core.vendor_refresh_outcome import VendorRefreshOutcome
from primr.utils.console import console
from primr.utils.logging_config import get_logger

logger = get_logger(__name__)


@dataclass(frozen=True)
class ResearchFulfillmentAssessment:
    """Canonical completion assessment for one research artifact and run state."""

    status: str
    strategy_outcome: StrategyOutcome | None
    vendor_refresh_outcome: VendorRefreshOutcome | None
    state_available: bool
    run_state_path: str | None


def assess_research_fulfillment(
    result_path: str | None,
    working_folder: str | None,
) -> ResearchFulfillmentAssessment:
    """Assess requested work without emitting output or opening the artifact."""

    from primr.core.strategy_outcome import load_strategy_outcome
    from primr.core.vendor_refresh_outcome import load_vendor_refresh_outcome

    strategy_outcome = load_strategy_outcome(working_folder)
    refresh_outcome = load_vendor_refresh_outcome(working_folder)
    state_available = strategy_outcome is not None and refresh_outcome is not None
    incomplete = bool(
        (strategy_outcome and strategy_outcome.requires_nonzero_exit)
        or (refresh_outcome and refresh_outcome.requires_nonzero_exit)
    )
    return ResearchFulfillmentAssessment(
        status=_fulfillment_status(
            result_path,
            state_available=state_available,
            incomplete=incomplete,
        ),
        strategy_outcome=strategy_outcome,
        vendor_refresh_outcome=refresh_outcome,
        state_available=state_available,
        run_state_path=_run_state_path(working_folder),
    )


def finalize_research_command(
    *,
    result_path: str | None,
    run_context: dict[str, str],
    company_name: str,
    website: str,
    mode: str,
    json_output: bool,
    open_after: bool,
    open_result: Callable[[str], None],
) -> int:
    """Return truthful CLI status while preserving a completed base artifact."""

    working_folder = run_context.get("working_folder")
    from primr.core.research_artifact_binding import bind_primary_artifact

    binding_available = bind_primary_artifact(working_folder, result_path)
    assessment = assess_research_fulfillment(result_path, working_folder)
    strategy_outcome = assessment.strategy_outcome
    refresh_outcome = assessment.vendor_refresh_outcome
    state_path = assessment.run_state_path
    state_available = assessment.state_available
    strategy_incomplete = bool(strategy_outcome and strategy_outcome.requires_nonzero_exit)
    refresh_incomplete = bool(refresh_outcome and refresh_outcome.requires_nonzero_exit)
    fulfillment_status = assessment.status

    if strategy_incomplete and not json_output:
        _warn_strategy_outcome(strategy_outcome, result_path, state_path)
    if refresh_incomplete and not json_output:
        _warn_refresh_outcome(refresh_outcome, result_path, state_path)
    if result_path and not state_available and not json_output:
        _warn_unknown_outcome_state(result_path, state_path)
    if (
        result_path
        and working_folder
        and Path(result_path).is_file()
        and not binding_available
        and not json_output
    ):
        console.warn(
            "Resume verification could not bind this report to its run state. "
            "A later batch run will require a fresh estimate."
        )

    if open_after and result_path and not json_output:
        open_result(result_path)
    _write_requested_leadership_brief(
        run_context,
        result_path=result_path,
        company_name=company_name,
        website=website,
        json_output=json_output,
    )
    _record_tracked_company_run(
        result_path=result_path,
        working_folder=working_folder,
        company_name=company_name,
        fulfillment_status=fulfillment_status,
        run_state_path=state_path,
    )

    if json_output:
        from primr.core.cli_output import emit_json, research_result_json

        emit_json(
            research_result_json(
                result_path,
                company=company_name,
                website=website,
                mode=mode,
                strategy_outcome=strategy_outcome,
                vendor_refresh_outcome=refresh_outcome,
                fulfillment_status=fulfillment_status,
                outcome_state_status="available" if state_available else "unavailable",
                run_state_path=state_path,
            )
        )

    elif result_path or working_folder:
        from primr.core.collection_coverage import load_run_coverage
        from primr.output.collection_coverage import show_collection_coverage

        show_collection_coverage(load_run_coverage(working_folder), console)
        console.text("Next: primr --list-recent" if result_path else "Next: primr doctor")

    return 0 if fulfillment_status == "completed" else 1


def _safe_run_state_file(working_folder: str | None) -> Path | None:
    """Return validated regular ``_run_state.json`` path when safe and present."""
    if not working_folder:
        return None
    from primr.utils.fs_safety import path_contains_link_or_reparse_point

    folder = Path(working_folder)
    if path_contains_link_or_reparse_point(folder):
        return None
    state_path = folder / "_run_state.json"
    if path_contains_link_or_reparse_point(state_path) or not state_path.is_file():
        return None
    resolved_folder = folder.resolve()
    resolved_state = state_path.resolve()
    if resolved_state.parent != resolved_folder:
        return None
    return resolved_state


def load_leadership_request_state(working_folder: str | None) -> bool:
    """Return True when ``_run_state.json`` records ``leadership_requested=True``."""
    state_path = _safe_run_state_file(working_folder)
    if state_path is None:
        return False
    try:
        payload = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(payload, dict) and payload.get("leadership_requested") is True


def persist_leadership_request_state(working_folder: str | None, *, requested: bool) -> bool:
    """Record ``leadership_requested=True`` inside an existing ``_run_state.json``."""
    if not requested:
        return False
    state_path = _safe_run_state_file(working_folder)
    if state_path is None:
        return False
    try:
        payload = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(payload, dict):
        return False
    if payload.get("leadership_requested") is True:
        return True
    payload["leadership_requested"] = True
    from primr.utils.atomic_io import atomic_write_text

    atomic_write_text(state_path, json.dumps(payload, indent=2) + "\n")
    return True


def _write_requested_leadership_brief(
    run_context: dict[str, str],
    *,
    result_path: str | None,
    company_name: str,
    website: str,
    json_output: bool,
) -> None:
    """Write the leadership brief beside a completed report using local files only."""

    working_folder = run_context.get("working_folder")
    explicitly_requested = run_context.get("leadership") == "requested"
    if (
        not (explicitly_requested or load_leadership_request_state(working_folder))
        or not result_path
    ):
        return
    report = Path(result_path)
    if not report.is_file():
        return
    if explicitly_requested:
        persist_leadership_request_state(working_folder, requested=True)
    from primr.core.leadership_brief import write_leadership_artifacts
    from primr.data.leadership_extraction import extract_first_party_leadership_sources

    try:
        sources = extract_first_party_leadership_sources(
            working_folder,
            company_name=company_name,
            website=website,
        )
    except Exception as exc:
        logger.debug("First-party leadership extraction failed for %s: %s", company_name, exc)
        sources = ()

    written = write_leadership_artifacts(
        report.parent,
        company_name,
        website,
        sources,
        enabled=True,
    )
    if written is not None and not json_output:
        console.info(f"Leadership context: {written.markdown_path}")


def _record_tracked_company_run(
    *,
    result_path: str | None,
    working_folder: str | None,
    company_name: str,
    fulfillment_status: str,
    run_state_path: str | None,
) -> None:
    """Record a body-free run pointer only if the company is already opted-in tracked."""

    if not result_path or not company_name.strip():
        return
    if fulfillment_status not in {"completed", "partial"}:
        return
    report = Path(result_path)
    if not report.is_file():
        return

    try:
        from primr.agentic.company_profiles import CompanyProfileStore

        store = CompanyProfileStore()
        if store.get_profile(company_name) is None:
            return
        run_id = Path(working_folder).name if working_folder else report.stem
        artifacts: list[str] = [str(report)]
        twin_ext = ".docx" if report.suffix.lower() == ".md" else ".md"
        twin = report.with_suffix(twin_ext)
        if twin.is_file():
            artifacts.append(str(twin))
        manifest = run_state_path if run_state_path and Path(run_state_path).is_file() else None
        store.record_run(
            company_name,
            run_id,
            status=fulfillment_status,
            artifacts=artifacts,
            manifest_path=manifest,
        )
    except Exception as exc:
        logger.debug("Tracked company run recording skipped for %s: %s", company_name, exc)
        return


def _run_state_path(working_folder: str | None) -> str | None:
    if not working_folder:
        return None
    return str((Path(working_folder) / "_run_state.json").resolve())


def _fulfillment_status(
    result_path: str | None,
    *,
    state_available: bool,
    incomplete: bool,
) -> str:
    if not result_path or not Path(result_path).is_file():
        return "failed"
    if not state_available:
        return "unknown"
    return "partial" if incomplete else "completed"


def _items(values: tuple[str, ...]) -> str:
    return ", ".join(values) if values else "none"


def _warn_strategy_outcome(
    outcome: StrategyOutcome,
    result_path: str | None,
    state_path: str | None,
) -> None:
    console.warn(
        f"Strategy fulfillment {outcome.status.upper()}. "
        f"Completed: {_items(outcome.completed_targets)}. "
        f"Failed: {_items(outcome.failed_targets)}. "
        f"Skipped: {_items(outcome.skipped_targets)}. "
        f"Base report preserved: {result_path}. Run state: {state_path}. "
        "Review a fresh dry-run before retrying only the unresolved targets."
    )


def _warn_refresh_outcome(
    outcome: VendorRefreshOutcome,
    result_path: str | None,
    state_path: str | None,
) -> None:
    console.warn(
        f"Vendor refresh fulfillment {outcome.status.upper()}. "
        f"Completed: {_items(outcome.completed_vendors)}. "
        f"Failed: {_items(outcome.failed_vendors)}. "
        f"Skipped: {_items(outcome.skipped_vendors)}. "
        f"Base report preserved: {result_path}. Run state: {state_path}. "
        "Review a fresh dry-run before retrying only the unresolved vendors."
    )


def _warn_unknown_outcome_state(result_path: str, state_path: str | None) -> None:
    console.warn(
        "Outcome verification is unavailable because the run state is missing or unreadable. "
        f"Base report preserved: {result_path}. Run state: {state_path or 'unavailable'}. "
        "Inspect the run state and logs before assuming requested strategy or refresh work completed."
    )
