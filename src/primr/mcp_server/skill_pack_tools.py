"""MCP tool registrations for the skill_pack pipeline.

Exposes two synchronous tools (the pipeline is short enough — ~30-90s
— that the job-store async pattern isn't worth its complexity here):

  - estimate_skill_pack: cost-and-time estimate, called before
    generate_skill_pack to satisfy the standard estimate-first gate.
  - generate_skill_pack: runs the full pipeline and returns artifact
    paths + the pack report markdown inline so the agent client doesn't
    need filesystem access to consume results.

Both honor `max_estimated_cost_usd` and the
Server-side cap and approval-token enforcement is enabled by default.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mcp.types import TextContent, Tool

from primr.data.hiring_career_urls import normalize_career_urls
from primr.mcp_server.approval_tokens import (
    enforce_approval_token,
    issue_approval_token,
    skill_pack_approval_args,
)
from primr.mcp_server.artifact_auth import (
    register_generated_artifacts,
    validate_artifact_destination,
    validate_artifact_input,
)
from primr.mcp_server.server_context import MCPServerContext
from primr.mcp_server.skill_pack_tool_schema import skill_pack_tool_definitions
from primr.skill_pack.config import (
    DEFAULT_MAX_COST_PER_ROLE_USD,
    DEFAULT_MAX_REFINE_ITERATIONS,
    DEFAULT_ROLES,
    DEFAULT_SKILLS_PER_ROLE,
    MAX_AUTO_RESOLVE_PAIRS,
    REMOTE_ICON_GENERATION_ESTIMATE_USD,
    SkillPackConfig,
    SkillPackFormat,
)
from primr.skill_pack.saved_plan import prepare_saved_plan, saved_plan_approval_basis
from primr.skill_pack.schema import RolePlan

if TYPE_CHECKING:
    from mcp.server import Server

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Tool definitions
# ---------------------------------------------------------------------------


def register_skill_pack_tools(server: Server, mcp_server: MCPServerContext) -> list[Tool]:
    """Return the Tool definitions for inclusion in list_tools().

    Does not register handlers itself. Handlers run via handle_skill_pack_tool,
    which is dispatched from the central call_tool in tools.py.
    """
    return skill_pack_tool_definitions()


# ---------------------------------------------------------------------------
# Estimation helpers
# ---------------------------------------------------------------------------


def _estimate_skill_pack_cost(
    roles_count: int,
    skills_per_role: int,
    has_report_path: bool,
    remote_icons: bool = False,
    max_refine_iterations: int = DEFAULT_MAX_REFINE_ITERATIONS,
) -> dict[str, float]:
    """Return {cost_usd, min_minutes, max_minutes}.

    Numbers are conservative and from the design plan's cost analysis,
    adjusted upward 15% for safety margin in the estimate-first gate.
    """
    cost = 0.0
    if not has_report_path:
        cost += 0.05  # standalone evidence collection
    cost += 0.02  # discovery
    cost += 0.03 * roles_count  # authoring (per role)
    # Reserve every reachable refinement call. Approval and hard cost gates
    # must use a safe upper bound, not an expected 30 percent failure rate.
    cost += 0.015 * roles_count * skills_per_role * max_refine_iterations
    cost += 0.02  # pack coherence pass
    cost += 0.015 * MAX_AUTO_RESOLVE_PAIRS  # bounded overlap auto-resolution
    if remote_icons:
        cost += REMOTE_ICON_GENERATION_ESTIMATE_USD
    cost = round(cost * 1.15, 3)  # 15% safety margin

    minutes_min = 0.5 if has_report_path else 1.5
    minutes_max = 1.5 + roles_count * 0.4
    if not has_report_path:
        minutes_max += 1.0
    return {
        "cost_usd": cost,
        "min_minutes": round(minutes_min, 1),
        "max_minutes": round(minutes_max, 1),
    }


# ---------------------------------------------------------------------------
# Handlers
# ---------------------------------------------------------------------------


def _is_cost_cap_enforced() -> bool:
    from primr.mcp_server.cost_caps import is_cost_cap_enforced

    return is_cost_cap_enforced()


def _enforce_skill_pack_cost_gate(
    *,
    estimate_usd: float,
    supplied_cap: object,
    parsed_cap: float | None,
    approval_args: dict[str, Any],
    approval_token: object,
) -> TextContent | None:
    """Authorize one skill-pack run and honor any caller-supplied cap."""
    enforced = _is_cost_cap_enforced()
    if enforced and supplied_cap is None:
        return _error_response(
            "max_estimated_cost_usd is required for cost-governed MCP execution. "
            f"Estimated cost for this run is ${estimate_usd:.2f}; re-call with "
            "max_estimated_cost_usd at or above it."
        )
    if parsed_cap is not None and estimate_usd > parsed_cap:
        return _error_response(
            f"Estimated cost ${estimate_usd:.2f} exceeds cap ${parsed_cap:.2f}. "
            "Increase max_estimated_cost_usd, reduce roles_count/skills_per_role, "
            "or supply a report_path to skip evidence collection."
        )
    if not enforced:
        return None
    approval_error = enforce_approval_token(
        tool_name="generate_skill_pack",
        approval_args=approval_args,
        estimated_cost_usd=estimate_usd,
        approval_token=approval_token,
    )
    if approval_error is None:
        return None
    return TextContent(type="text", text=json.dumps(approval_error))


def _validate_from_jd_path(
    from_jd_path: str | None,
    mcp_server: MCPServerContext,
) -> tuple[str | None, TextContent | None]:
    """Validate and resolve the optional operator JD path for MCP calls."""
    if not from_jd_path:
        return None, None

    jd_result = validate_artifact_input(mcp_server, from_jd_path)
    if not jd_result.valid or jd_result.resolved_path is None:
        return (
            None,
            _error_response(f"from_jd_path rejected: {jd_result.error_message or 'invalid path'}"),
        )
    if not jd_result.resolved_path.is_file():
        logger.warning("from_jd_path missing: %s", jd_result.resolved_path)
        return (
            None,
            _error_response("from_jd_path does not exist or is not a file"),
        )
    return str(jd_result.resolved_path), None


def _pipeline_error_response(exc: Exception) -> TextContent:
    """Map expected skill-pack pipeline exceptions to safe user-facing MCP errors."""
    from primr.skill_pack.saved_plan import SavedPlanValidationError
    from primr.utils.security import mask_sensitive_data

    logger.warning(
        "Skill-pack pipeline error (%s): %s",
        type(exc).__name__,
        exc,
    )
    if isinstance(exc, SavedPlanValidationError):
        return _error_response(f"Invalid input: {mask_sensitive_data(str(exc))}")
    if isinstance(exc, FileNotFoundError):
        return _error_response("Evidence missing: required skill-pack evidence file was not found.")
    if isinstance(exc, ValueError):
        return _error_response("Invalid input: invalid skill-pack parameter.")
    if isinstance(exc, RuntimeError):
        return _error_response("Pipeline failed: skill-pack pipeline execution failed.")
    if isinstance(exc, OSError):
        return _error_response("Evidence IO failed: skill-pack filesystem operation failed.")
    return _error_response("Unexpected error: skill-pack execution failed.")


def _prepare_from_plan_path(
    from_plan_path: str,
    *,
    roles_add: list[str],
    roles_skip: list[str],
    mcp_server: MCPServerContext,
) -> tuple[str | None, RolePlan | None, TextContent | None]:
    """Resolve, contain, load, and curate one MCP saved-plan snapshot."""
    plan_result = validate_artifact_input(mcp_server, from_plan_path)
    if not plan_result.valid or plan_result.resolved_path is None:
        return (
            None,
            None,
            _error_response(
                f"from_plan_path rejected: {plan_result.error_message or 'invalid path'}"
            ),
        )
    if not plan_result.resolved_path.is_file():
        return (
            None,
            None,
            _error_response("from_plan_path does not exist or is not a file"),
        )
    try:
        plan = prepare_saved_plan(
            plan_result.resolved_path,
            roles_add=roles_add,
            roles_skip=roles_skip,
        )
    except (RuntimeError, ValueError, OSError) as exc:
        return None, None, _pipeline_error_response(exc)
    return str(plan_result.resolved_path), plan, None


def _coerce_list(raw: object) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, str):
        return [s.strip() for s in raw.split(",") if s.strip()]
    if isinstance(raw, list):
        return [str(s).strip() for s in raw if str(s).strip()]
    return []


def _integer_argument(arguments: dict[str, Any], name: str, default: int) -> int:
    raw = arguments.get(name)
    if raw is None:
        return default
    if isinstance(raw, bool) or (isinstance(raw, float) and not raw.is_integer()):
        raise ValueError(f"{name} must be an integer")
    try:
        return int(raw)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be an integer") from exc


async def handle_skill_pack_tool(
    name: str,
    arguments: dict[str, Any],
    mcp_server: MCPServerContext,
) -> list[TextContent] | None:
    """Dispatch for skill_pack MCP tools. Returns None when `name` is not ours."""
    if name == "estimate_skill_pack":
        return await _handle_estimate_skill_pack(arguments, mcp_server)
    if name == "generate_skill_pack":
        return await _handle_generate_skill_pack(arguments, mcp_server)
    return None


async def _handle_estimate_skill_pack(
    arguments: dict[str, Any],
    mcp_server: MCPServerContext,
) -> list[TextContent]:
    company_name = str(arguments.get("company_name", "")).strip()
    if not company_name:
        return [_error_response("company_name is required")]

    try:
        roles_count = _integer_argument(arguments, "roles_count", DEFAULT_ROLES)
        skills_per_role = _integer_argument(
            arguments,
            "skills_per_role",
            DEFAULT_SKILLS_PER_ROLE,
        )
        max_refine = _integer_argument(
            arguments,
            "max_refine_iterations",
            DEFAULT_MAX_REFINE_ITERATIONS,
        )
    except ValueError as exc:
        return [_error_response(f"Invalid config: {exc}")]
    remote_icons = bool(arguments.get("remote_icons") or False)
    has_report_path = bool(arguments.get("report_path"))
    has_jd_path = bool(arguments.get("from_jd_path") or arguments.get("from_jd"))
    from_plan_path = str(arguments.get("from_plan_path") or "").strip() or None
    roles_override = _coerce_list(arguments.get("roles_override"))
    roles_add = _coerce_list(arguments.get("roles_add"))
    roles_skip = _coerce_list(arguments.get("roles_skip"))
    try:
        career_urls = normalize_career_urls(_coerce_list(arguments.get("career_urls")))
    except ValueError as exc:
        return [_error_response(f"Invalid career_urls: {exc}")]

    try:
        estimate_config = SkillPackConfig(
            roles_count=roles_count,
            skills_per_role=skills_per_role,
            max_refine_iterations=max_refine,
            roles_override=roles_override,
            roles_add=roles_add,
            roles_skip=roles_skip,
            from_plan_path=from_plan_path,
        )
        estimate_config.validate()
    except ValueError as exc:
        return [_error_response(f"Invalid config: {exc}")]

    prepared_plan: RolePlan | None = None
    if from_plan_path and not estimate_config.roles_override:
        resolved_plan_path, prepared_plan, plan_error = _prepare_from_plan_path(
            from_plan_path,
            roles_add=estimate_config.roles_add,
            roles_skip=estimate_config.roles_skip,
            mcp_server=mcp_server,
        )
        if plan_error is not None:
            return [plan_error]
        estimate_config.from_plan_path = resolved_plan_path

    effective_roles = (
        len(prepared_plan.final_roster)
        if prepared_plan is not None
        else estimate_config.effective_roles_count
    )
    saved_plan_sha256, saved_plan_prompt_chars = (
        saved_plan_approval_basis(prepared_plan) if prepared_plan is not None else (None, 0)
    )

    cost_uses_existing_evidence = bool(
        has_report_path or (has_jd_path and not arguments.get("company_url") and not career_urls)
    )
    estimate = _estimate_skill_pack_cost(
        effective_roles,
        skills_per_role,
        has_report_path=cost_uses_existing_evidence,
        remote_icons=remote_icons,
        max_refine_iterations=max_refine,
    )
    payload = {
        "company_name": company_name,
        "roles_count": effective_roles,
        "requested_roles_count": roles_count,
        "skills_per_role": skills_per_role,
        "max_refine_iterations": max_refine,
        "uses_existing_report": has_report_path,
        "uses_operator_role_brief": has_jd_path,
        "uses_career_urls": bool(career_urls),
        "uses_saved_plan": prepared_plan is not None,
        "remote_icons": remote_icons,
        **estimate,
        "notes": (
            "Includes role discovery, parallel authoring, validation, "
            "refinement (capped), and pack-level coherence pass. "
            "Evidence collection (recon + hiring) excluded when "
            "report_path is provided, or when from_jd_path is the sole "
            "evidence source. career_urls are treated as standalone "
            "hiring evidence and included in the collection estimate."
        ),
    }
    payload.update(
        issue_approval_token(
            tool_name="generate_skill_pack",
            approval_args=skill_pack_approval_args(
                effective_roles=effective_roles,
                skills_per_role=skills_per_role,
                has_report_path=cost_uses_existing_evidence,
                has_operator_role_brief=has_jd_path,
                has_career_urls=bool(career_urls),
                max_refine_iterations=max_refine,
                saved_plan_sha256=saved_plan_sha256,
                saved_plan_prompt_chars=saved_plan_prompt_chars,
                roles_override=estimate_config.roles_override,
                roles_add=estimate_config.roles_add,
                roles_skip=estimate_config.roles_skip,
                remote_icons=remote_icons,
            ),
            max_cost_usd=float(estimate["cost_usd"]),
        )
    )
    return [TextContent(type="text", text=json.dumps(payload, indent=2))]


def _validate_skill_pack_inputs(
    mcp_server: MCPServerContext,
    *,
    company_name: str,
    company_url: str | None,
    report_path: str | None,
    from_jd_path: str | None,
    from_plan_path: str | None,
    career_urls: list[str],
) -> TextContent | None:
    """Validate required inputs and SSRF-check URLs before consuming approvals."""
    if not company_name:
        return _error_response("company_name is required")
    if company_url:
        url_result = mcp_server.url_validator.validate(company_url)
        if not url_result.valid:
            return _error_response(
                f"Invalid company_url: {url_result.error_message or 'URL blocked by SSRF guard'}"
            )
    for career_url in career_urls:
        career_result = mcp_server.url_validator.validate(career_url)
        if not career_result.valid:
            return _error_response(
                f"Invalid career_urls entry: {career_result.error_message or 'URL blocked by SSRF guard'}"
            )
    if (
        not company_url
        and not report_path
        and not from_jd_path
        and not from_plan_path
        and not career_urls
    ):
        return _error_response(
            "Either company_url, report_path, from_jd_path, from_plan_path, or career_urls "
            "must be provided (company_url runs a standalone evidence collection; "
            "report_path reuses an existing primr run's evidence; "
            "from_jd_path adds a local job description / role brief as "
            "the evidence source; from_plan_path resumes a saved role plan; "
            "career_urls provide exact hiring boards for segmented career sites)."
        )
    return None


def _relocate_plan_artifacts_into_output(pack: Any, output_dir: Path) -> None:
    """Copy persisted plan files into ``output_dir`` so remote registration and reuse work."""
    from primr.utils.atomic_io import atomic_write_text
    from primr.utils.fs_safety import path_is_linked_or_nonregular_file

    plan = getattr(pack, "plan", None)
    if plan is None:
        return
    resolved_output = output_dir.resolve()
    for attr in ("plan_md_path", "plan_json_path"):
        raw_path = getattr(plan, attr, None)
        if not raw_path:
            continue
        src = Path(raw_path).resolve()
        if not src.is_file() or path_is_linked_or_nonregular_file(src):
            continue
        if src.is_relative_to(resolved_output):
            continue
        dest = (resolved_output / src.name).resolve()
        if dest.parent != resolved_output:
            continue
        atomic_write_text(dest, src.read_text(encoding="utf-8"))
        setattr(plan, attr, dest)


def _validate_report_dir_input(
    mcp_server: MCPServerContext, report_path: str | None
) -> tuple[Path | None, TextContent | None]:
    """Validate optional report_path before consuming single-use approval tokens."""
    if not report_path:
        return None, None
    path_result = validate_artifact_input(mcp_server, report_path, directory=True)
    if not path_result.valid or path_result.resolved_path is None:
        return None, _error_response(
            f"report_path rejected: {path_result.error_message or 'invalid path'}"
        )
    if not path_result.resolved_path.exists():
        logger.warning("report_path missing: %s", path_result.resolved_path)
        return None, _error_response("report_path does not exist")
    return path_result.resolved_path, None


def _prepare_skill_pack_working_dir(
    *,
    validated_report_dir: Path | None,
    company_name: str,
    company_url: str | None,
    config: SkillPackConfig,
    from_jd_path: str | None,
    from_plan_path: str | None,
) -> tuple[Path, Path | None, TextContent | None]:
    """Return ``(working_dir, cleanup_tempdir, optional_error)`` for pipeline execution."""
    if validated_report_dir is not None:
        return validated_report_dir, None, None
    from primr.skill_pack.evidence import collect_evidence

    tmp = Path(tempfile.mkdtemp(prefix="primr-skill-pack-mcp-"))
    if company_url or config.career_urls:
        outcome = collect_evidence(
            company_name=company_name,
            company_url=company_url,
            working_dir=tmp,
            career_urls=config.career_urls,
        )
        if (
            not outcome.get("recon")
            and not outcome.get("hiring")
            and not from_jd_path
            and not from_plan_path
        ):
            return (
                tmp,
                tmp,
                _error_response(
                    "Could not collect any evidence (recon and hiring both "
                    "failed). Supply report_path, supply from_jd_path with "
                    "a role brief, add exact career_urls for segmented "
                    "career sites, or check that the URL is reachable."
                ),
            )
    return tmp, tmp, None


async def _handle_generate_skill_pack(
    arguments: dict[str, Any],
    mcp_server: MCPServerContext,
) -> list[TextContent]:
    company_name = str(arguments.get("company_name", "")).strip()
    company_url = str(arguments.get("company_url", "")).strip() or None
    report_path = str(arguments.get("report_path", "")).strip() or None
    from_jd_path = (
        str(arguments.get("from_jd_path") or arguments.get("from_jd") or "").strip() or None
    )
    from_plan_path = str(arguments.get("from_plan_path") or "").strip() or None

    career_urls_raw = _coerce_list(arguments.get("career_urls") or arguments.get("career_url"))
    try:
        career_urls = normalize_career_urls(career_urls_raw)
    except ValueError as exc:
        return [_error_response(f"Invalid career_urls: {exc}")]

    if input_error := _validate_skill_pack_inputs(
        mcp_server,
        company_name=company_name,
        company_url=company_url,
        report_path=report_path,
        from_jd_path=from_jd_path,
        from_plan_path=from_plan_path,
        career_urls=career_urls,
    ):
        return [input_error]

    try:
        roles_count = _integer_argument(arguments, "roles_count", DEFAULT_ROLES)
        skills_per_role = _integer_argument(
            arguments,
            "skills_per_role",
            DEFAULT_SKILLS_PER_ROLE,
        )
        max_refine = _integer_argument(
            arguments,
            "max_refine_iterations",
            DEFAULT_MAX_REFINE_ITERATIONS,
        )
    except ValueError as exc:
        return [_error_response(f"Invalid config: {exc}")]
    formats_value = str(arguments.get("formats") or SkillPackFormat.BOTH.value)
    destination = arguments.get("destination") or "output"
    dest_result = validate_artifact_destination(
        mcp_server, destination, default=not bool(arguments.get("destination"))
    )
    if not dest_result.valid or dest_result.resolved_path is None:
        return [_error_response(f"destination rejected: {dest_result.error_message}")]
    output_dir = dest_result.resolved_path
    max_cost = arguments.get("max_estimated_cost_usd")
    allow_recon_only = bool(arguments.get("allow_recon_only") or False)
    emit_agent_metadata = bool(arguments.get("emit_agent_metadata") or False)
    remote_icons = bool(arguments.get("remote_icons") or False)
    plan_only = bool(arguments.get("plan_only") or False)

    roles_override = _coerce_list(arguments.get("roles_override"))
    roles_add = _coerce_list(arguments.get("roles_add"))
    roles_skip = _coerce_list(arguments.get("roles_skip"))

    from_jd_path, from_jd_error = _validate_from_jd_path(from_jd_path, mcp_server)
    if from_jd_error is not None:
        return [from_jd_error]

    parsed_max_cost: float | None = None
    if max_cost is not None:
        try:
            parsed_max_cost = float(max_cost)
        except (TypeError, ValueError):
            return [_error_response("max_estimated_cost_usd must be a number")]

    try:
        config = SkillPackConfig(
            roles_count=(len(roles_override) if roles_override else roles_count),
            skills_per_role=skills_per_role,
            formats=SkillPackFormat(formats_value),
            max_refine_iterations=max_refine,
            run_pack_coherence_pass=True,
            reuse_existing_evidence=bool(report_path),
            max_cost_per_role_usd=DEFAULT_MAX_COST_PER_ROLE_USD,
            max_total_cost_usd=parsed_max_cost,
            allow_recon_only=allow_recon_only,
            emit_agent_metadata=emit_agent_metadata,
            remote_icon_generation=remote_icons,
            roles_override=roles_override,
            roles_add=roles_add,
            roles_skip=roles_skip,
            plan_only=plan_only,
            from_plan_path=str(from_plan_path) if from_plan_path else None,
            from_jd_path=from_jd_path,
            career_urls=career_urls,
        )
        config.validate()
    except ValueError as exc:
        return [_error_response(f"Invalid config: {exc}")]

    prepared_plan: RolePlan | None = None
    if config.from_plan_path and not config.roles_override:
        resolved_plan_path, prepared_plan, plan_error = _prepare_from_plan_path(
            config.from_plan_path,
            roles_add=config.roles_add,
            roles_skip=config.roles_skip,
            mcp_server=mcp_server,
        )
        if plan_error is not None:
            return [plan_error]
        assert prepared_plan is not None
        config.from_plan_path = resolved_plan_path
        config.roles_count = len(prepared_plan.final_roster)

    # Validate report_path before consuming a single-use approval token so a
    # bad path fails cleanly without burning the caller's approval.
    validated_report_dir, report_path_error = _validate_report_dir_input(mcp_server, report_path)
    if report_path_error is not None:
        return [report_path_error]

    # Cost gate. Estimate on the EFFECTIVE roster size that will actually be
    # authored, not the raw roles_count: roles_override replaces the count and
    # roles_add augments it, so estimating on roles_count alone let a caller
    # pass roles_count=1 with 15 overrides and slip past a cap sized for one
    # role. Capped at MAX_ROLES (the pipeline's hard ceiling).
    effective_roles = (
        len(prepared_plan.final_roster)
        if prepared_plan is not None
        else config.effective_roles_count
    )
    saved_plan_sha256, saved_plan_prompt_chars = (
        saved_plan_approval_basis(prepared_plan) if prepared_plan is not None else (None, 0)
    )
    cost_uses_existing_evidence = bool(
        report_path or ((from_jd_path or from_plan_path) and not company_url and not career_urls)
    )
    estimate = _estimate_skill_pack_cost(
        effective_roles,
        skills_per_role,
        has_report_path=cost_uses_existing_evidence,
        remote_icons=remote_icons,
        max_refine_iterations=max_refine,
    )
    cost_gate_error = _enforce_skill_pack_cost_gate(
        estimate_usd=float(estimate["cost_usd"]),
        supplied_cap=max_cost,
        parsed_cap=parsed_max_cost,
        approval_args=skill_pack_approval_args(
            effective_roles=effective_roles,
            skills_per_role=skills_per_role,
            has_report_path=cost_uses_existing_evidence,
            has_operator_role_brief=bool(from_jd_path),
            has_career_urls=bool(career_urls),
            max_refine_iterations=max_refine,
            saved_plan_sha256=saved_plan_sha256,
            saved_plan_prompt_chars=saved_plan_prompt_chars,
            roles_override=config.roles_override,
            roles_add=config.roles_add,
            roles_skip=config.roles_skip,
            remote_icons=remote_icons,
        ),
        approval_token=arguments.get("approval_token"),
    )
    if cost_gate_error is not None:
        return [cost_gate_error]
    from primr.mcp_server.approval_tokens import bind_runtime_budget

    bound_ceiling = bind_runtime_budget(parsed_max_cost, arguments.get("approval_token"))
    if bound_ceiling is not None:
        config.max_total_cost_usd = bound_ceiling

    # Destination is caller-controlled too -- contain it to allowed roots before
    # creating directories and writing the SKILL.md tree / Cowork zip / report.
    dest_result = mcp_server.path_validator.validate(str(output_dir))
    if not dest_result.valid or dest_result.resolved_path is None:
        return [
            _error_response(f"destination rejected: {dest_result.error_message or 'invalid path'}")
        ]
    output_dir = dest_result.resolved_path
    output_dir.mkdir(parents=True, exist_ok=True)

    from primr.skill_pack.pipeline import run_skill_pack_pipeline

    cleanup_tempdir: Path | None = None
    try:
        working_dir, cleanup_tempdir, evidence_error = _prepare_skill_pack_working_dir(
            validated_report_dir=validated_report_dir,
            company_name=company_name,
            company_url=company_url,
            config=config,
            from_jd_path=from_jd_path,
            from_plan_path=from_plan_path,
        )
        if evidence_error is not None:
            return [evidence_error]

        pack, artifacts = run_skill_pack_pipeline(
            company_name=company_name,
            company_url=company_url,
            working_dir=working_dir,
            config=config,
            output_dir=output_dir,
            prepared_plan=prepared_plan,
        )
        if cleanup_tempdir is not None:
            _relocate_plan_artifacts_into_output(pack, output_dir)
        generated = [artifacts.report_md_path, artifacts.cowork_zip_path, *artifacts.skill_md_paths]
        if pack.plan:
            generated.extend([pack.plan.plan_md_path, pack.plan.plan_json_path])
        register_generated_artifacts(mcp_server, generated)
    except (FileNotFoundError, ValueError, RuntimeError, OSError) as exc:
        return [_pipeline_error_response(exc)]
    except Exception:
        logger.exception("generate_skill_pack failed")
        return [_error_response("Skill-pack execution failed with an unexpected error.")]
    finally:
        if cleanup_tempdir is not None:
            import shutil

            shutil.rmtree(cleanup_tempdir, ignore_errors=True)

    pack_report_md = ""
    if artifacts.report_md_path:
        try:
            pack_report_md = Path(artifacts.report_md_path).read_text(encoding="utf-8")
        except OSError:
            pack_report_md = ""

    response = {
        "company_name": pack.company_name,
        "roles_count": len(pack.roles),
        "total_skills": pack.total_skills,
        "validation": pack.validation.to_dict(),
        "dropped_roles": [{"name": name, "reason": reason} for name, reason in pack.dropped_roles],
        "refinement_iterations_used": dict(pack.refinement_iterations_used),
        "artifacts": artifacts.to_dict(),
        "estimated_cost_usd": estimate["cost_usd"],
        "pack_report_md": pack_report_md,
        "sideload_instructions": (
            "Open M365 Admin Center > Manage Apps > Upload custom app, "
            "and upload the Cowork .zip from artifacts.cowork_zip_path. "
            "For Claude/Cursor/VS Code, the unpacked tree at "
            "artifacts.claude_tree_root is drop-in: copy individual "
            "<slug>/SKILL.md folders into ~/.claude/skills/ or your "
            "editor's plugin skills directory."
        ),
    }
    return [TextContent(type="text", text=json.dumps(response, indent=2))]


# ---------------------------------------------------------------------------


def _error_response(message: str) -> TextContent:
    return TextContent(
        type="text",
        text=json.dumps({"error": True, "message": message}),
    )


__all__ = ["handle_skill_pack_tool", "register_skill_pack_tools"]
