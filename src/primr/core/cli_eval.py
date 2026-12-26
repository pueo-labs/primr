"""Versioned model/profile evaluation handler extracted from ``primr.core.cli``.

Kept separate from ``primr.core.cli`` to keep command orchestration modular and
acyclic; caller composition passes CLI-level monkeypatch hooks explicitly.
"""

from __future__ import annotations

import csv
import io
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any


def _validate_eval_inputs(
    config: Any,
    console: Any,
) -> tuple[Path, Path, Path | None] | int:
    """Validate eval options, initialize ``eval_dir``, and write optional manifest."""
    from primr.core import model_eval
    from primr.core.cli_local_stage_eval import maybe_handle_standing_corpus_inspect_only

    if not config.eval_id:
        console.error("--eval-id is required for --eval")
        console.info("Usage: primr --eval --eval-id eval-2026-02-r1")
        return 1

    inspect_only = maybe_handle_standing_corpus_inspect_only(config, console)
    if inspect_only is not None:
        return inspect_only

    if config.eval_baseline not in config.eval_profiles:
        console.error(
            f"--eval-baseline '{config.eval_baseline}' must be included in --eval-profiles"
        )
        return 1

    unknown_profiles = [p for p in config.eval_profiles if model_eval.get_eval_profile(p) is None]
    if unknown_profiles:
        registered = ", ".join(model_eval.list_eval_profile_names())
        console.error(
            f"Unregistered eval profile(s): {', '.join(unknown_profiles)}. "
            f"Registered slots: {registered}."
        )
        console.info(
            "Register a new slot with primr.core.model_eval.register_eval_profile() "
            "before running eval against it."
        )
        return 1
    if model_eval.get_eval_profile(config.eval_baseline) is None:
        console.error(f"--eval-baseline '{config.eval_baseline}' is not a registered profile slot.")
        return 1

    eval_root = Path(config.eval_root)
    try:
        eval_dir = model_eval._safe_eval_dir(eval_root, config.eval_id)
    except ValueError as exc:
        console.error(f"Invalid --eval-id: {exc}")
        return 1
    eval_dir.mkdir(parents=True, exist_ok=True)

    manifest_path = Path(config.eval_manifest) if config.eval_manifest else None
    if config.eval_company and manifest_path is None:
        buf = io.StringIO()
        csv.writer(buf, lineterminator="\n").writerows([["company"], [config.eval_company.strip()]])
        manifest_path = eval_dir / "eval_company_manifest.csv"
        manifest_path.write_text(buf.getvalue(), encoding="utf-8")

    return eval_root, eval_dir, manifest_path


