"""SEP-2640 Agent Skills extension serving the packaged ``primr-zero`` skill over MCP.

Exposes the packaged ``primr-zero`` workflow and its reference briefs through the
MCP ``io.modelcontextprotocol/skills`` extension (``skills/list``, ``skills/get``,
``resources/directory/read``, and ``skill://primr-zero/...`` resources) so MCP-only
hosts can retrieve both the writing workflow and chunked evidence bundles from one
server at $0.00 Primr model API spend.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

from mcp.shared.exceptions import MCPError
from mcp.types import INVALID_PARAMS

from primr.mcp_server.resource_auth import caller_can_read_resources, caller_client_id
from primr.utils.fs_safety import path_contains_link_or_reparse_point

if TYPE_CHECKING:
    from mcp.extensions.skills.catalog import SkillCatalog
    from mcp.server import Server

    from primr.mcp_server.server_context import MCPServerContext

logger = logging.getLogger(__name__)

SKILLS_EXTENSION_ID = "io.modelcontextprotocol/skills"
PRIMR_ZERO_SKILL_NAME = "primr-zero"
PRIMR_ZERO_SKILL_URI = "skill://primr-zero/SKILL.md"
PRIMR_ZERO_SKILL_REFERENCES_URI = "skill://primr-zero/references"

_SKILL_METHODS = frozenset({"skills/list", "skills/get", "resources/directory/read"})

__all__ = [
    "PRIMR_ZERO_SKILL_NAME",
    "PRIMR_ZERO_SKILL_REFERENCES_URI",
    "PRIMR_ZERO_SKILL_URI",
    "SKILLS_EXTENSION_ID",
    "build_primr_zero_skill_catalog",
    "packaged_primr_zero_skill_dir",
    "register_skills_extension",
]


def packaged_primr_zero_skill_dir(skills_root: Path | None = None) -> Path:
    """Return the symlink-checked packaged ``primr-zero`` skill directory."""
    root = (
        skills_root
        if skills_root is not None
        else Path(__file__).resolve().parent.parent / "resources" / "skills"
    )
    skill_dir = root if root.name == PRIMR_ZERO_SKILL_NAME else root / PRIMR_ZERO_SKILL_NAME
    if path_contains_link_or_reparse_point(skill_dir):
        raise ValueError(f"Refusing to serve linked skill directory: {skill_dir}")
    resolved = skill_dir.resolve()
    skill_md = resolved / "SKILL.md"
    if not skill_md.is_file():
        raise FileNotFoundError(f"Packaged {PRIMR_ZERO_SKILL_NAME} skill not found at {skill_md}")
    return resolved


def build_primr_zero_skill_catalog(skills_root: Path | None = None) -> SkillCatalog:
    """Build an immutable SEP-2640 catalog containing only the packaged ``primr-zero`` skill."""
    from mcp.extensions.skills.catalog import SkillCatalog

    skill_dir = packaged_primr_zero_skill_dir(skills_root)
    return SkillCatalog(skill_dir)


def _enforce_skill_rate_limit(mcp_server: MCPServerContext) -> None:
    """Apply the shared read_resource rate limit to skill discovery and file reads."""
    rate_limiter = getattr(mcp_server, "rate_limiter", None)
    if rate_limiter is None or not hasattr(rate_limiter, "check_and_record"):
        return
    rate_result = rate_limiter.check_and_record(caller_client_id(mcp_server), "read_resource")
    if getattr(rate_result, "allowed", True):
        return
    retry_after = getattr(rate_result, "retry_after_seconds", 60)
    raise MCPError(INVALID_PARAMS, f"Rate limit exceeded. Retry after {retry_after}s.")


def register_skills_extension(
    server: Server[Any],
    mcp_server: MCPServerContext,
    *,
    skills_root: Path | None = None,
) -> bool:
    """Register the SEP-2640 Skills extension on ``server`` when supported by the MCP SDK.

    Returns ``True`` when the extension is active, or ``False`` if the installed
    ``mcp`` SDK predates SEP-2640 support.
    """
    try:
        from mcp.extensions.skills.catalog import SkillCatalog
        from mcp.extensions.skills.server import Skills
        from mcp.server import apply_extensions
    except ImportError:
        logger.debug("MCP SDK does not expose SEP-2640 skills extension; skipping registration")
        return False

    catalog = build_primr_zero_skill_catalog(skills_root)
    empty_catalog = SkillCatalog()

    async def _authorized_catalog(ctx: Any) -> SkillCatalog:
        method = getattr(ctx, "method", "")
        if not caller_can_read_resources(mcp_server):
            if method == "resources/list":
                return empty_catalog
            raise MCPError(INVALID_PARAMS, "Skill reads require the 'read' scope.")
        if method in _SKILL_METHODS or method == "resources/read":
            _enforce_skill_rate_limit(mcp_server)
        return catalog

    apply_extensions(server, [Skills(get_catalog=_authorized_catalog)])
    return True
