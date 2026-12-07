"""Shared MCP argument schema for the skill-pack estimate and generate tools.

The two tools take the same roster arguments. One definition keeps those
descriptions identical so an agent can estimate and then generate with the
same meaning.
"""

from __future__ import annotations

from typing import Any

from mcp.types import Tool, ToolAnnotations

from primr.skill_pack.config import (
    DEFAULT_MAX_REFINE_ITERATIONS,
    DEFAULT_ROLES,
    DEFAULT_SKILLS_PER_ROLE,
    MAX_REFINE_ITERATIONS,
    MAX_ROLES,
    MAX_SKILLS_PER_ROLE,
    MIN_ROLES,
    MIN_SKILLS_PER_ROLE,
    SkillPackFormat,
)

# Reserve matches _estimate_skill_pack_cost before the 15 percent margin.
_REFINE_RESERVE_USD = "0.015"


def shared_skill_pack_properties() -> dict[str, dict[str, Any]]:
    """Return the arguments both skill-pack tools accept with the same text."""
    return {
        "company_name": {
            "type": "string",
            "description": "Company the skill pack is for.",
        },
        "company_url": {
            "type": "string",
            "description": (
                "Public company website. Required on generate_skill_pack unless "
                "report_path, from_jd_path, or career_urls is provided. Optional "
                "on estimate_skill_pack. When it is omitted and no report or job "
                "description is supplied, the estimate prices standalone evidence "
                "collection."
            ),
        },
        "roles_count": {
            "type": "integer",
            "minimum": MIN_ROLES,
            "maximum": MAX_ROLES,
            "default": DEFAULT_ROLES,
            "description": (
                f"How many roles to plan, from {MIN_ROLES} to {MAX_ROLES}. "
                f"Default {DEFAULT_ROLES}. roles_override replaces this count. "
                "roles_add increases the roster that is priced."
            ),
        },
        "roles_override": {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "Role labels that replace automatic planning. Mutually exclusive "
                "with roles_add and roles_skip. The priced roster size is the "
                "length of this list."
            ),
        },
        "roles_add": {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "Role labels to add to the planned roster. Composes with "
                "from_plan_path. Do not combine with roles_override."
            ),
        },
        "roles_skip": {
            "type": "array",
            "items": {"type": "string"},
            "description": (
                "Role labels or kebab-case slugs to remove from the planned "
                "roster. Composes with from_plan_path. Do not combine with "
                "roles_override."
            ),
        },
        "skills_per_role": {
            "type": "integer",
            "minimum": MIN_SKILLS_PER_ROLE,
            "maximum": MAX_SKILLS_PER_ROLE,
            "default": DEFAULT_SKILLS_PER_ROLE,
            "description": (
                f"Skills to author for each role, from {MIN_SKILLS_PER_ROLE} to "
                f"{MAX_SKILLS_PER_ROLE}. Default {DEFAULT_SKILLS_PER_ROLE}."
            ),
        },
        "max_refine_iterations": {
            "type": "integer",
            "minimum": 0,
            "maximum": MAX_REFINE_ITERATIONS,
            "default": DEFAULT_MAX_REFINE_ITERATIONS,
            "description": (
                "Cap on refinement passes for each skill. The estimate reserves "
                f"${_REFINE_RESERVE_USD} per role, per skill, per pass, then adds "
                "a 15 percent safety margin. Zero skips refinement. "
                f"Default {DEFAULT_MAX_REFINE_ITERATIONS}, maximum "
                f"{MAX_REFINE_ITERATIONS}."
            ),
        },
    }


