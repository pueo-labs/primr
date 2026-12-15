"""Regression tests for Round 3 pre-release bug and security hardening."""

from __future__ import annotations

import asyncio
import json
import threading
import uuid
import zipfile
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


class TestA2AIPv6Allowlist:
    @pytest.mark.asyncio
    async def test_ipv6_loopback_accepted_and_fnmatch_spoof_rejected(self):
        from primr.a2a.server import PrimrA2AServer

        server = PrimrA2AServer(mcp_server=MagicMock(), host="::1", port=9000, require_auth=False)

        async def ok_app(_scope, _receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        guarded = server._with_transport_security(ok_app)

        async def call(host_header: str, origin_header: str | None = None) -> int:
            headers = [(b"host", host_header.encode("latin-1"))]
            if origin_header is not None:
                headers.append((b"origin", origin_header.encode("latin-1")))
            scope = {
                "type": "http",
                "server": ("127.0.0.1", 9000),
                "headers": headers,
            }
            statuses: list[int] = []

            async def send(msg):
                if msg["type"] == "http.response.start":
                    statuses.append(msg["status"])

            async def receive():
                return {"type": "http.request", "body": b""}

            await guarded(scope, receive, send)
            return statuses[0]

        assert await call("[::1]:9000", "http://[::1]:9000") == 200
        assert await call("1:9000") == 421
        assert await call("::9000") == 421
        assert await call("[::1]:9000", "http://1:9000") == 403
        assert await call("[::1]:9000", "http://::9000") == 403


class TestSkillPackPipelineAndParsingHardening:
    def test_enforce_total_cost_handles_unpriced_none_without_type_error(self, monkeypatch):
        from primr.skill_pack.config import SkillPackConfig
        from primr.skill_pack.pipeline import _enforce_total_cost

        monkeypatch.setattr(
            "primr.ai.stage_routing.stage_usage_delta",
            lambda _start: {"actual_cost_usd": None},
        )
        cfg = SkillPackConfig(max_total_cost_usd=1.0)
        _enforce_total_cost(cfg, {}, before_phase="refinement")

    def test_extract_json_rejects_non_object_payloads(self):
        from primr.skill_pack.prompts_loader import extract_json

        with pytest.raises(ValueError, match="No JSON object|Expected JSON object"):
            extract_json("[1, 2, 3]")
        with pytest.raises(ValueError, match="No JSON object|Expected JSON object"):
            extract_json('"just a string"')
        assert extract_json('```json\n{"ok": true}\n```') == {"ok": True}

    def test_attach_coherence_findings_handles_malformed_entries(self):
        from primr.skill_pack.refiner import attach_coherence_findings_as_issues
        from primr.skill_pack.schema import SkillPack, ValidationReport

        pack = SkillPack("ExampleCo", "https://acme.example", "2026-12-15", [])
        pack.validation = ValidationReport()
        report = attach_coherence_findings_as_issues(
            pack,
            {
                "trigger_collisions": ["not-a-dict", {"skill_a": "a", "skill_b": "b"}],
                "semantic_overlaps": "invalid",
                "strategic_inconsistencies": [123],
                "voice_drift": "tone drift",
            },
        )
        codes = [issue.code for issue in report.issues]
        assert "PACK-TRIGGER" in codes
        assert "PACK-VOICE" in codes

    def test_trigger_eval_parses_string_false_as_false(self, monkeypatch):
        from primr.skill_pack.trigger_eval import TriggerEval, score_description

        cases = [
            TriggerEval(query="should fire", should_trigger=True),
            TriggerEval(query="should not fire", should_trigger=False),
            TriggerEval(query="also false", should_trigger=False),
        ]
        monkeypatch.setattr(
            "primr.skill_pack.trigger_eval._llm",
            lambda *_a, **_kw: json.dumps({"triggers": ["true", "false", "no"]}),
        )
        score = score_description("example-skill", "Example description", cases)
        assert score.true_pos == 1
        assert score.true_neg == 2
        assert score.false_pos == 0

    def test_cowork_package_name_handles_non_ascii_and_trailing_separators(self):
        from primr.skill_pack.packager import _build_manifest

        pack_uuid = uuid.UUID("12345678-1234-5678-1234-567812345678")
        non_ascii = _build_manifest("\u6771\u4eac\u682a\u5f0f\u4f1a\u793e", "Tokyo", pack_uuid, [])
        assert non_ascii["packageName"] == "com.primr.skill-pack.12345678"

        long_name = "a" * 59 + " " + "b" * 20
        truncated = _build_manifest(long_name, "LongCo", pack_uuid, [])
        assert not truncated["packageName"].endswith(("-", "."))

    def test_remote_image_providers_respect_no_model_calls_gate(self):
        from primr.skill_pack.image_generation import (
            GeminiImageProvider,
            GrokImageProvider,
            ImageRequest,
            OpenAIImageProvider,
        )
        from primr.utils.model_policy import ModelCallsDisabledError, disable_model_calls

        req = ImageRequest(company_name="ExampleCo", style_prompt="minimal", width=192, height=192)
        with disable_model_calls():
            for provider in (GrokImageProvider(), GeminiImageProvider(), OpenAIImageProvider()):
                with pytest.raises(ModelCallsDisabledError):
                    provider.generate(req)


class TestRunBudgetAndConcurrencyHardening:
    def test_run_budget_baseline_excludes_prior_process_spend(self):
        from primr.utils.run_budget import RunBudget

        budget = RunBudget(1.00, baseline_spend_usd=5.00)
        budget.sync_spend(5.40)
        assert budget.spent == pytest.approx(0.40)
        assert budget.exceeded() is False
        budget.sync_spend(6.00)
        assert budget.exceeded() is True

    def test_model_breaker_quota_state_is_thread_safe(self):
        from primr.pipeline.model_breaker import ModelCircuitBreaker

        breaker = ModelCircuitBreaker()
        errors: list[Exception] = []

        def writer():
            try:
                for i in range(50):
                    breaker.mark_quota_exhausted(f"prov-{i % 5}")
            except Exception as exc:
                errors.append(exc)

        def reader():
            try:
                for i in range(50):
                    breaker.is_provider_quota_exhausted(f"prov-{i % 5}")
                    breaker.get_quota_status()
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=writer), threading.Thread(target=reader)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert errors == []


