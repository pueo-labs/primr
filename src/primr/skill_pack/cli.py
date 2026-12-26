"""CLI subcommand: `primr skills <Company> <url> [options]`.

Mirrors the `primr recon` and `primr keys` patterns — sniffed before
argparse in core/cli.py so we control the help message and option layout
ourselves.
"""

from __future__ import annotations

import argparse
import math
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from primr.ai.error_policy import MAX_RETRY_AFTER_SECONDS
from primr.config.models import PrimrModels
from primr.skill_pack.config import (
    DEFAULT_ROLES,
    DEFAULT_SKILLS_PER_ROLE,
    EVAL_CALL_SECONDS,
    EVAL_CASE_INPUT_TOKEN_RESERVE,
    EVAL_CHARGEABLE_ATTEMPT_CAP,
    EVAL_GENERATION_INPUT_TOKEN_RESERVE,
    EVAL_GENERATION_OUTPUT_TOKEN_CAP,
    EVAL_GRADER_OUTPUT_TOKEN_CAP,
    EVAL_TASK_OUTPUT_TOKEN_CAP,
    MAX_AUTO_RESOLVE_PAIRS,
    MAX_EVAL_CASES,
    MAX_ROLES,
    MAX_SKILLS_PER_ROLE,
    MIN_ROLES,
    MIN_SKILLS_PER_ROLE,
    REMOTE_ICON_GENERATION_ESTIMATE_USD,
    SkillPackConfig,
    SkillPackFormat,
)
from primr.skill_pack.evidence import collect_evidence
from primr.skill_pack.pipeline import run_skill_pack_pipeline
from primr.skill_pack.saved_plan import prepare_saved_plan
from primr.utils.terminal import can_prompt_for_input


def _behavioral_eval_estimate(skill_count: int, cases_per_skill: int) -> tuple[float, int]:
    """Reserve token ceilings and sequential runtime for behavioral evals."""
    if skill_count <= 0 or cases_per_skill <= 0:
        return 0.0, 0
    model = PrimrModels.GROK_MODEL
    generation_cost = PrimrModels.calculate_cost(
        model,
        EVAL_GENERATION_INPUT_TOKEN_RESERVE,
        EVAL_GENERATION_OUTPUT_TOKEN_CAP,
    )
    case_output_tokens = 2 * (EVAL_TASK_OUTPUT_TOKEN_CAP + EVAL_GRADER_OUTPUT_TOKEN_CAP)
    case_cost = PrimrModels.calculate_cost(
        model,
        EVAL_CASE_INPUT_TOKEN_RESERVE,
        case_output_tokens,
    )
    cost = (
        skill_count * (generation_cost + cases_per_skill * case_cost) * EVAL_CHARGEABLE_ATTEMPT_CAP
    )
    calls = skill_count * (1 + 4 * cases_per_skill)
    seconds_per_call = EVAL_CALL_SECONDS * EVAL_CHARGEABLE_ATTEMPT_CAP + MAX_RETRY_AFTER_SECONDS * (
        EVAL_CHARGEABLE_ATTEMPT_CAP - 1
    )
    minutes = math.ceil(calls * seconds_per_call / 60)
    return cost, minutes


