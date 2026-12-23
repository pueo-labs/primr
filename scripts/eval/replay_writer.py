"""Replay the fast-mode workbook and section-writing stages on frozen evidence.

Dev/eval tool only (not a shipped CLI command; see #409). Loads a completed
run directory via ``primr.core.frozen_replay.load_frozen_writer_inputs`` and
performs zero live scraping, web search, or hiring collection.

Cost gate (matches ``scripts/eval/provider_bakeoff.py``): prints a fresh
writer-stage estimate first, refuses to make model calls without ``--yes``,
and aborts if the projected cost exceeds ``--max-cost`` (default $2.00).

Usage:
    uv run --no-sync python scripts/eval/replay_writer.py <run_dir> --dry-run
    uv run --no-sync python scripts/eval/replay_writer.py <run_dir> --tag cand --yes --max-cost 2.0
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

from primr.config.model_registry import GrokTier
from primr.config.models import PrimrModels
from primr.core.frozen_replay import FrozenWriterInputs, load_frozen_writer_inputs
from primr.utils.atomic_io import atomic_write_text
from primr.utils.console import console
from primr.utils.cost_estimator import MODE_ESTIMATES

DEFAULT_MAX_COST_USD = 2.00


def estimate_writer_cost(
    reasoning_model: str,
    writing_model: str,
) -> dict[str, Any]:
    """Estimate conservative workbook + section-writing spend for one replay."""
    profile = MODE_ESTIMATES["fast"]
    reasoning_in = int(profile.get("grok_reasoning_input_tokens", 100_000))
    reasoning_out = int(profile.get("grok_reasoning_output_tokens", 5_000))
    writing_in = int(profile.get("grok_writing_input_tokens", 1_750_000))
    writing_out = int(profile.get("grok_writing_output_tokens", 95_000))
    # Skip gap analysis when replaying frozen post-gap inputs (~80% of reasoning left).
    replay_reasoning_in = int(reasoning_in * 0.8)
    replay_reasoning_out = int(reasoning_out * 0.8)

    reasoning_cost = PrimrModels.calculate_cost_conservative(
        reasoning_model, replay_reasoning_in, replay_reasoning_out
    )
    writing_cost = PrimrModels.calculate_cost_conservative(writing_model, writing_in, writing_out)
    return {
        "reasoning_model": reasoning_model,
        "writing_model": writing_model,
        "reasoning_input_tokens": replay_reasoning_in,
        "reasoning_output_tokens": replay_reasoning_out,
        "writing_input_tokens": writing_in,
        "writing_output_tokens": writing_out,
        "reasoning_cost_usd": round(reasoning_cost, 4),
        "writing_cost_usd": round(writing_cost, 4),
        "total_estimated_usd": round(reasoning_cost + writing_cost, 4),
    }


def _resolve_models(
    reasoning_override: str | None,
    writing_override: str | None,
) -> tuple[str, str]:
    default_reasoning, default_writing = PrimrModels.get_grok_models(GrokTier.HYBRID)
    return (reasoning_override or default_reasoning, writing_override or default_writing)


def _output_dir_for(run_dir: Path, tag: str) -> Path:
    safe_tag = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in tag).strip("_")
    if not safe_tag:
        safe_tag = "replay"
    return run_dir.parent / f"{run_dir.name}_replay_{safe_tag}"


def _run_replay(
    frozen: FrozenWriterInputs,
    *,
    output_dir: Path,
    reasoning_model: str,
    writing_model: str,
) -> int:
    from primr.core.fast_run_collection import _new_recovery_executor
    from primr.core.fast_run_sections import write_report_sections
    from primr.core.fast_run_workbook import generate_analysis_workbook
    from primr.core.research_agent import _fast_coherence_pass, _write_section_with_retry

    output_dir.mkdir(parents=True, exist_ok=True)
    executor = _new_recovery_executor(str(output_dir))
    analysis_workbook, _session = generate_analysis_workbook(
        company_label=frozen.company_label,
        website=frozen.website,
        raw_corpus=frozen.raw_corpus,
        external_sources_raw=frozen.external_sources_raw,
        combined_insights=frozen.combined_insights,
        grok_reasoning=reasoning_model,
        grok_reasoning_effort=None,
        continuous_reasoning=False,
        reasoning_session=None,
        recovery_executor=executor,
        folder_path=str(output_dir),
        total_phases=2,
        prebuilt_day1_block=frozen.hypothesis_block,
    )
    sections_result = write_report_sections(
        company_label=frozen.company_label,
        website=frozen.website,
        analysis_workbook=analysis_workbook,
        raw_corpus=frozen.raw_corpus,
        external_sources_raw=frozen.external_sources_raw,
        source_urls=list(frozen.source_urls),
        grok_writing=writing_model,
        write_section=_write_section_with_retry,
        cohere_report=_fast_coherence_pass,
        recovery_executor=executor,
        folder_path=str(output_dir),
        total_phases=2,
    )
    if not sections_result.report_content:
        console.error("Replay produced no report content.")
        return 1
    atomic_write_text(output_dir / "report.md", sections_result.report_content)
    atomic_write_text(
        output_dir / "replay_meta.json",
        json.dumps(
            {
                "frozen_inventory": frozen.inventory(),
                "reasoning_model": reasoning_model,
                "writing_model": writing_model,
                "written_sections": sections_result.written_sections,
                "total_words": sections_result.total_words,
            },
            indent=2,
        )
        + "\n",
    )
    console.ok(f"Replay written to {output_dir / 'report.md'}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Replay workbook and section-writing stages on frozen evidence (#409)."
    )
    parser.add_argument("run_dir", help="Completed fast-mode run directory to replay.")
    parser.add_argument("--tag", default="candidate", help="Tag for the sibling output folder.")
    parser.add_argument("--reasoning-model", default=None, help="Override reasoning model id.")
    parser.add_argument("--writing-model", default=None, help="Override writing model id.")
    parser.add_argument(
        "--max-cost",
        type=float,
        default=DEFAULT_MAX_COST_USD,
        help=f"Refuse to run if estimated spend exceeds this USD cap (default: {DEFAULT_MAX_COST_USD:.2f}).",
    )
    parser.add_argument("--dry-run", action="store_true", help="Print estimate and inventory only.")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable summary JSON.")
    parser.add_argument("--yes", action="store_true", help="Approve billable replay execution.")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if not math.isfinite(args.max_cost) or args.max_cost < 0:
        console.error(f"Refusing replay: invalid --max-cost {args.max_cost!r}")
        return 2
    try:
        frozen = load_frozen_writer_inputs(args.run_dir)
    except ValueError as exc:
        console.error(str(exc))
        return 1

    reasoning_model, writing_model = _resolve_models(args.reasoning_model, args.writing_model)
    estimate = estimate_writer_cost(reasoning_model, writing_model)
    output_dir = _output_dir_for(frozen.run_dir, args.tag)
    summary = {
        "inventory": frozen.inventory(),
        "estimate": estimate,
        "output_dir": str(output_dir),
        "max_cost_usd": args.max_cost,
        "live_collection": False,
    }

    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        console.info(f"Frozen source: {frozen.source} (complete={frozen.is_complete})")
        if frozen.degraded_missing:
            console.warn(f"Missing frozen artifacts: {', '.join(frozen.degraded_missing)}")
        console.info(
            f"Projected replay spend: ${estimate['total_estimated_usd']:.4f} "
            f"(cap: ${args.max_cost:.2f}; live collection: none)"
        )
        console.info(f"Output directory: {output_dir}")

    if args.dry_run:
        return 0
    if estimate["total_estimated_usd"] > args.max_cost:
        console.error(
            f"Refusing replay: estimated ${estimate['total_estimated_usd']:.4f} "
            f"exceeds --max-cost ${args.max_cost:.2f}"
        )
        return 2
    if not args.yes:
        console.error("Refusing billable replay without --yes (use --dry-run to inspect).")
        return 2

    return _run_replay(
        frozen,
        output_dir=output_dir,
        reasoning_model=reasoning_model,
        writing_model=writing_model,
    )


if __name__ == "__main__":
    sys.exit(main())