class TestProvidersAndResearchExecutorHardening:
    def test_xai_browse_rejects_expired_model_and_malformed_ticks(self):
        from primr.ai.providers.xai import XAIProvider

        provider = XAIProvider()
        with pytest.raises(ValueError, match="expired|retired|no longer available"):
            provider.browse_and_summarize("https://acme.example", model="grok-4-1-fast-reasoning")

        parsed = XAIProvider._parse_browse_response(
            "https://acme.example",
            {
                "output": [
                    {"type": "message", "content": [{"type": "output_text", "text": "hello"}]}
                ],
                "usage": {"input_tokens": 10, "output_tokens": 5, "cost_in_usd_ticks": "bad"},
            },
        )
        assert parsed is not None
        assert parsed.actual_cost_usd is None

        neg = XAIProvider._parse_browse_response(
            "https://acme.example",
            {
                "output": [
                    {"type": "message", "content": [{"type": "output_text", "text": "hello"}]}
                ],
                "usage": {"input_tokens": 10, "output_tokens": 5, "cost_in_usd_ticks": -5},
            },
        )
        assert neg is not None
        assert neg.actual_cost_usd is None

    def test_llm_xai_failover_uses_reasoning_role_for_analysis(self, monkeypatch):
        from primr.ai.llm import llm
        from primr.pipeline.llm_failover import LLMRole

        captured: list[LLMRole] = []

        def fake_failover(role, prompt, **kwargs):
            captured.append(role)
            return "ok"

        monkeypatch.setattr("primr.pipeline.llm_failover.call_with_failover", fake_failover)
        monkeypatch.setenv("XAI_API_KEY", "xai-test-key-123456")
        assert llm("analyze this", model_type="reasoning", model="grok-4.7") == "ok"
        assert captured == [LLMRole.REASONING]

    def test_stage_routing_multi_call_cost_avoids_cumulative_long_context_tier(self):
        from primr.ai.stage_routing import _actual_usage_cost
        from primr.config.models import PrimrModels

        # Gemini 4 Carbon has a 200k prompt tier threshold; 10 calls totaling
        # 250k input tokens should not be priced as a single >200k prompt.
        multi_cost = _actual_usage_cost("gemini-4-carbon", 250_000, 10_000, 0, call_count=10)
        standard = PrimrModels.calculate_cost("gemini-4-carbon", 250_000, 10_000)
        assert multi_cost == pytest.approx(standard)

    def test_stage_routing_foundry_requires_base_url(self, monkeypatch):
        from primr.ai.stage_routing import _provider_configured
        from primr.config.model_config import ModelConfig

        monkeypatch.setenv("AZURE_OPENAI_API_KEY", "key-1234567890")
        monkeypatch.delenv("AZURE_OPENAI_BASE_URL", raising=False)
        monkeypatch.delenv("AZURE_OPENAI_ENDPOINT", raising=False)
        cfg = ModelConfig(
            name="foundry-test",
            display_name="Foundry Test",
            provider="foundry",
            cost_per_1m_input_tokens=1.0,
            cost_per_1m_output_tokens=2.0,
            max_input_tokens=128_000,
            max_output_tokens=16_000,
        )
        assert _provider_configured(cfg) is False

    @pytest.mark.asyncio
    async def test_research_executor_records_cancelled_chapter_and_usage(self, monkeypatch):
        from primr.ai.research_executor import ResearchNodeExecutor

        executor = ResearchNodeExecutor.__new__(ResearchNodeExecutor)
        executor._max_concurrent = 2
        executor._file_search_store = None
        executor._semaphore = asyncio.Semaphore(2)
        executor._client = MagicMock()

        ch1 = SimpleNamespace(chapter_number=1, title="Ch1", research_prompt="p1")
        ch2 = SimpleNamespace(chapter_number=2, title="Ch2", research_prompt="p2")

        async def fake_execute(chapter, _company, _cb):
            if chapter.chapter_number == 1:
                raise asyncio.CancelledError()
            return SimpleNamespace(
                chapter_number=2,
                title="Ch2",
                content="ok",
                citations=[],
                duration_seconds=1.0,
                success=True,
                error=None,
                interaction_id="i2",
                usage=None,
            )

        with patch.object(executor, "execute_chapter", new=AsyncMock(side_effect=fake_execute)):
            # Patch ChapterResult isinstance check by returning real ChapterResult
            from primr.ai.research_executor import ChapterResult

            async def fake_execute_real(chapter, _company, _cb):
                if chapter.chapter_number == 1:
                    raise asyncio.CancelledError()
                return ChapterResult(chapter_number=2, title="Ch2", content="ok", success=True)

            with patch.object(
                executor, "execute_chapter", new=AsyncMock(side_effect=fake_execute_real)
            ):
                res = await executor.execute_all([ch1, ch2], "ExampleCo")

        assert len(res.chapters) == 2
        assert res.successful_chapters == 1
        assert res.failed_chapters == 1
        assert res.chapters[0].error == "Cancelled"
        executor.close()
        executor._client.close.assert_called_once()