def skill_pack_tool_definitions() -> list[Tool]:
    """Return estimate_skill_pack and generate_skill_pack."""
    shared = shared_skill_pack_properties()
    return [
        Tool(
            name="estimate_skill_pack",
            title="Estimate Skill Pack",
            description=(
                "Estimate cost and time to produce a skill pack for a "
                "company. Call this BEFORE generate_skill_pack to satisfy "
                "the standard estimate-first gate. Cost scales with the "
                "requested roster, skill count, and refinement cap."
            ),
            annotations=ToolAnnotations(
                title="Estimate Skill Pack",
                read_only_hint=True,
                destructive_hint=False,
                idempotent_hint=True,
                open_world_hint=False,
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "company_name": shared["company_name"],
                    "company_url": shared["company_url"],
                    "report_path": {
                        "type": "string",
                        "description": (
                            "Optional path to an existing primr report or "
                            "working directory. When provided, the standalone "
                            "evidence-collection step is skipped (cheaper)."
                        ),
                    },
                    "from_jd_path": {
                        "type": "string",
                        "description": (
                            "Optional path to a local job description or role "
                            "brief to add to the hiring evidence layer."
                        ),
                    },
                    "career_urls": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Optional exact career / ATS URLs to use as hiring "
                            "evidence. Repeat entries for segmented career sites."
                        ),
                    },
                    "roles_count": shared["roles_count"],
                    "from_plan_path": {
                        "type": "string",
                        "description": (
                            "Optional allowed-root path to a saved role_plan.json. "
                            "The estimate uses its exact validated final roster."
                        ),
                    },
                    "roles_override": shared["roles_override"],
                    "roles_add": shared["roles_add"],
                    "roles_skip": shared["roles_skip"],
                    "skills_per_role": shared["skills_per_role"],
                    "max_refine_iterations": shared["max_refine_iterations"],
                    "remote_icons": {
                        "type": "boolean",
                        "default": False,
                        "description": (
                            "When True, include the opt-in remote Cowork icon "
                            "image-generation allowance in the estimate."
                        ),
                    },
                },
                "required": ["company_name"],
            },
        ),
        Tool(
            name="generate_skill_pack",
            title="Generate Skill Pack",
            description=(
                "Generate a QA-refined Agent Skills pack for a company. "
                "Produces both a Claude/Cursor/VS Code-ready unpacked tree "
                "AND a Microsoft 365 Copilot Cowork sideload .zip from one "
                "byte-identical set of SKILL.md files. Internal QA pipeline: "
                "role discovery, best-practices grounding, parallel authoring, "
                "deterministic validation, per-skill refinement (capped), "
                "pack-level coherence pass. Synchronous (~30-120s)."
            ),
            annotations=ToolAnnotations(
                title="Generate Skill Pack",
                read_only_hint=False,
                destructive_hint=False,
                idempotent_hint=False,
                open_world_hint=True,
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "company_name": shared["company_name"],
                    "company_url": shared["company_url"],
                    "report_path": {
                        "type": "string",
                        "description": (
                            "Optional path to an existing primr report or "
                            "working directory. When provided, the pipeline "
                            "reuses that directory's recon + hiring evidence."
                        ),
                    },
                    "from_jd_path": {
                        "type": "string",
                        "description": (
                            "Optional path to a local job description or role "
                            "brief. The server sanitizes it and materializes it "
                            "into the hiring evidence stream before planning "
                            "and authoring. Can be used as the sole evidence "
                            "source when company_url/report_path are absent."
                        ),
                    },
                    "career_urls": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": (
                            "Optional exact career / ATS URLs to use as hiring "
                            "evidence. Multiple URLs are merged before planning."
                        ),
                    },
                    "roles_count": shared["roles_count"],
                    "skills_per_role": shared["skills_per_role"],
                    "formats": {
                        "type": "string",
                        "enum": [item.value for item in SkillPackFormat],
                        "default": SkillPackFormat.BOTH.value,
                        "description": (
                            "claude = unpacked roles/ tree only; "
                            "cowork = sideload .zip only; "
                            "both (default) = emit both from one run."
                        ),
                    },
                    "max_refine_iterations": shared["max_refine_iterations"],
                    "destination": {
                        "type": "string",
                        "description": "Optional output directory. Defaults to ./output/.",
                    },
                    "max_estimated_cost_usd": {
                        "type": "number",
                        "minimum": 0,
                        "description": (
                            "Optional hard ceiling for estimated run cost. "
                            "The server rejects execution if the estimate "
                            "exceeds this cap."
                        ),
                    },
                    "approval_token": {
                        "type": "string",
                        "description": (
                            "Server-issued token returned by estimate_skill_pack. "
                            "Required when MCP cost-cap enforcement is enabled."
                        ),
                    },
                    "allow_recon_only": {
                        "type": "boolean",
                        "default": False,
                        "description": (
                            "When True, proceed even when no posting and "
                            "no research evidence are available. Default "
                            "fails closed."
                        ),
                    },
                    "emit_agent_metadata": {
                        "type": "boolean",
                        "default": False,
                        "description": (
                            "When True, add optional primr-namespaced "
                            "metadata to each SKILL.md frontmatter. Default "
                            "False keeps skills clean and portable."
                        ),
                    },
                    "remote_icons": {
                        "type": "boolean",
                        "default": False,
                        "description": (
                            "When True, use remote image-generation APIs for "
                            "Cowork icons. Default False uses deterministic "
                            "local icons and avoids image API spend."
                        ),
                    },
                    "plan_only": {
                        "type": "boolean",
                        "default": False,
                        "description": (
                            "When True, run the planning step, persist "
                            "role_plan.md / role_plan.json, and return "
                            "without authoring. Useful for inspecting "
                            "the planned roster before paying for skills."
                        ),
                    },
                    "from_plan_path": {
                        "type": "string",
                        "description": (
                            "Optional path to a previously-persisted "
                            "role_plan.json. Skips planning and authors "
                            "against the plan's final_roster verbatim."
                        ),
                    },
                    "roles_override": shared["roles_override"],
                    "roles_add": shared["roles_add"],
                    "roles_skip": shared["roles_skip"],
                },
                "required": ["company_name"],
            },
        ),
    ]
