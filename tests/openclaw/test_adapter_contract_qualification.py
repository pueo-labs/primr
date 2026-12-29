"""Deterministic offline qualification of OpenClaw and company-brief skill adapters (#458).

Qualifies shipped OpenClaw skills, Lobster workflows, exec-approvals.json,
research-status.ts, host-neutral skills/, claude-code/skills/company-brief,
and operator guides against the live in-process PrimrMCPServer cost,
cancellation, and capability contracts at $0.00 live spend, including planted
negative controls proving drift fails closed.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml
from mcp.client.client import Client
from mcp.extensions.skills.client import SkillsClientExtension

from primr.mcp_server.server import create_mcp_server
from primr.mcp_server.skills_extension import PRIMR_ZERO_SKILL_URI
from primr.mcp_server.types import ResearchMode, ResearchStage, StrategyType
from tests.openclaw.test_typescript_adapter import run_adapter, supports_typescript

REPO_ROOT = Path(__file__).resolve().parents[2]
OPENCLAW_DIR = REPO_ROOT / "openclaw"
SKILLS_DIR = REPO_ROOT / "skills"
CLAUDE_SKILLS_DIR = REPO_ROOT / "claude-code" / "skills"


def _parse_skill(path: Path) -> tuple[dict[str, Any], str]:
    content = path.read_text(encoding="utf-8")
    parts = content.split("---", 2)
    assert len(parts) >= 3, f"Invalid SKILL.md frontmatter: {path}"
    frontmatter = yaml.safe_load(parts[1])
    assert isinstance(frontmatter, dict)
    return frontmatter, parts[2].strip()


def _normalize_resource_uri(uri: str) -> str:
    return uri.split("?", 1)[0].strip()


def _verify_workflow_cost_contract(workflow: dict[str, Any]) -> list[str]:
    """Return contract violations for a cost-governed Lobster workflow."""
    errors: list[str] = []
    steps = workflow.get("steps", [])
    step_map = {step["id"]: step for step in steps if isinstance(step, dict) and "id" in step}
    for paid_tool, step_id in (("research_company", "research"), ("generate_strategy", "strategy")):
        step = step_map.get(step_id)
        if step is None or step.get("tool") != paid_tool:
            continue
        args = step.get("args", {})
        if args.get("max_estimated_cost_usd") != "$estimate_result.estimated_cost_usd":
            errors.append(f"{step_id}: missing estimate-bound max_estimated_cost_usd")
        if args.get("approval_token") != "$estimate_result.approval_token":
            errors.append(f"{step_id}: missing estimate-bound approval_token")
        if step.get("condition") != "$approval_result.approved == true":
            errors.append(f"{step_id}: missing explicit approval condition")
    return errors


def _verify_skill_safety_text(body: str) -> list[str]:
    """Return policy-refusal or cancellation-cost violations in skill markdown."""
    errors: list[str] = []
    lowered = " ".join(body.lower().split())
    if re.search(r"ssrf_blocked[^\n]{0,120}(?:switch to|use)\s+`?deep`?", lowered):
        errors.append("Recommends switching to deep mode after ssrf_blocked refusal")
    if re.search(r"cancel[^\n]{0,80}\bno charges?\b", lowered) and not re.search(
        r"(?:not|never)\s+(?:claim|guarantee|promise)\s+zero\s+charge",
        lowered,
    ):
        errors.append("Claims zero charges on cancellation")
    return errors


def _verify_declared_capabilities(
    *,
    declared_tools: set[str],
    declared_resources: set[str],
    live_tools: set[str],
    live_resources: set[str],
) -> list[str]:
    """Verify every declared tool/resource exists on the live MCP server."""
    errors: list[str] = []
    unknown_tools = sorted(declared_tools - live_tools)
    if unknown_tools:
        errors.append(f"Overstated or unknown MCP tools: {unknown_tools}")
    normalized_declared = {_normalize_resource_uri(uri) for uri in declared_resources}
    unknown_resources = sorted(normalized_declared - live_resources)
    if unknown_resources:
        errors.append(f"Overstated or unknown MCP resources: {unknown_resources}")
    return errors


class TestLiveCapabilityAndSchemaParity:
    """Cross-check shipped adapters directly against the live in-process MCP server."""

    @pytest.mark.asyncio
    async def test_all_openclaw_and_host_neutral_capabilities_exist_on_live_mcp_server(
        self, tmp_path: Path
    ) -> None:
        mcp = create_mcp_server(
            journal_path=str(tmp_path / "journal.json"),
            skip_background_tasks=True,
        )
        async with Client(mcp.server, extensions=[SkillsClientExtension()]) as client:
            tools_result = await client.list_tools()
            resources_result = await client.list_resources()
            templates_result = await client.list_resource_templates()

            live_tools = {tool.name for tool in tools_result.tools}
            live_resources = {
                _normalize_resource_uri(str(res.uri)) for res in resources_result.resources
            } | {
                _normalize_resource_uri(str(tmpl.uri_template))
                for tmpl in templates_result.resource_templates
            }
            live_resources.add(PRIMR_ZERO_SKILL_URI)

            gov_res = await client.read_resource("primr://agent/governance")
            governance = json.loads(gov_res.contents[0].text)

        # OpenClaw skills must declare only live MCP tools and resources.
        for skill_path in sorted((OPENCLAW_DIR / "skills").glob("*/SKILL.md")):
            fm, body = _parse_skill(skill_path)
            violations = _verify_declared_capabilities(
                declared_tools=set(fm.get("tools", [])),
                declared_resources=set(fm.get("resources", [])),
                live_tools=live_tools,
                live_resources=live_resources,
            )
            assert not violations, f"{skill_path}: {violations}"
            safety_violations = _verify_skill_safety_text(body)
            assert not safety_violations, f"{skill_path}: {safety_violations}"

        # Host-neutral skills/ must declare only live MCP tools and resources.
        for skill_path in sorted(SKILLS_DIR.glob("*/SKILL.md")):
            fm, body = _parse_skill(skill_path)
            metadata = fm.get("metadata", {})
            declared_tools = set(str(metadata.get("tools", "")).split())
            declared_resources = set(str(metadata.get("resources", "")).split())
            violations = _verify_declared_capabilities(
                declared_tools=declared_tools,
                declared_resources=declared_resources,
                live_tools=live_tools,
                live_resources=live_resources,
            )
            assert not violations, f"{skill_path}: {violations}"
            safety_violations = _verify_skill_safety_text(body)
            assert not safety_violations, f"{skill_path}: {safety_violations}"

        # OpenClaw workflows must reference only live tools, resources, and enums.
        for workflow_path in sorted((OPENCLAW_DIR / "workflows").glob("*.yaml")):
            workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
            assert _verify_workflow_cost_contract(workflow) == []
            wf_tools = {
                step["tool"]
                for step in workflow.get("steps", [])
                if isinstance(step, dict) and "tool" in step
            }
            wf_resources = {
                step["resource"]
                for step in workflow.get("steps", [])
                if isinstance(step, dict) and "resource" in step
            }
            violations = _verify_declared_capabilities(
                declared_tools=wf_tools,
                declared_resources=wf_resources,
                live_tools=live_tools,
                live_resources=live_resources,
            )
            assert not violations, f"{workflow_path}: {violations}"

        # exec-approvals.json must match live tools and govern every paid flow.
        exec_approvals = json.loads(
            (OPENCLAW_DIR / "exec-approvals.json").read_text(encoding="utf-8")
        )
        approval_tools = {rule["pattern"] for rule in exec_approvals["approvals"]}
        allowed_tools = set(exec_approvals["allow_without_approval"])
        assert approval_tools.isdisjoint(allowed_tools)
        assert (
            _verify_declared_capabilities(
                declared_tools=approval_tools | allowed_tools,
                declared_resources=set(),
                live_tools=live_tools,
                live_resources=live_resources,
            )
            == []
        )
        for flow_key in ("research_flow", "strategy_flow", "skill_pack_flow"):
            assert governance[flow_key]["execute_tool"] in approval_tools
            assert governance[flow_key]["estimate_tool"] in allowed_tools
        assert governance["prep_flow"]["execute_tool"] in allowed_tools

        # Workflow enums must stay synchronized with live server enums.
        research_wf = yaml.safe_load(
            (OPENCLAW_DIR / "workflows" / "research-pipeline.yaml").read_text(encoding="utf-8")
        )
        strategy_wf = yaml.safe_load(
            (OPENCLAW_DIR / "workflows" / "strategy-pipeline.yaml").read_text(encoding="utf-8")
        )
        assert set(research_wf["inputs"]["mode"]["enum"]) == {m.value for m in ResearchMode}
        assert set(strategy_wf["inputs"]["strategy_type"]["enum"]) == {
            s.value for s in StrategyType
        }

    def test_company_brief_and_operator_adapters_align_on_contracts(self) -> None:
        cb_fm, cb_body = _parse_skill(CLAUDE_SKILLS_DIR / "company-brief" / "SKILL.md")
        assert cb_fm["name"] == "company-brief"
        assert cb_fm["argument-hint"] == '"Company Name" https://company.url'
        cb_lower = " ".join(cb_body.lower().split())
        assert "does not invoke primr mcp tools or model api keys" in cb_lower
        assert "capability, not consent to spend" in cb_lower
        assert (
            "treat network policy, ssrf, authentication, paywall, and security refusals as terminal"
            in cb_lower
        )
        assert "do not claim zero host usage or zero charge" in cb_lower
        assert "primr-zero" in cb_lower
        assert "$1.14" in cb_body
        assert _verify_skill_safety_text(cb_body) == []

        for guide_path in (
            CLAUDE_SKILLS_DIR / "primr" / "SKILL.md",
            REPO_ROOT / "clients" / "primr-operator.md",
        ):
            text = guide_path.read_text(encoding="utf-8")
            assert "~$1.08" not in text, f"Stale ~$1.08 baseline found in {guide_path}"
            assert "~$1.14" in text, f"Expected ~$1.14 baseline in {guide_path}"
            assert "prep_company" in text
            assert "max_estimated_cost_usd=..., approval_token=..." in text
            assert "never as a fallback after a policy or ssrf refusal" in text.lower()


class TestLiveCostCancellationAndRefusalContracts:
    """In-process $0.00 MCP server verification of cost, cancellation, and refusal semantics."""

    @pytest.mark.asyncio
    async def test_bare_request_discovers_keyless_prep_without_keys_or_approval(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for key in (
            "XAI_API_KEY",
            "GEMINI_API_KEY",
            "OPENROUTER_API_KEY",
            "OPENAI_API_KEY",
            "ANTHROPIC_API_KEY",
        ):
            monkeypatch.delenv(key, raising=False)

        mcp = create_mcp_server(
            journal_path=str(tmp_path / "journal.json"),
            skip_background_tasks=True,
        )
        # Stub public URL validation so zero DNS/network egress occurs.
        mcp.url_validator.validate = lambda url: type(
            "ValidURL", (), {"valid": True, "error_type": None, "error_message": None}
        )()

        async with Client(mcp.server, extensions=[SkillsClientExtension()]) as client:
            next_res = await client.read_resource("primr://research/next-actions")
            next_data = json.loads(next_res.contents[0].text)
            assert next_data["status"] == "idle"
            assert "prep_company" in next_data["message"]

            prep_call = await client.call_tool(
                "prep_company",
                {"company_name": "ExampleCo", "company_url": "https://example.com"},
            )
            prep_payload = json.loads(prep_call.content[0].text)
            assert prep_payload["accepted"] is True
            assert prep_payload["job_kind"] == "prep"
            assert prep_payload["incremental_api_cost_usd"] == 0.0
            assert "manifest" in prep_payload["bundle_resources"]

            if supports_typescript():
                prep_status = {
                    "status": "completed",
                    "job_id": prep_payload["job_id"],
                    "job_kind": "prep",
                    "mode": "prep",
                    "company_name": "ExampleCo",
                    "output_paths": ["output/exampleco/prep_manifest.json"],
                }
                stdout, stderr, code = run_adapter(json.dumps(prep_status))
                assert code == 0, stderr
                parsed = json.loads(stdout)
                assert (
                    f"primr://bundle/manifest/by_job/{prep_payload['job_id']}"
                    in parsed["action_required"]
                )
                assert PRIMR_ZERO_SKILL_URI in parsed["action_required"]

    @pytest.mark.asyncio
    async def test_configured_keys_never_grant_paid_permission_and_caps_fail_closed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("XAI_API_KEY", "xai-configured-not-consent")
        monkeypatch.setenv("GEMINI_API_KEY", "gemini-configured-not-consent")
        monkeypatch.delenv("PRIMR_ENFORCE_MCP_COST_CAPS", raising=False)

        mcp = create_mcp_server(
            journal_path=str(tmp_path / "journal.json"),
            skip_background_tasks=True,
        )
        mcp.url_validator.validate = lambda url: type(
            "ValidURL", (), {"valid": True, "error_type": None, "error_message": None}
        )()
        # Allow multiple sequential negative-control checks against research_company in one test.
        mcp.rate_limiter._limits["research_company"] = 20

        async with Client(mcp.server) as client:
            est_res = await client.call_tool(
                "estimate_run",
                {"company_url": "https://example.com", "mode": "full"},
            )
            estimate = json.loads(est_res.content[0].text)
            assert estimate["estimated_cost_usd"] > 0
            assert isinstance(estimate["approval_token"], str)
            assert estimate["approval_token"]

            # 1. Missing max_estimated_cost_usd fails closed even with keys present.
            no_cap = json.loads(
                (
                    await client.call_tool(
                        "research_company",
                        {
                            "company_name": "ExampleCo",
                            "company_url": "https://example.com",
                            "mode": "full",
                            "approval_token": estimate["approval_token"],
                        },
                    )
                )
                .content[0]
                .text
            )
            assert no_cap["error"] is True
            assert no_cap["error_type"] == "cost_cap_required"

            # 2. Cap below estimate fails closed.
            low_cap = json.loads(
                (
                    await client.call_tool(
                        "research_company",
                        {
                            "company_name": "ExampleCo",
                            "company_url": "https://example.com",
                            "mode": "full",
                            "max_estimated_cost_usd": 0.01,
                            "approval_token": estimate["approval_token"],
                        },
                    )
                )
                .content[0]
                .text
            )
            assert low_cap["error"] is True
            assert low_cap["error_type"] == "cost_cap_exceeded"

            # 3. Missing approval_token fails closed even with generous cap.
            no_token = json.loads(
                (
                    await client.call_tool(
                        "research_company",
                        {
                            "company_name": "ExampleCo",
                            "company_url": "https://example.com",
                            "mode": "full",
                            "max_estimated_cost_usd": 50.0,
                        },
                    )
                )
                .content[0]
                .text
            )
            assert no_token["error"] is True
            assert no_token["error_type"] == "approval_token_required"

            # 4. Mutated mode with prior token fails closed.
            mutated = json.loads(
                (
                    await client.call_tool(
                        "research_company",
                        {
                            "company_name": "ExampleCo",
                            "company_url": "https://example.com",
                            "mode": "premium",
                            "max_estimated_cost_usd": 50.0,
                            "approval_token": estimate["approval_token"],
                        },
                    )
                )
                .content[0]
                .text
            )
            assert mutated["error"] is True
            assert mutated["error_type"] == "invalid_approval_token"

            # 5. Exact approved estimate + token succeeds, and token replay fails closed.
            ok = json.loads(
                (
                    await client.call_tool(
                        "research_company",
                        {
                            "company_name": "ExampleCo",
                            "company_url": "https://example.com",
                            "mode": "full",
                            "max_estimated_cost_usd": estimate["estimated_cost_usd"],
                            "approval_token": estimate["approval_token"],
                        },
                    )
                )
                .content[0]
                .text
            )
            assert ok["accepted"] is True
            job_id = ok["job_id"]

            # Cancel before worker start (skip_background_tasks=True -> not_started).
            cancel_res = json.loads(
                (await client.call_tool("cancel_job", {"job_id": job_id})).content[0].text
            )
            assert cancel_res["success"] is True
            assert cancel_res["status"] == "cancelled"
            assert cancel_res["worker_exit_confirmed"] is True
            assert cancel_res["termination_method"] == "not_started"

            # Replaying the consumed token fails closed.
            replay = json.loads(
                (
                    await client.call_tool(
                        "research_company",
                        {
                            "company_name": "ExampleCo",
                            "company_url": "https://example.com",
                            "mode": "full",
                            "max_estimated_cost_usd": estimate["estimated_cost_usd"],
                            "approval_token": estimate["approval_token"],
                        },
                    )
                )
                .content[0]
                .text
            )
            assert replay["error"] is True
            assert replay["error_type"] == "invalid_approval_token"

    @pytest.mark.asyncio
    async def test_cancelled_running_job_preserves_unknown_usage_and_retained_artifacts(
        self, tmp_path: Path
    ) -> None:
        mcp = create_mcp_server(
            journal_path=str(tmp_path / "journal.json"),
            skip_background_tasks=True,
        )
        retained = tmp_path / "partial_report.md"
        retained.write_text("# Partial retained draft\n", encoding="utf-8")

        job = mcp.job_store.create("ExampleCo", "full")
        manifest_path = tmp_path / "run_manifest.json"
        manifest_path.write_text(
            json.dumps(
                {
                    "schema_version": "1.0",
                    "job_id": job.job_id,
                    "company_name": "ExampleCo",
                    "mode": "full",
                    "estimate": {
                        "cost_usd": 1.33,
                        "time_minutes": 45,
                        "estimated_at": "2026-12-28T11:59:00Z",
                    },
                    "approval": {
                        "approved_at": "2026-12-28T11:59:30Z",
                        "bound_to_estimate": True,
                    },
                    "execution": {
                        "started_at": "2026-12-28T12:00:00Z",
                        "completed_at": "2026-12-28T12:05:00Z",
                        "status": "cancelled",
                        "actual_cost_usd": None,
                        "actual_time_minutes": 5,
                    },
                    "artifacts": [str(retained)],
                }
            ),
            encoding="utf-8",
        )
        job.start_time = datetime(2026, 12, 28, 12, 0, 0, tzinfo=UTC)
        job.output_paths = [str(retained), str(manifest_path)]
        job.actual_cost_usd = None
        job.advance_stage(ResearchStage.WRITING)
        job.advance_stage(ResearchStage.CANCELLED)
        mcp.job_store.update(job)

        async with Client(mcp.server) as client:
            usage_res = await client.read_resource(
                f"primr://output/usage_summary/by_job/{job.job_id}"
            )
            usage = json.loads(usage_res.contents[0].text)
            assert usage["job_id"] == job.job_id
            assert usage["summary_count"] == 1
            summary = usage["summaries"][0]
            assert summary["estimate"]["cost_usd"] == 1.33
            assert summary["execution"]["status"] == "cancelled"
            assert summary["execution"]["actual_cost_usd"] is None

            artifacts_res = await client.read_resource(
                f"primr://output/artifacts/by_job/{job.job_id}"
            )
            artifacts = json.loads(artifacts_res.contents[0].text)
            assert artifacts["job_id"] == job.job_id
            assert any(
                Path(item["file_path"]).name == "partial_report.md"
                for item in artifacts["artifacts"]
            )

            status_res = await client.read_resource("primr://research/status")
            status_payload = json.loads(status_res.contents[0].text)
            assert status_payload["job_id"] == job.job_id
            assert status_payload["status"] == "cancelled"

            if supports_typescript():
                status_payload["possibly_stuck"] = True
                stdout, stderr, code = run_adapter(json.dumps(status_payload))
                assert code == 0, stderr
                adapted = json.loads(stdout)
                assert "action_required" not in adapted
                assert "may have accrued" in adapted["summary"]
                assert "No charges" not in adapted["summary"]
                assert "2 retained artifact(s)" in adapted["summary"]
                assert f"primr://output/usage_summary/by_job/{job.job_id}" in adapted["summary"]
                assert f"primr://output/artifacts/by_job/{job.job_id}" in adapted["summary"]

    @pytest.mark.asyncio
    async def test_ssrf_refusal_blocks_before_job_creation_or_provider_work(
        self, tmp_path: Path
    ) -> None:
        mcp = create_mcp_server(
            journal_path=str(tmp_path / "journal.json"),
            skip_background_tasks=True,
        )
        async with Client(mcp.server) as client:
            prep_refusal = json.loads(
                (
                    await client.call_tool(
                        "prep_company",
                        {
                            "company_name": "Metadata",
                            "company_url": "http://169.254.169.254/latest/meta-data/",
                        },
                    )
                )
                .content[0]
                .text
            )
            assert prep_refusal["error"] is True
            assert prep_refusal["error_type"] == "ssrf_blocked"
            assert mcp.job_store.get_active() is None
            assert mcp.job_store.get_latest_terminal() is None


class TestPlantedNegativeControls:
    """Negative controls proving drift, overstated capabilities, or unsafe fallbacks fail closed."""

    def test_planted_workflow_missing_approval_token_or_cap_fails(self) -> None:
        drifted = {
            "steps": [
                {
                    "id": "research",
                    "tool": "research_company",
                    "condition": "$approval_result.approved == true",
                    "args": {"company_name": "$inputs.company_name"},
                }
            ]
        }
        violations = _verify_workflow_cost_contract(drifted)
        assert len(violations) == 2
        assert any("max_estimated_cost_usd" in v for v in violations)
        assert any("approval_token" in v for v in violations)

    def test_planted_skill_ssrf_deep_workaround_and_zero_charge_claim_fail(self) -> None:
        drifted_body = (
            "- `ssrf_blocked`: switch to `deep` if appropriate.\n"
            "- Cancellation incurs no charges after stop.\n"
        )
        violations = _verify_skill_safety_text(drifted_body)
        assert len(violations) == 2
        assert any("ssrf_blocked" in v for v in violations)
        assert any("zero charges" in v for v in violations)

    def test_planted_overstated_capability_fails(self) -> None:
        violations = _verify_declared_capabilities(
            declared_tools={"estimate_run", "nonexistent_paid_bypass_tool"},
            declared_resources={"primr://research/status", "primr://output/unregistered"},
            live_tools={"estimate_run"},
            live_resources={"primr://research/status"},
        )
        assert len(violations) == 2
        assert any("nonexistent_paid_bypass_tool" in v for v in violations)
        assert any("primr://output/unregistered" in v for v in violations)

    @pytest.mark.skipif(
        not supports_typescript(), reason="Requires Node with built-in TypeScript support"
    )
    def test_planted_invalid_status_and_cost_cap_errors_fail_closed_in_ts_adapter(self) -> None:
        _, stderr, code = run_adapter(json.dumps({"company_name": "ExampleCo"}))
        assert code != 0
        err = json.loads(stderr)
        assert err["status"] == "error"
        assert err["code"] == "INVALID_STATUS"

        _, stderr2, code2 = run_adapter(json.dumps({"status": "invented_status"}))
        assert code2 != 0
        err2 = json.loads(stderr2)
        assert err2["code"] == "INVALID_STATUS"

        stdout, stderr3, code3 = run_adapter(
            json.dumps(
                {
                    "status": "failed",
                    "company_name": "ExampleCo",
                    "error_type": "cost_cap_exceeded",
                    "error_message": "Estimated cost $1.33 exceeds cap $0.50",
                }
            )
        )
        assert code3 == 0, stderr3
        parsed = json.loads(stdout)
        assert "stop." in parsed["action_required"].lower()
        assert "re-estimate" in parsed["action_required"].lower()