class TestOutputAndConfigHardening:
    def test_zip_research_files_uses_resolved_working_dir(self, tmp_path, monkeypatch):
        from primr.output import output_utils

        working = tmp_path / "working"
        out_dir = tmp_path / "output"
        company_dir = working / "ExampleCo"
        company_dir.mkdir(parents=True)
        out_dir.mkdir(parents=True)
        (company_dir / "notes.txt").write_text("hello", encoding="utf-8")

        monkeypatch.setattr(output_utils, "WORKING_DIR", str(working))
        monkeypatch.setattr(output_utils, "OUTPUT_DIR", str(out_dir))
        output_utils.zip_research_files("ExampleCo")

        zips = list(out_dir.glob("*.zip"))
        assert len(zips) == 1
        with zipfile.ZipFile(zips[0]) as zf:
            names = zf.namelist()
        assert names == ["ExampleCo/notes.txt"]
        assert all(not name.startswith("..") for name in names)

    def test_pricing_config_and_openrouter_argon_expiration_are_current(self):
        from primr.config.models import PrimrModels
        from primr.config.settings import PricingConfig

        pricing = PricingConfig()
        assert pricing.gemini_input_per_million == 4.00
        assert pricing.gemini_output_per_million == 20.00

        argon = PrimrModels.get_model_config("google/gemini-4-argon")
        assert argon is not None
        assert argon.deprecated is True
        assert argon.expiration_date == date(2026, 12, 15)

    def test_grade_pairwise_default_judges_are_all_available(self):
        import importlib.util

        from primr.config.models import PrimrModels

        script = Path(__file__).resolve().parents[1] / "scripts" / "eval" / "grade_pairwise.py"
        spec = importlib.util.spec_from_file_location("grade_pairwise", script)
        assert spec is not None
        assert spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        for _provider, model_id in mod.JUDGES:
            cfg = PrimrModels.get_model_config(model_id)
            assert cfg is not None
            assert cfg.available is True
            cfg.require_available()