def _run_missing_eval_runs(
    config: Any,
    *,
    eval_root: Path,
    eval_dir: Path,
    manifest_path: Path | None,
    console: Any,
) -> int | None:
    """Execute missing company/profile pairs when ``--eval-run-missing`` is set."""
    from primr.config.config import OUTPUT_DIR
    from primr.core import cli_eval_spend, model_eval
    from primr.core.research_agent import perform_research

    if not config.eval_run_missing:
        return None
    if not manifest_path:
        console.error(
            "--eval-run-missing requires --eval-manifest (CSV with company/company_name + website)"
        )
        return 1
    if config.eval_max_new_runs <= 0:
        console.error("--eval-run-missing requires --eval-max-new-runs > 0")
        return 1
    if not cli_eval_spend.valid_eval_spend_ceiling(config.eval_max_estimated_cost):
        console.error("--eval-run-missing requires --eval-max-estimated-cost > 0")
        return 1

    current = model_eval.evaluate_outputs(
        eval_id=config.eval_id,
        eval_root=eval_root,
        profiles=config.eval_profiles,
        baseline=config.eval_baseline,
        quality_ratio_threshold=config.eval_quality_ratio_threshold,
        cost_ratio_threshold=config.eval_cost_ratio_threshold,
        manifest_path=manifest_path,
    )
    if not current.missing_pairs:
        return None

    websites: dict[str, str] = {}
    with open(manifest_path, encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for manifest_row in reader:
            name = (
                (manifest_row.get("company") or manifest_row.get("company_name") or "")
                .strip()
                .lower()
            )
            website = (manifest_row.get("website") or manifest_row.get("url") or "").strip()
            if name and website:
                websites[name] = website

    to_run = current.missing_pairs[: config.eval_max_new_runs]
    estimated_total = sum(
        cli_eval_spend.estimate_eval_profile_cost(profile) for _, profile in to_run
    )
    if estimated_total > config.eval_max_estimated_cost:
        console.error(
            f"Estimated cost for planned runs (${estimated_total:.2f}) exceeds cap "
            f"(${config.eval_max_estimated_cost:.2f})."
        )
        console.info("Increase --eval-max-estimated-cost or lower --eval-max-new-runs.")
        return 1

    console.step("Eval run-missing")
    spend_gate = cli_eval_spend.approve_eval_spend(config, estimated_total, "eval run-missing")
    if spend_gate is not None:
        return spend_gate
    console.info(f"Executing {len(to_run)} run(s), estimated <= ${estimated_total:.2f}")
    cli_eval_spend.execute_eval_run_missing(
        to_run=to_run,
        websites=websites,
        eval_dir=eval_dir,
        max_cost_usd=float(config.eval_max_estimated_cost),
        output_dir=OUTPUT_DIR,
        perform_research=perform_research,
    )
    return None


def _print_eval_scorecard(config: Any, eval_result: Any, console: Any) -> None:
    """Print summary scorecard lines and missing-pair status to the console."""
    console.banner("Eval Scorecard")
    console.info(f"Eval ID: {config.eval_id}")
    console.info(f"Profiles: {', '.join(config.eval_profiles)}")
    console.info(f"Baseline: {config.eval_baseline}")
    console.blank()
    for row in eval_result.decision_rows:
        console.info(f"- {row}")
    console.blank()
    has_any_reports = any(summary.report_count > 0 for summary in eval_result.profile_summaries)
    if not has_any_reports:
        console.warn("No reports found for this eval id yet.")
        console.info(
            "Place outputs under output/evals/<eval-id>/<profile>/ or run with --eval-run-missing."
        )
    elif eval_result.missing_pairs:
        console.warn(f"Missing profile/company pairs: {len(eval_result.missing_pairs)}")
        console.info("Re-run with --eval-run-missing plus spend caps to fill gaps.")
    else:
        console.ok("All profile/company pairs present.")
    console.info(f"Scorecard: {eval_result.scorecard_md}")
    console.info(f"CSV: {eval_result.scorecard_csv}")


def _run_grok_judge_pass(
    config: Any,
    eval_result: Any,
    candidate_profiles: list[str],
    console: Any,
) -> list[Any]:
    """Run Grok pairwise LLM judging across candidate profiles within budget."""
    from primr.core import model_eval

    judge_metadata = model_eval.LLMJudgeMetadata(
        provider=config.eval_judge_provider,
        model=config.eval_judge_model,
    )
    all_rows: list[Any] = []
    judge_cost = 0.0
    for candidate_profile in candidate_profiles:
        rows, profile_cost = model_eval.run_grok_judge(
            eval_result=eval_result,
            baseline_profile=config.eval_baseline,
            candidate_profile=candidate_profile,
            max_pairs=max(1, config.eval_judge_max_pairs),
            passes=max(1, config.eval_judge_passes),
            max_cost_usd=max(0.0, config.eval_judge_max_cost - judge_cost),
            model=config.eval_judge_model,
        )
        all_rows.extend(rows)
        judge_cost += profile_cost
        if config.eval_judge_max_cost > 0 and judge_cost >= config.eval_judge_max_cost:
            break
    judge_path = Path(config.eval_root) / config.eval_id / "llm_judge.json"
    model_eval.write_llm_judge_report(
        judge_path, all_rows, round(judge_cost, 4), metadata=judge_metadata
    )
    console.info(f"LLM judge rows: {len(all_rows)}")
    console.info(f"LLM judge cost: ${judge_cost:.4f}")
    console.info(f"LLM judge output: {judge_path}")
    return all_rows


def _run_local_judge_sweep(
    config: Any,
    eval_result: Any,
    candidate_profiles: list[str],
    resolve_local_judge_models: Callable[[Any], tuple[list[str], list[str]]],
    console: Any,
) -> tuple[list[Any], int]:
    """Run local Ollama pairwise judge sweep across resolved local models."""
    from primr.core import model_eval

    judge_models, missing_models = resolve_local_judge_models(config)
    if config.eval_judge_model_list:
        console.info(f"Local judge model list: {config.eval_judge_model_list}")
    if missing_models:
        console.warn(
            "Skipping local judge models not installed in Ollama: " + ", ".join(missing_models)
        )
    if not judge_models:
        console.error("No local judge models available after resolving the requested list.")
        return [], 1

    sweep_results: list[tuple[Any, list[Any], float]] = []
    last_rows: list[Any] = []
    console.info(f"Resolved local judge models ({len(judge_models)}): " + ", ".join(judge_models))
    for model_name in judge_models:
        judge_metadata = model_eval.LLMJudgeMetadata(
            provider="local",
            model=model_name,
            base_url=config.eval_judge_base_url,
            api_key_env=config.eval_judge_api_key_env,
        )
        console.info(f"Running local judge model: {model_name}")
        rows: list[Any] = []
        judge_cost = 0.0
        for candidate_profile in candidate_profiles:
            profile_rows, profile_cost = model_eval.run_local_judge(
                eval_result=eval_result,
                baseline_profile=config.eval_baseline,
                candidate_profile=candidate_profile,
                max_pairs=max(1, config.eval_judge_max_pairs),
                passes=max(1, config.eval_judge_passes),
                max_cost_usd=max(0.0, config.eval_judge_max_cost - judge_cost),
                model=model_name,
                base_url=config.eval_judge_base_url,
                api_key_env=config.eval_judge_api_key_env,
            )
            rows.extend(profile_rows)
            judge_cost += profile_cost
            if config.eval_judge_max_cost > 0 and judge_cost >= config.eval_judge_max_cost:
                break
        sweep_results.append((judge_metadata, rows, round(judge_cost, 4)))
        last_rows = rows
        model_slug = re.sub(r"[^a-zA-Z0-9]+", "-", model_name).strip("-").lower() or "model"
        judge_path = Path(config.eval_root) / config.eval_id / f"llm_judge.{model_slug}.json"
        model_eval.write_llm_judge_report(
            judge_path, rows, round(judge_cost, 4), metadata=judge_metadata
        )
        console.info(f"  rows: {len(rows)}")
        console.info(f"  cost: ${judge_cost:.4f}")
        console.info(f"  output: {judge_path}")

    summary_json = Path(config.eval_root) / config.eval_id / "local_judge_summary.json"
    summary_md = Path(config.eval_root) / config.eval_id / "local_judge_summary.md"
    model_eval.write_local_judge_sweep_summary(
        summary_json,
        eval_id=config.eval_id,
        baseline_profile=config.eval_baseline,
        candidate_profiles=candidate_profiles,
        results=sweep_results,
    )
    model_eval.write_local_judge_sweep_markdown(
        summary_md,
        eval_id=config.eval_id,
        baseline_profile=config.eval_baseline,
        candidate_profiles=candidate_profiles,
        results=sweep_results,
    )
    console.info(
        "Local judge backend: "
        f"base_url={config.eval_judge_base_url or 'env/default'}, "
        f"api_key_env={config.eval_judge_api_key_env}"
    )
    console.info(f"Local judge sweep summary: {summary_json}")
    console.info(f"Local judge sweep markdown: {summary_md}")
    return last_rows, 0


def _run_eval_llm_judge(
    config: Any,
    eval_result: Any,
    resolve_local_judge_models: Callable[[Any], tuple[list[str], list[str]]],
    console: Any,
) -> tuple[list[Any], int | None]:
    """Run optional pairwise LLM judge pass when ``--eval-llm-judge`` is enabled."""
    from primr.core import cli_eval_spend, model_eval

    if config.eval_judge_provider == "grok" and not cli_eval_spend.valid_eval_spend_ceiling(
        config.eval_judge_max_cost
    ):
        console.error(
            "--eval-llm-judge with --eval-judge-provider grok requires --eval-judge-max-cost > 0"
        )
        return [], 1
    if not eval_result.metrics:
        console.warn("No staged metrics available for LLM judge.")
        return [], 0

    candidate_profiles = model_eval.get_eval_judge_candidate_profiles(
        eval_result,
        baseline_profile=config.eval_baseline,
    )
    if not candidate_profiles:
        console.warn("No non-baseline profile with reports available for LLM judge.")
        return [], 0

    console.blank()
    console.step("LLM Judge")
    judge_gate = cli_eval_spend.approve_eval_spend(
        config, float(config.eval_judge_max_cost), "eval LLM judge"
    )
    if judge_gate is not None:
        return [], judge_gate

    judge_target = (
        config.eval_judge_model_list
        if config.eval_judge_model_list
        else ", ".join(config.eval_judge_models)
        if config.eval_judge_models
        else config.eval_judge_model
    )
    console.info(
        f"Provider={config.eval_judge_provider}, Target={judge_target}, "
        f"Baseline={config.eval_baseline}, Candidates={', '.join(candidate_profiles)}, "
        f"MaxPairsPerCandidate={config.eval_judge_max_pairs}, Passes={config.eval_judge_passes}, "
        f"MaxCost=${config.eval_judge_max_cost:.2f}"
    )
    try:
        if config.eval_judge_provider == "grok":
            return _run_grok_judge_pass(config, eval_result, candidate_profiles, console), None
        if config.eval_judge_provider == "local":
            rows, rc = _run_local_judge_sweep(
                config, eval_result, candidate_profiles, resolve_local_judge_models, console
            )
            return rows, (rc if rc != 0 else None)
        console.error(f"Unsupported eval judge provider: {config.eval_judge_provider}")
        return [], 1
    except Exception as exc:
        console.warn(f"LLM judge skipped due to provider/network error: {exc}")
        console.info("Deterministic eval scorecard is still valid.")
        return [], None


def _run_stage_eval_scorecard(
    config: Any,
    eval_dir: Path,
    generated_stage_quality_path: Path | None,
    console: Any,
) -> int:
    """Write stage evaluation scorecard artifacts when requested."""
    quality_path = (
        Path(config.eval_stage_quality)
        if config.eval_stage_quality
        else generated_stage_quality_path
    )
    if quality_path is None:
        console.error("--eval-stage-scorecard requires --eval-stage-quality")
        return 1
    try:
        from primr.core.stage_eval_scorecard_cli import write_stage_eval_scorecard_from_files

        artifacts = write_stage_eval_scorecard_from_files(
            route_root=Path(config.eval_stage_route_root or config.eval_working_root),
            quality_path=quality_path,
            output_dir=eval_dir,
            stage_id=config.eval_stage_id,
            min_quality_score=config.eval_stage_min_quality_score,
            max_failure_rate=config.eval_stage_max_failure_rate,
        )
    except (OSError, ValueError) as exc:
        console.error(f"Stage eval scorecard failed: {exc}")
        return 1
    console.info(
        "Stage eval scorecard rows: "
        f"{artifacts.scorecard_rows} from {artifacts.route_rows} route group(s) "
        f"and {artifacts.quality_evidence_rows} quality evidence row(s)."
    )
    console.info(f"Stage eval scorecard: {artifacts.markdown_path}")
    console.info(f"Stage eval scorecard JSON: {artifacts.json_path}")
    return 0


def handle_eval(
    config: Any,
    *,
    console: Any,
    usage_tracker_module: Any,
    resolve_local_judge_models: Callable[[Any], tuple[list[str], list[str]]],
) -> int:
    """Run versioned model/profile evaluation workflow."""
    from primr.config.config import FAST_FEEDBACK_RULES_PATH
    from primr.core import cli_local_stage_eval, model_eval

    validated = _validate_eval_inputs(config, console)
    if isinstance(validated, int):
        return validated
    eval_root, eval_dir, manifest_path = validated

    if config.eval_auto_stage:
        staged = model_eval.auto_stage_existing_reports(
            eval_id=config.eval_id,
            eval_root=eval_root,
            source_dir=Path(config.eval_source_dir),
            profiles=config.eval_profiles,
            company=config.eval_company,
            usage_file=usage_tracker_module.get_usage_tracker().storage_path,
        )
        staged_count = sum(len(v) for v in staged.values())
        if staged_count > 0:
            console.info(f"Auto-staged {staged_count} existing report(s) into eval folders.")
        else:
            console.info("Auto-stage found no matching local reports.")

    missing_rc = _run_missing_eval_runs(
        config,
        eval_root=eval_root,
        eval_dir=eval_dir,
        manifest_path=manifest_path,
        console=console,
    )
    if missing_rc is not None:
        return missing_rc

    eval_result = model_eval.evaluate_outputs(
        eval_id=config.eval_id,
        eval_root=eval_root,
        profiles=config.eval_profiles,
        baseline=config.eval_baseline,
        quality_ratio_threshold=config.eval_quality_ratio_threshold,
        cost_ratio_threshold=config.eval_cost_ratio_threshold,
        manifest_path=manifest_path,
    )
    _print_eval_scorecard(config, eval_result, console)

    judge_rows: list[Any] = []
    if config.eval_llm_judge:
        judge_rows, judge_rc = _run_eval_llm_judge(
            config, eval_result, resolve_local_judge_models, console
        )
        if judge_rc is not None:
            return judge_rc

    judge_models, missing_models = (
        resolve_local_judge_models(config)
        if config.eval_local_stage == "website-summary"
        else ([], [])
    )
    stage_exit_code, generated_stage_quality_path = (
        cli_local_stage_eval.handle_stage_quality_generation(
            config, eval_result.metrics, judge_models, missing_models, console
        )
    )
    if stage_exit_code != 0:
        return stage_exit_code

    if config.eval_stage_scorecard:
        stage_rc = _run_stage_eval_scorecard(
            config, eval_dir, generated_stage_quality_path, console
        )
        if stage_rc != 0:
            return stage_rc

    if "fast" in config.eval_profiles and any(m.profile == "fast" for m in eval_result.metrics):
        feedback_path = Path(config.eval_root) / config.eval_id / "fast_feedback_guidance.md"
        model_eval.write_fast_feedback_guidance(
            feedback_path,
            eval_result=eval_result,
            judge_rows=judge_rows,
        )
        Path(FAST_FEEDBACK_RULES_PATH).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(feedback_path, Path(FAST_FEEDBACK_RULES_PATH))
        console.info(f"Fast feedback guidance: {feedback_path}")
        console.info(f"Promoted guidance: {FAST_FEEDBACK_RULES_PATH}")
    return 0