def _create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="primr skills",
        description=(
            "Generate a QA-refined Agent Skills pack for a company. "
            "Produces a Claude/Cursor/VS Code-ready roles/ tree AND a "
            "Microsoft 365 Copilot Cowork sideload .zip from the same "
            "byte-identical SKILL.md files."
        ),
    )
    parser.add_argument(
        "company_name",
        help="Display name for the company (use quotes for multi-word names).",
    )
    parser.add_argument(
        "company_url",
        nargs="?",
        default=None,
        help="Company website URL (required unless --from-report is used).",
    )
    parser.add_argument(
        "--roles",
        type=int,
        default=DEFAULT_ROLES,
        help=(f"Number of roles to generate ({MIN_ROLES}-{MAX_ROLES}, default {DEFAULT_ROLES})."),
    )
    parser.add_argument(
        "--skills-per-role",
        type=int,
        default=DEFAULT_SKILLS_PER_ROLE,
        help=(
            f"Skills per role ({MIN_SKILLS_PER_ROLE}-{MAX_SKILLS_PER_ROLE}, "
            f"default {DEFAULT_SKILLS_PER_ROLE})."
        ),
    )
    parser.add_argument(
        "--formats",
        choices=[f.value for f in SkillPackFormat],
        default=SkillPackFormat.BOTH.value,
        help="Which artifact formats to emit (default: both).",
    )
    parser.add_argument(
        "--from-report",
        type=str,
        default=None,
        help=(
            "Path to an existing primr report directory (e.g. "
            "working/<company>/<timestamp>/) containing recon + hiring "
            "evidence. Skips the standalone evidence-collection step."
        ),
    )
    parser.add_argument(
        "--from-jd",
        type=str,
        default=None,
        help=(
            "Path to a local job description or role brief. The file is "
            "sanitized and added to the hiring evidence layer before planning "
            "and authoring. Can be used with --roles-override for a single "
            "well-specified role, or as the sole evidence source when no URL "
            "or report directory is available."
        ),
    )
    parser.add_argument(
        "--strategy-report",
        type=str,
        default=None,
        help=(
            "Path to an existing strategy report (.md/.txt) to include as "
            "bounded supporting context alongside overview research."
        ),
    )
    parser.add_argument(
        "--opportunity-links",
        type=str,
        default=None,
        help=(
            "Path to a bounded JSON file of structured OpportunityNeed records "
            "to link deterministically against authored skill names ($0 extra "
            "API spend; weak signals remain explicit refusals)."
        ),
    )
    parser.add_argument(
        "--career-url",
        action="append",
        default=[],
        help=(
            "Exact career or ATS URL to use as hiring evidence. Repeat for "
            "segmented career sites, for example corporate and field boards. "
            "Can be used with or without company_url; DNS recon runs only "
            "when company_url is provided."
        ),
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        default="output",
        help="Directory where the dated pack folder is written (default: output/).",
    )
    parser.add_argument(
        "--max-refine-iterations",
        type=int,
        default=2,
        help="Cap on per-skill refinement turns (default: 2).",
    )
    parser.add_argument(
        "--no-coherence-pass",
        action="store_true",
        help="Skip the pack-level coherence LLM pass (saves ~$0.02).",
    )
    parser.add_argument(
        "--optimize-triggers",
        action="store_true",
        help=(
            "Measure and optimize each skill's trigger description: generate "
            "should/should-not-trigger queries, score the description against "
            "a discovery simulator, and improve it when below threshold (kept "
            "only if it beats the original on a held-out split). Adds LLM "
            "calls per skill; off by default."
        ),
    )
    parser.add_argument(
        "--with-evals",
        action="store_true",
        help=(
            "Behavioral evaluation: for each skill, run task cases WITH the "
            "skill vs WITHOUT it, grade both, and report the pass-rate delta "
            "(proves the skill changes output). Also writes evals/evals.json "
            "per skill. Generated cases fail closed when they carry executable "
            "instructions, credential access, or non-public HTTP targets; "
            "skills with no admitted cases are skipped. Uses one generation "
            "plus four LLM calls per case; off by default."
        ),
    )
    parser.add_argument(
        "--emit-agent-metadata",
        action="store_true",
        help=(
            "Add optional primr-namespaced metadata to each SKILL.md "
            "frontmatter. Off by default so skills stay clean and portable."
        ),
    )
    parser.add_argument(
        "--remote-icons",
        action="store_true",
        help=(
            "Opt in to remote image-generation APIs for Cowork icons. Off by "
            "default; local deterministic icons are used unless this flag is set."
        ),
    )
    parser.add_argument(
        "--allow-recon-only",
        action="store_true",
        help=(
            "Proceed even when no job-posting evidence was gathered. By "
            "default the pipeline fails closed in this state because "
            "DNS-only role discovery is structurally incomplete for "
            "services / reseller / consultancy companies."
        ),
    )
    parser.add_argument(
        "--roles-override",
        type=str,
        default=None,
        help=(
            'Comma-separated list of role labels (e.g. "Account Executive,'
            'Cloud Migration Consultant") that bypasses automatic planning. '
            "Up to MAX_ROLES labels accepted. Each label feeds straight to "
            "authoring with archetype matching applied. Mutually exclusive "
            "with --roles-add / --roles-skip."
        ),
    )
    parser.add_argument(
        "--roles-add",
        type=str,
        default=None,
        help=(
            "Comma-separated list of role labels to ADD to the discovered "
            'roster (e.g. "Account Executive,Procurement Manager"). '
            "Composes with --from-plan to augment a saved plan. Added "
            "roles are marked with provenance=override and authored "
            "alongside discovered roles. Subject to the MAX_ROLES cap "
            "with operator-priority (plausible roles trim first)."
        ),
    )
    parser.add_argument(
        "--roles-skip",
        type=str,
        default=None,
        help=(
            "Comma-separated list of role labels or kebab-case slugs to "
            'REMOVE from the discovered roster (e.g. "Marketing Manager,'
            'devops-engineer"). Composes with --from-plan to prune a '
            "saved plan. Unmatched names log a warning. Hard error if "
            "curation leaves an empty roster."
        ),
    )
    parser.add_argument(
        "--plan-only",
        action="store_true",
        help=(
            "Run through the planning step, persist role_plan.md + "
            "role_plan.json in the working directory, then exit before "
            "authoring. Useful for inspecting the planned roster before "
            "paying for skill authoring."
        ),
    )
    parser.add_argument(
        "--from-plan",
        type=str,
        default=None,
        help=(
            "Path to a previously-persisted role_plan.json. Skips the "
            "planning LLM calls and authors against the plan's "
            "final_roster verbatim. Supports the plan -> inspect -> "
            "author workflow."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Estimate cost and time, then exit without running the pipeline.",
    )
    parser.add_argument(
        "--budget",
        type=float,
        default=None,
        help="Spend ceiling in USD; must cover the estimate. Not approval.",
    )
    parser.add_argument(
        "--skip-confirm",
        action="store_true",
        help="Non-interactive approval after the estimate is repeated.",
    )
    return parser


def _is_skills_command(args: list[str] | None) -> bool:
    """True when sys.argv[1] == 'skills' (the top-level subcommand sniff)."""
    argv = args if args is not None else sys.argv[1:]
    return len(argv) >= 1 and argv[0] == "skills"


def _estimate(
    config: SkillPackConfig,
    *,
    will_collect_evidence: bool,
    effective_roles_count: int | None = None,
) -> tuple[float, int]:
    """Cheap cost / time estimate for the dry-run path.

    Numbers come from the budget plan in the design doc:
      - Evidence collection (recon + hiring): ~$0.02-0.05, 30-90s
      - Discovery: ~$0.02
      - Authoring: ~$0.03 per role
      - Refinement (only if HARD findings): ~$0.02 per failing skill
      - Pack coherence: ~$0.02
    """
    roles_count = effective_roles_count or config.effective_roles_count
    cost = 0.0
    minutes = 0.0
    if will_collect_evidence:
        cost += 0.04
        minutes += 1.0
    cost += 0.02  # discovery
    if config.plan_only:
        return cost, max(1, math.ceil(minutes))
    cost += 0.03 * roles_count  # authoring
    # Cost approval must reserve every reachable refinement call.
    cost += 0.015 * roles_count * config.skills_per_role * config.max_refine_iterations
    if config.run_pack_coherence_pass:
        cost += 0.02
        if config.auto_resolve_overlaps:
            cost += 0.015 * MAX_AUTO_RESOLVE_PAIRS
    if config.optimize_triggers:
        # ~3-4 LLM calls per skill (generate evals, score, optimize, re-score).
        cost += 0.02 * roles_count * config.skills_per_role
        minutes += 0.25 * roles_count
    if config.with_evals:
        effective_cases = min(max(0, config.eval_cases_per_skill), MAX_EVAL_CASES)
        eval_cost, eval_minutes = _behavioral_eval_estimate(
            roles_count * config.skills_per_role,
            effective_cases,
        )
        cost += eval_cost
        minutes += eval_minutes
    if config.remote_icon_generation:
        cost += REMOTE_ICON_GENERATION_ESTIMATE_USD
    minutes += 0.5 * roles_count
    return cost, max(1, math.ceil(minutes))


def _print_estimate(
    company_name: str,
    config: SkillPackConfig,
    cost: float,
    minutes: int,
    *,
    effective_roles_count: int,
) -> None:
    """Print the one canonical skill-pack quote."""
    print(f"Skill pack estimate for {company_name}:")
    print(f"  Roles: {effective_roles_count} x {config.skills_per_role} skills")
    print(f"  Formats: {config.formats.value}")
    print(f"  Estimated cost: ~${cost:.2f}")
    print(f"  Estimated time: ~{minutes} min")


def _resolve_existing_file_arg(
    raw_path: str | None,
    flag_name: str,
    *,
    suffix_phrase: str = "does not exist or is not a file",
) -> tuple[str | None, int]:
    """Validate and canonicalize an optional CLI file argument."""
    if not raw_path:
        return None, 0
    resolved = Path(raw_path).expanduser().absolute()
    if not resolved.is_file():
        print(f"Error: {flag_name} path {suffix_phrase}: {resolved}", file=sys.stderr)
        return None, 2
    return str(resolved), 0


def _prepare_working_dir(
    *,
    company_name: str,
    company_url: str | None,
    from_report: str | None,
    from_plan_path: str | None,
    config: SkillPackConfig,
) -> tuple[Path | None, Path | None, int]:
    """Resolve evidence working_dir and optional temporary directory."""
    if from_report:
        working_dir = Path(from_report).expanduser().absolute()
        if not working_dir.exists():
            print(
                f"Error: --from-report path does not exist: {working_dir}",
                file=sys.stderr,
            )
            return None, None, 2
        print(f"Using existing evidence from {working_dir}")
        return working_dir, None, 0

    if from_plan_path and not company_url and not config.career_urls:
        working_dir = Path(from_plan_path).parent
        print(f"Using existing evidence from {working_dir}")
        return working_dir, None, 0

    created_temp_dir = Path(tempfile.mkdtemp(prefix="primr-skill-pack-"))
    if company_url or config.career_urls:
        print(f"Collecting recon + hiring evidence for {company_name}...")
        outcome = collect_evidence(
            company_name=company_name,
            company_url=company_url,
            working_dir=created_temp_dir,
            career_urls=config.career_urls,
        )
        recon_path = outcome.get("recon")
        hiring_path = outcome.get("hiring")
        if (
            not recon_path
            and not hiring_path
            and not config.from_jd_path
            and not config.strategy_report_path
        ):
            print(
                "Error: Could not collect any evidence (recon and hiring both "
                "failed). Try --from-report against an existing primr run, "
                "supply --from-jd with a job description / role brief, "
                "or add exact --career-url values for segmented career sites.",
                file=sys.stderr,
            )
            return None, created_temp_dir, 1
    return created_temp_dir, created_temp_dir, 0


def _format_roster_breakdown(
    plan_roster: int, obs: int, plaus: int, added: int, skipped: int
) -> str:
    parts = [f"{obs} observed", f"{plaus} plausible"]
    if added:
        parts.append(f"{added} added")
    if skipped:
        parts.append(f"{skipped} skipped")
    return f"{plan_roster} ({', '.join(parts)})"


def _authorize_run_if_needed(
    parsed: argparse.Namespace,
    config: SkillPackConfig,
    cost: float,
) -> int | None:
    """Enforce budget ceiling and interactive confirmation; return None to proceed."""
    if parsed.budget is not None and parsed.budget + 1e-9 < cost:
        print(
            f"Error: estimate ${cost:.2f} exceeds --budget ${parsed.budget:.2f}.",
            file=sys.stderr,
        )
        return 2
    if not parsed.skip_confirm:
        from primr.utils.console import prompt_yes_no

        if not can_prompt_for_input():
            print(
                "Error: interactive approval is unavailable. Re-run the approved command "
                "with --skip-confirm.",
                file=sys.stderr,
            )
            return 2
        if not prompt_yes_no("Proceed?", default=False):
            print("Cancelled.")
            return 0
    if config.max_total_cost_usd is None:
        config.max_total_cost_usd = cost
    return None


def _run_pipeline_handled(
    *,
    company_name: str,
    company_url: str | None,
    working_dir: Path,
    config: SkillPackConfig,
    output_dir: Path,
    prepared_plan: Any,
) -> tuple[Any, Any, int]:
    """Run ``run_skill_pack_pipeline`` and map domain errors to CLI exit codes."""
    try:
        pack, artifacts = run_skill_pack_pipeline(
            company_name=company_name,
            company_url=company_url,
            working_dir=working_dir,
            config=config,
            output_dir=output_dir,
            prepared_plan=prepared_plan,
        )
        return pack, artifacts, 0
    except FileNotFoundError as exc:
        print(f"Evidence missing: {exc}", file=sys.stderr)
        return None, None, 1
    except ValueError as exc:
        print(f"Input invalid: {exc}", file=sys.stderr)
        return None, None, 2
    except RuntimeError as exc:
        print(f"Pipeline failed: {exc}", file=sys.stderr)
        return None, None, 1
    except OSError as exc:
        print(f"Evidence IO failed: {exc}", file=sys.stderr)
        return None, None, 1


def _print_plan_only_summary(pack: Any, override_labels: list[str]) -> None:
    """Print role-plan summary lines for ``--plan-only`` runs."""
    print(f"Role plan complete for {pack.company_name}")
    if pack.plan is None:
        print(
            "  --roles-override was supplied, so no role plan was produced (planning was bypassed)."
        )
        if override_labels:
            print(f"  Override roster ({len(override_labels)}): " + ", ".join(override_labels))
        print("  Drop --plan-only or drop --roles-override to choose one of the two flows.")
        return

    plan = pack.plan
    print(
        "  Roster: "
        + _format_roster_breakdown(
            plan.total_planned,
            len(plan.observed),
            len(plan.plausible),
            len(plan.operator_added),
            len(plan.operator_skipped),
        )
    )
    if plan.plan_md_path:
        print(f"  Plan (markdown): {plan.plan_md_path}")
    if plan.plan_json_path:
        print(f"  Plan (json): {plan.plan_json_path}")
        print(
            "  To author against this plan: "
            f'primr skills "{pack.company_name}" '
            f"--from-plan {plan.plan_json_path}"
        )
    else:
        print(
            "  Plan artifacts could not be persisted; check the "
            "logger output above for the underlying filesystem error."
        )


def _print_skill_pack_summary(pack: Any, artifacts: Any, config: SkillPackConfig) -> None:
    """Print completion summary lines for full skill-pack generation."""
    print(f"Skill pack complete for {pack.company_name}")
    observed = pack.observed_role_count
    plausible = pack.plausible_role_count
    added = pack.operator_added_role_count
    if observed or plausible or added:
        target_segment = "" if config.from_plan_path else f"; target {config.roles_count}"
        print(
            "  Roles: "
            + _format_roster_breakdown(
                len(pack.roles),
                observed,
                plausible,
                added,
                len(pack.plan.operator_skipped) if pack.plan is not None else 0,
            ).rstrip(")")
            + f"{target_segment})"
        )
    else:
        print(f"  Roles: {len(pack.roles)} (target {config.roles_count})")
    print(f"  Total skills: {pack.total_skills}")
    if pack.plan is not None and pack.plan.plan_md_path:
        print(f"  Role plan: {pack.plan.plan_md_path}")
    if artifacts.claude_tree_root:
        print(f"  Claude/Cursor tree: {artifacts.claude_tree_root}")
    if artifacts.cowork_zip_path:
        print(f"  Cowork sideload zip: {artifacts.cowork_zip_path}")
    if artifacts.report_md_path:
        print(f"  Pack report: {artifacts.report_md_path}")
    if pack.dropped_roles:
        print(f"  Dropped roles: {len(pack.dropped_roles)} (see report)")


def run_skills_cli(args: list[str] | None) -> int:
    """Entry point. Returns a CLI exit code."""
    argv = args if args is not None else sys.argv[1:]
    parser = _create_parser()
    parsed = parser.parse_args(argv[1:])  # strip leading 'skills'

    company_name = parsed.company_name
    company_url = parsed.company_url
    from_report = parsed.from_report
    career_urls = parsed.career_url or []

    if (
        not from_report
        and not company_url
        and not parsed.from_jd
        and not parsed.strategy_report
        and not career_urls
        and not parsed.from_plan
    ):
        print(
            "Error: company_url is required unless --from-report, --from-plan, --from-jd, "
            "--strategy-report, or --career-url is provided.",
            file=sys.stderr,
        )
        return 2

    def _split_role_labels(raw: str | None) -> list[str]:
        if not raw:
            return []
        return [label.strip() for label in raw.split(",") if label.strip()]

    override_labels = _split_role_labels(parsed.roles_override)
    add_labels = _split_role_labels(parsed.roles_add)
    skip_labels = _split_role_labels(parsed.roles_skip)

    if override_labels and (add_labels or skip_labels):
        print(
            "Warning: --roles-override is mutually exclusive with "
            "--roles-add / --roles-skip. Curation flags ignored.",
            file=sys.stderr,
        )
        add_labels = []
        skip_labels = []

    from_plan_path, rc = _resolve_existing_file_arg(
        parsed.from_plan, "--from-plan", suffix_phrase="does not exist"
    )
    if rc:
        return rc
    from_jd_path, rc = _resolve_existing_file_arg(parsed.from_jd, "--from-jd")
    if rc:
        return rc
    strategy_report_path, rc = _resolve_existing_file_arg(
        parsed.strategy_report, "--strategy-report"
    )
    if rc:
        return rc
    opportunity_links_path, rc = _resolve_existing_file_arg(
        parsed.opportunity_links, "--opportunity-links"
    )
    if rc:
        return rc

    try:
        config = SkillPackConfig(
            roles_count=(len(override_labels) if override_labels else parsed.roles),
            skills_per_role=parsed.skills_per_role,
            formats=SkillPackFormat(parsed.formats),
            max_refine_iterations=parsed.max_refine_iterations,
            run_pack_coherence_pass=not parsed.no_coherence_pass,
            optimize_triggers=parsed.optimize_triggers,
            with_evals=parsed.with_evals,
            emit_agent_metadata=parsed.emit_agent_metadata,
            remote_icon_generation=parsed.remote_icons,
            reuse_existing_evidence=bool(from_report),
            allow_recon_only=parsed.allow_recon_only,
            roles_override=override_labels,
            roles_add=add_labels,
            roles_skip=skip_labels,
            plan_only=parsed.plan_only,
            from_plan_path=from_plan_path,
            from_jd_path=from_jd_path,
            strategy_report_path=strategy_report_path,
            opportunity_links_path=opportunity_links_path,
            career_urls=career_urls,
            max_total_cost_usd=parsed.budget,
        )
        config.validate()
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    prepared_plan = None
    if config.from_plan_path and not config.roles_override:
        try:
            prepared_plan = prepare_saved_plan(
                Path(config.from_plan_path),
                roles_add=config.roles_add,
                roles_skip=config.roles_skip,
            )
        except RuntimeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 2
        config.roles_count = len(prepared_plan.final_roster)

    effective_roles_count = (
        len(prepared_plan.final_roster)
        if prepared_plan is not None
        else config.effective_roles_count
    )
    cost, minutes = _estimate(
        config,
        will_collect_evidence=bool((company_url or config.career_urls) and not from_report),
        effective_roles_count=effective_roles_count,
    )
    _print_estimate(
        company_name,
        config,
        cost,
        minutes,
        effective_roles_count=effective_roles_count,
    )
    if parsed.dry_run:
        return 0

    auth_rc = _authorize_run_if_needed(parsed, config, cost)
    if auth_rc is not None:
        return auth_rc

    output_dir = Path(parsed.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    created_temp_dir: Path | None = None
    keep_temp_dir = False
    try:
        working_dir, created_temp_dir, prep_rc = _prepare_working_dir(
            company_name=company_name,
            company_url=company_url,
            from_report=from_report,
            from_plan_path=from_plan_path,
            config=config,
        )
        if prep_rc != 0 or working_dir is None:
            return prep_rc

        pack, artifacts, pipe_rc = _run_pipeline_handled(
            company_name=company_name,
            company_url=company_url,
            working_dir=working_dir,
            config=config,
            output_dir=output_dir,
            prepared_plan=prepared_plan,
        )
        if pipe_rc != 0:
            return pipe_rc
        if config.plan_only:
            keep_temp_dir = True
    finally:
        if created_temp_dir is not None and not keep_temp_dir:
            shutil.rmtree(created_temp_dir, ignore_errors=True)

    print()
    if config.plan_only:
        _print_plan_only_summary(pack, override_labels)
        return 0

    _print_skill_pack_summary(pack, artifacts, config)
    return 0


__all__ = ["_is_skills_command", "run_skills_cli"]
