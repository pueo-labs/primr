"""Hermetic tests for SEP-2640 primr-zero skill serving and keyless prep orientation (#408)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest
from mcp.client.client import Client
from mcp.extensions.skills.client import SkillsClientExtension
from mcp.server.auth.provider import AccessToken
from mcp.shared.exceptions import MCPError

from primr.mcp_server.auth import AuthContext
from primr.mcp_server.bundle_resources import BUNDLE_MANIFEST_BY_JOB_URI
from primr.mcp_server.server import create_mcp_server
from primr.mcp_server.skills_extension import (
    PRIMR_ZERO_SKILL_NAME,
    PRIMR_ZERO_SKILL_REFERENCES_URI,
    PRIMR_ZERO_SKILL_URI,
    SKILLS_EXTENSION_ID,
    packaged_primr_zero_skill_dir,
)
from primr.mcp_server.types import ResearchStage
from tests.mcp_server.sdk_compat import (
    get_prompt_handler,
    list_prompts_handler,
    read_resource_handler,
)
from tests.mcp_server.test_prep_company import _write_synthetic_bundle


def _auth(scopes: list[str], client_id: str = "http-client") -> AuthContext:
    return AuthContext(AccessToken(token="tok", client_id=client_id, scopes=scopes))


class TestSkillsExtensionWireProtocol:
    """Live in-process MCP wire tests for SEP-2640 primr-zero skill serving."""

    @pytest.mark.asyncio
    async def test_stdio_client_discovers_and_verifies_primr_zero_skill(
        self, tmp_path: Path
    ) -> None:
        mcp = create_mcp_server(journal_path=str(tmp_path / "journal.json"))

        async with Client(mcp.server, extensions=[SkillsClientExtension()]) as client:
            skills_client = client.extension(SkillsClientExtension)
            listed = await skills_client.list_skills()
            assert len(listed.skills) == 1
            skill_summary = listed.skills[0]
            assert skill_summary.uri == PRIMR_ZERO_SKILL_URI
            assert skill_summary.frontmatter["name"] == PRIMR_ZERO_SKILL_NAME

            got = await skills_client.get_skill(PRIMR_ZERO_SKILL_URI)
            assert got.skill.uri == PRIMR_ZERO_SKILL_URI
            assert isinstance(got.skill.resources, list)
            resource_uris = {res.uri for res in got.skill.resources}
            assert PRIMR_ZERO_SKILL_URI in resource_uris
            assert f"{PRIMR_ZERO_SKILL_REFERENCES_URI}/overview-section-briefs.md" in resource_uris
            assert f"{PRIMR_ZERO_SKILL_REFERENCES_URI}/ai-strategy-briefs.md" in resource_uris
            assert all(res.digest.startswith("sha256:") for res in got.skill.resources)

            # Cryptographically verified file reads against the SEP-2640 manifest.
            skill_file = await skills_client.read_file(got.skill, "SKILL.md")
            assert "primr-zero" in skill_file.text
            briefs_file = await skills_client.read_file(
                got.skill, "references/overview-section-briefs.md"
            )
            assert len(briefs_file.text) > 500

            # Directory listing of references/.
            directory = await skills_client.read_directory(PRIMR_ZERO_SKILL_REFERENCES_URI)
            entry_uris = {entry.uri for entry in directory.resources}
            assert f"{PRIMR_ZERO_SKILL_REFERENCES_URI}/overview-section-briefs.md" in entry_uris
            assert f"{PRIMR_ZERO_SKILL_REFERENCES_URI}/ai-strategy-briefs.md" in entry_uris

            # resources/list merges primr:// and skill:// cleanly; primr:// reads stay intact.
            resources = await client.list_resources()
            uris = {str(item.uri) for item in resources.resources}
            assert "primr://agent/governance" in uris
            assert PRIMR_ZERO_SKILL_URI in uris

            gov_result = await client.read_resource("primr://agent/governance")
            gov = json.loads(gov_result.contents[0].text)
            assert gov["prep_flow"]["execute_tool"] == "prep_company"
            assert gov["prep_flow"]["skill_uri"] == PRIMR_ZERO_SKILL_URI

    @pytest.mark.asyncio
    async def test_capabilities_and_instructions_advertise_skills_and_keyless_prep(
        self, tmp_path: Path
    ) -> None:
        mcp = create_mcp_server(journal_path=str(tmp_path / "journal.json"))

        assert mcp.server.instructions is not None
        assert "prep_company" in mcp.server.instructions
        assert PRIMR_ZERO_SKILL_URI in mcp.server.instructions
        assert "estimate_run" in mcp.server.instructions

        async with Client(mcp.server, extensions=[SkillsClientExtension()]) as client:
            assert client.instructions is not None
            assert "prep_company" in client.instructions
            assert PRIMR_ZERO_SKILL_URI in client.instructions
            assert client.server_capabilities is not None
            extensions = client.server_capabilities.extensions or {}
            assert SKILLS_EXTENSION_ID in extensions
            assert extensions[SKILLS_EXTENSION_ID].get("directoryRead") is True


class TestSkillsExtensionSecurityControls:
    """Negative controls for scope enforcement, rate limiting, and symlink safety."""

    @pytest.mark.asyncio
    async def test_http_caller_without_read_scope_is_denied_skills_and_hidden_in_list(
        self, tmp_path: Path
    ) -> None:
        mcp = create_mcp_server(
            transport="streamable-http",
            journal_path=str(tmp_path / "journal.json"),
            require_auth=True,
        )
        mcp._auth_context = _auth(["research"], client_id="write-only-client")

        async with Client(mcp.server, extensions=[SkillsClientExtension()]) as client:
            # resources/list hides skill:// entries when caller lacks read scope.
            resources = await client.list_resources()
            assert not any(str(r.uri).startswith("skill://") for r in resources.resources)

            skills_client = client.extension(SkillsClientExtension)
            with pytest.raises(MCPError, match="read"):
                await skills_client.list_skills()
            with pytest.raises(MCPError, match="read"):
                await skills_client.get_skill(PRIMR_ZERO_SKILL_URI)
            with pytest.raises(MCPError, match="read"):
                await skills_client.read_directory(PRIMR_ZERO_SKILL_REFERENCES_URI)
            with pytest.raises(MCPError, match="read"):
                await client.read_resource(PRIMR_ZERO_SKILL_URI)

    @pytest.mark.asyncio
    async def test_http_caller_with_read_scope_can_fetch_primr_zero_skill(
        self, tmp_path: Path
    ) -> None:
        mcp = create_mcp_server(
            transport="streamable-http",
            journal_path=str(tmp_path / "journal.json"),
            require_auth=True,
        )
        mcp._auth_context = _auth(["read"], client_id="reader-client")

        async with Client(mcp.server, extensions=[SkillsClientExtension()]) as client:
            skills_client = client.extension(SkillsClientExtension)
            listed = await skills_client.list_skills()
            assert [s.uri for s in listed.skills] == [PRIMR_ZERO_SKILL_URI]

    @pytest.mark.asyncio
    async def test_rate_limit_blocks_skill_reads_when_exhausted(self, tmp_path: Path) -> None:
        mcp = create_mcp_server(journal_path=str(tmp_path / "journal.json"))

        class _DeniedRateLimiter:
            def check_and_record(self, _client_id: str, _tool_name: str) -> object:
                return type("R", (), {"allowed": False, "retry_after_seconds": 42})()

        mcp.rate_limiter = _DeniedRateLimiter()  # type: ignore[assignment]

        async with Client(mcp.server, extensions=[SkillsClientExtension()]) as client:
            skills_client = client.extension(SkillsClientExtension)
            with pytest.raises(MCPError, match="Rate limit exceeded"):
                await skills_client.get_skill(PRIMR_ZERO_SKILL_URI)
            with pytest.raises(MCPError, match="Rate limit exceeded"):
                await client.read_resource(PRIMR_ZERO_SKILL_URI)

    @pytest.mark.asyncio
    async def test_unknown_skill_and_traversal_uri_are_rejected(self, tmp_path: Path) -> None:
        mcp = create_mcp_server(journal_path=str(tmp_path / "journal.json"))

        async with Client(mcp.server, extensions=[SkillsClientExtension()]) as client:
            skills_client = client.extension(SkillsClientExtension)
            with pytest.raises(MCPError):
                await skills_client.get_skill("skill://nonexistent/SKILL.md")
            with pytest.raises(MCPError):
                await client.read_resource("skill://primr-zero/../config.py")

    def test_symlinked_skill_directory_is_rejected(self, tmp_path: Path) -> None:
        skill_dir = tmp_path / "primr-zero"
        skill_dir.mkdir()
        (skill_dir / "SKILL.md").write_text("---\nname: primr-zero\n---\n", encoding="utf-8")

        with (
            patch(
                "primr.mcp_server.skills_extension.path_contains_link_or_reparse_point",
                return_value=True,
            ),
            pytest.raises(ValueError, match="linked skill directory"),
        ):
            packaged_primr_zero_skill_dir(tmp_path)


class TestPrepOrientationAndPrompts:
    """Verify prep next-actions, bundle manifest skill_uri, governance, and primr_zero_workflow."""

    @pytest.mark.asyncio
    async def test_completed_prep_job_next_actions_point_to_bundle_and_skill(
        self, tmp_path: Path
    ) -> None:
        mcp = create_mcp_server(journal_path=str(tmp_path / "journal.json"))
        bundle_paths = _write_synthetic_bundle(tmp_path / "acme_bundle", packet_repeat=10)
        job = mcp.job_store.create("Acme Corp", "prep")
        job.output_paths = [
            str(bundle_paths["manifest_path"]),
            str(bundle_paths["source_index_path"]),
            str(bundle_paths["host_packet_path"]),
        ]
        job.advance_stage(ResearchStage.COMPLETED)
        mcp.job_store.update(job)

        result = await read_resource_handler(mcp, "primr://research/next-actions")
        data = json.loads(result.contents[0].text)
        assert data["recommended_action"] == "read_prep_bundle"
        assert data["job_kind"] == "prep"
        assert data["skill_uri"] == PRIMR_ZERO_SKILL_URI
        assert data["bundle_resources"]["manifest"] == f"{BUNDLE_MANIFEST_BY_JOB_URI}/{job.job_id}"
        assert all("primr://output/latest" not in item for item in data["follow_up"])

        manifest_res = await read_resource_handler(
            mcp, f"{BUNDLE_MANIFEST_BY_JOB_URI}/{job.job_id}"
        )
        manifest_data = json.loads(manifest_res.contents[0].text)
        assert manifest_data["skill_uri"] == PRIMR_ZERO_SKILL_URI

    @pytest.mark.asyncio
    async def test_primr_zero_workflow_prompt_registered_and_renders(self, tmp_path: Path) -> None:
        mcp = create_mcp_server(journal_path=str(tmp_path / "journal.json"))
        listed = await list_prompts_handler(mcp)
        names = {p.name for p in listed.prompts}
        assert "primr_zero_workflow" in names

        prompt = await get_prompt_handler(mcp, "primr_zero_workflow", {"company_name": "ExampleCo"})
        text = prompt.messages[0].content.text
        assert "ExampleCo" in text
        assert "prep_company" in text
        assert PRIMR_ZERO_SKILL_URI in text
        assert "primr://bundle/packet/by_job/" in text
