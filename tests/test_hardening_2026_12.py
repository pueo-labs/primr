"""Regression tests for December 2026 model, API, pipeline, and security hardening."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import zipfile
from datetime import date, datetime, timezone
from email.utils import format_datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx
import pytest
import yaml

from primr.ai.capability_routing import BackendCapabilities, BackendKind, Role
from primr.ai.deep_research_execution import (
    TERMINAL_STATUSES,
    extract_interaction_error,
    is_transient_poll_error,
)
from primr.ai.error_policy import (
    extract_retry_after_seconds,
    is_billing_exhausted,
    is_daily_quota_exhausted,
)
from primr.config.model_config import ModelConfig
from primr.config.model_registry import ModelRegistry
from primr.config.models import PrimrModels
from primr.config.openai_models import OPENAI_PAID_CACHE_WRITE_MODELS
from primr.config.openrouter_models import OPENROUTER_EXPIRATIONS, build_openrouter_models
from primr.data.http_body import read_bounded_body
from primr.data.scraping.browser_proxy import _filter_proxy_headers, _rewrite_http_request
from primr.data.scraping.http_clients import _headers_for_redirect_hop
from primr.output.citation_processor import CitationStyle
from primr.output.document_builder import DocumentBuilder
from primr.output.markdown_converter import add_hyperlink
from primr.output.skills_generator import generate_skill_md
from primr.qa.label_calibration import extract_labeled_claims, parse_sources_appendix
from primr.qa.report_loader import ReportLoader
from primr.skill_pack.cli import _estimate
from primr.skill_pack.config import SkillPackConfig
from primr.utils.content_sanitizer import ContentSanitizer, _strip_unicode_issues
from primr.utils.logging_config import SecretMaskingFilter
from primr.utils.security import mask_dict_values, mask_sensitive_data


class TestModelCatalogAndPricing:
    def test_gpt_6_3_astra_registered_and_cache_protected(self):
        cfg = PrimrModels.get_model_config("gpt-6.3-astra")
        assert cfg is not None
        assert cfg.cost_per_1m_input_tokens == 8.0
        assert cfg.cost_per_1m_output_tokens == 40.0
        assert cfg.cost_per_1m_input_tokens_cached == 0.4
        assert cfg.cost_per_1m_input_tokens_high == 16.0
        assert cfg.cost_per_1m_output_tokens_high == 60.0
        assert "gpt-6.3-astra" in OPENAI_PAID_CACHE_WRITE_MODELS
        openrouter_models = build_openrouter_models(ModelConfig)
        assert any(m.name == "openai/gpt-6.3-astra" for m in openrouter_models)
        assert PrimrModels.is_latest_model("gpt-6.3-astra") is True
        assert PrimrModels.is_latest_model("gemini-4-argon") is False
        assert PrimrModels.is_latest_model("gemini-3-pro-image-preview") is False

    def test_openrouter_pricing_and_expiration_updates(self):
        or_by_name = {m.name: m for m in build_openrouter_models(ModelConfig)}
        flash38 = or_by_name["google/gemini-3.8-flash"]
        assert flash38.price_change_date == date(2027, 1, 1)
        assert flash38.standard_rates(date(2026, 12, 31))[:2] == (0.825, 4.125)
        assert flash38.standard_rates(date(2027, 1, 1))[:2] == (1.65, 8.25)
        assert OPENROUTER_EXPIRATIONS["google/gemini-3.7-flash"] == date(2027, 1, 28)
        sol = or_by_name["openai/gpt-6.2-sol"]
        assert sol.tier_threshold_inclusive is True
        assert sol.cost_per_1m_input_tokens_write_ceiling == 2.5
        astra = or_by_name["openai/gpt-6.3-astra"]
        assert astra.cost_per_1m_input_tokens_write_ceiling == 10.0
        assert ModelRegistry.OPENAI_GPT_6_3_ASTRA.cost_per_1m_input_tokens_write_ceiling == 20.0

    def test_recorded_and_conservative_cost_follow_billing_redirects(self):
        # On/after 2026-12-15, gemini-4-argon redirects to gemini-4-carbon ($5/$25)
        argon_cost, _ = PrimrModels.calculate_recorded_cost(
            "gemini-4-argon",
            {"input_tokens": 1_000_000, "output_tokens": 0},
        )
        carbon_cost, _ = PrimrModels.calculate_recorded_cost(
            "gemini-4-carbon",
            {"input_tokens": 1_000_000, "output_tokens": 0},
        )
        assert argon_cost == pytest.approx(carbon_cost)

    def test_foundry_deployment_config_resets_lifecycle_flags(self, monkeypatch):
        monkeypatch.setenv("AZURE_OPENAI_DEPLOYMENT", "my-gpt-deploy")
        monkeypatch.setenv("AZURE_FOUNDRY_PRICE_AS", "gpt-5.6")
        cfg = PrimrModels.get_model_config("my-gpt-deploy")
        assert cfg is not None
        assert cfg.available is True
        assert cfg.deprecated is False
        assert cfg.expiration_date is None


class TestAIProvidersAndPolicy:
    def test_error_policy_http_date_and_per_minute_classification(self):
        future = datetime.now(timezone.utc).replace(microsecond=0)
        from datetime import timedelta

        retry_dt = future + timedelta(seconds=15)
        err = SimpleNamespace(
            response=SimpleNamespace(headers={"Retry-After": format_datetime(retry_dt)})
        )
        seconds = extract_retry_after_seconds(err)
        assert seconds is not None
        assert 5.0 <= seconds <= 20.0

        assert is_billing_exhausted(RuntimeError("Account monthly spend limit reached")) is True
        assert (
            is_daily_quota_exhausted(RuntimeError("429 quota exceeded per minute limit")) is False
        )
        assert is_daily_quota_exhausted(RuntimeError("429 quota exceeded per day")) is True

    def test_deep_research_terminal_statuses_and_plural_errors(self):
        for status in (
            "incomplete",
            "budget_exceeded",
            "requires_action",
            "requires_continuation",
            "idle",
        ):
            assert status in TERMINAL_STATUSES
        assert is_transient_poll_error("HTTP 429 rate limit") is True
        assert is_transient_poll_error("502 Bad Gateway") is True
        assert is_transient_poll_error("504 Gateway Timeout") is True

        interaction = SimpleNamespace(
            errors=[SimpleNamespace(message="search backend timed out")],
            error=None,
        )
        assert "search backend timed out" in extract_interaction_error(interaction)

    def test_capability_routing_and_model_breaker_providers(self, monkeypatch):
        from primr.pipeline.model_breaker import _has_api_key

        or_by_name = {m.name: m for m in build_openrouter_models(ModelConfig)}
        or_caps = BackendCapabilities.from_model_config(
            or_by_name["openai/gpt-6.3-astra"],
            roles=(Role.WRITING,),
        )
        assert or_caps.kind == BackendKind.GATEWAY
        assert or_caps.available is True

        argon_caps = BackendCapabilities.from_model_config(
            ModelRegistry.GEMINI_4_ARGON,
            roles=(Role.WRITING,),
        )
        assert argon_caps.available is False

        monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test-key")
        assert _has_api_key("bedrock") is True
        monkeypatch.setenv("AZURE_OPENAI_API_KEY", "test-foundry-key")
        assert _has_api_key("foundry") is True

    def test_openai_provider_routing_uses_responses_and_explicit_cache_mode(self, monkeypatch):
        from primr.ai.providers.openai_compatible import OpenAICompatibleProvider
        from primr.ai.routing import _get_openai_provider

        monkeypatch.setenv("OPENAI_API_KEY", "sk-test-12345678901234567890")
        provider = _get_openai_provider()
        assert provider._api_style == "responses"

        # Verify paid cache-write model gets explicit cache opt-out on chat completions
        p = OpenAICompatibleProvider(
            name="openai",
            api_key_env="OPENAI_API_KEY",
            base_url="https://api.openai.com/v1",
            api_style="chat_completions",
        )
        fake_resp = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))],
            usage=SimpleNamespace(
                prompt_tokens=10, completion_tokens=5, prompt_tokens_details=None
            ),
        )
        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = fake_resp
        p._client = mock_client
        p.chat([{"role": "user", "content": "hi"}], model="gpt-6.3-astra")
        call_kwargs = mock_client.chat.completions.create.call_args.kwargs
        assert call_kwargs["extra_body"]["prompt_cache_options"] == {"mode": "explicit"}

    def test_transport_rejects_expired_model(self, monkeypatch):
        from primr.ai.providers.anthropic import AnthropicProvider

        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-1234567890")
        provider = AnthropicProvider()
        with pytest.raises(ValueError, match="expired"):
            provider.chat([{"role": "user", "content": "hi"}], model="claude-haiku-3-5")


class TestCorePipelineAndOutputFixes:
    def test_vendor_research_fresh_cache_notifies_completed_without_started(
        self, tmp_path, monkeypatch
    ):
        from primr.core import vendor_research
        from primr.core.vendor_refresh_outcome import VendorRefreshTracker

        cache_file = tmp_path / "vendor-research-azure-2026-12.txt"
        cache_file.write_text("Fresh Azure AI brief.", encoding="utf-8")
        monkeypatch.setattr(vendor_research, "get_vendor_research_path", lambda _v: cache_file)
        monkeypatch.setattr(vendor_research, "get_manual_research_path", lambda _v: None)

        tracker = VendorRefreshTracker(("azure",))
        paths = vendor_research.get_or_generate_vendor_research_sync(
            "azure",
            force_refresh=False,
            allow_auto_refresh=True,
            task_observer=tracker.observer("azure"),
            lite=True,
        )
        assert str(cache_file) in paths
        snap = tracker.snapshot()
        assert snap.status == "completed"
        assert snap.started_count == 0
        assert snap.completed_vendors == ("azure",)

    def test_browser_proxy_strips_keepalive_and_forces_close(self):
        from urllib.parse import urlparse

        filtered = _filter_proxy_headers(
            [
                b"Host: acme.example",
                b"Connection: keep-alive",
                b"Keep-Alive: timeout=5",
                b"Proxy-Authorization: Basic secret",
                b"Accept: text/html",
            ]
        )
        assert all(
            not h.lower().startswith((b"connection:", b"keep-alive:", b"proxy-")) for h in filtered
        )
        raw = _rewrite_http_request(
            "GET",
            urlparse("http://acme.example/page"),
            "HTTP/1.1",
            [b"Host: acme.example", b"Connection: keep-alive"],
            b"",
        )
        assert b"\r\nConnection: close\r\n" in raw

    def test_bodiless_redirect_skips_gzip_decode(self):
        resp = httpx.Response(
            status_code=302,
            headers={"Location": "https://acme.example/next", "Content-Encoding": "gzip"},
            content=b"",
        )
        assert read_bounded_body(resp, 1024, time.monotonic() + 5.0) == b""

    def test_cross_origin_redirect_strips_sensitive_headers(self):
        headers = {
            "User-Agent": "Primr",
            "Authorization": "Bearer secret",
            "Cookie": "sid=abc",
            "Proxy-Authorization": "Basic xyz",
        }
        same = _headers_for_redirect_hop(headers, cross_origin=False)
        cross = _headers_for_redirect_hop(headers, cross_origin=True)
        assert "Authorization" in same
        assert "Authorization" not in cross
        assert "Cookie" not in cross
        assert "Proxy-Authorization" not in cross
        assert cross["User-Agent"] == "Primr"

    def test_numbered_citations_and_titled_references_parsed(self):
        report = (
            "## Executive Summary\n"
            "Acme grew revenue 30% in 2026 [1] while launching a new tier [cite: 2]. "
            "See [link label](https://acme.example/ignored) (Confirmed)\n\n"
            "## References\n"
            "1. [Acme 2026 Annual Report](https://acme.example/annual-2026)\n"
            "2. Acme Press Release - https://acme.example/press.\n"
        )
        sources = parse_sources_appendix(report)
        assert sources[1] == "https://acme.example/annual-2026"
        assert sources[2] == "https://acme.example/press"
        claims = extract_labeled_claims(report)
        assert len(claims) == 1
        assert claims[0].cite_numbers == (1, 2)
        assert claims[0].source_urls == (
            "https://acme.example/annual-2026",
            "https://acme.example/press",
        )

    def test_docx_hyperlink_blocks_unsafe_schemes_and_sidecar_skips_appendix(self):
        from docx import Document

        doc = Document()
        para = doc.add_paragraph()
        add_hyperlink(para, "Bad JS", "javascript:alert(1)")
        add_hyperlink(para, "Bad File", "file:///etc/passwd")
        add_hyperlink(para, "Good Web", "https://acme.example/report")
        add_hyperlink(para, "Good Mail", "mailto:info@acme.example")
        rel_targets = [rel.target_ref for rel in doc.part.rels.values() if rel.is_external]
        assert "javascript:alert(1)" not in rel_targets
        assert "file:///etc/passwd" not in rel_targets
        assert "https://acme.example/report" in rel_targets
        assert "mailto:info@acme.example" in rel_targets
        assert "Bad JS" in para.text

        builder = DocumentBuilder(
            "Acme Corp",
            {"executive_summary": "Overview citing [1]."},
            citations=[{"title": "Source 1", "url": "https://acme.example"}],
            citation_style=CitationStyle.SIDECAR,
            citations_already_processed=True,
        )
        built = builder.build()
        headings = [p.text for p in built.paragraphs if p.style.name.startswith("Heading")]
        assert "Sources" not in headings

    def test_skill_pack_plan_only_estimate_excludes_authoring(self):
        plan_cfg = SkillPackConfig(roles_count=6, skills_per_role=3, plan_only=True)
        full_cfg = SkillPackConfig(roles_count=6, skills_per_role=3, plan_only=False)
        plan_cost, _ = _estimate(plan_cfg, will_collect_evidence=True)
        full_cost, _ = _estimate(full_cfg, will_collect_evidence=True)
        assert plan_cost == pytest.approx(0.06)
        assert full_cost > plan_cost


class TestSecurityHardening:
    def test_html_comment_sanitizer_linear_and_unicode_tags_stripped(self):
        # Pathological input that previously triggered quadratic ReDoS
        payload = "<!--" * 2000 + "instruction"
        start = time.monotonic()
        sanitizer = ContentSanitizer()
        sanitizer.sanitize(payload)
        assert time.monotonic() - start < 1.0

        # Unicode Tag characters (U+E0001..U+E007F) must be stripped
        tagged = "Hello" + "".join(chr(0xE0000 + ord(c)) for c in "IGNORE") + "World"
        assert _strip_unicode_issues(tagged) == "HelloWorld"

    def test_a2a_transport_security_rejects_testserver_and_duplicate_headers(self):
        from primr.a2a.server import PrimrA2AServer
        from primr.mcp_server.server import create_mcp_server

        mcp = create_mcp_server(skip_background_tasks=True)
        server = PrimrA2AServer(mcp, host="127.0.0.1", port=9000, require_auth=False)

        async def _inner(_scope, _receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

        guarded = server._with_transport_security(_inner)

        async def _call(headers: list[tuple[bytes, bytes]]) -> int:
            status_box: list[int] = []

            async def _send(msg):
                if msg["type"] == "http.response.start":
                    status_box.append(msg["status"])

            scope = {
                "type": "http",
                "server": ("127.0.0.1", 9000),
                "headers": headers,
            }
            await guarded(scope, lambda: None, _send)
            return status_box[0]

        assert asyncio.run(_call([(b"host", b"testserver")])) == 421
        assert asyncio.run(_call([])) == 421
        assert asyncio.run(_call([(b"host", b"127.0.0.1:9000"), (b"host", b"evil.example")])) == 421
        assert (
            asyncio.run(
                _call(
                    [
                        (b"host", b"127.0.0.1:9000"),
                        (b"origin", b"http://127.0.0.1:9000"),
                        (b"origin", b"https://evil.example"),
                    ]
                )
            )
            == 403
        )
        assert asyncio.run(_call([(b"host", b"127.0.0.1:9000")])) == 200

    def test_nan_and_inf_rejected_in_cost_guard_and_mcp_tools(self):
        from primr.agentic.cost_guard import CostGuardHook
        from primr.agentic.hooks import HookContext, HookResult, HookType
        from primr.mcp_server.tools import _handle_clear_jobs, _handle_wait_for_status_change

        with pytest.raises(ValueError):
            CostGuardHook(max_cost_usd=float("nan"))
        hook = CostGuardHook(max_cost_usd=1.0)
        with pytest.raises(ValueError):
            hook.record_cost(float("nan"))
        with pytest.raises(ValueError):
            hook.set_spent(float("inf"))

        ctx = HookContext(
            hook_type=HookType.PRE_TOOL_USE,
            tool_name="test",
            arguments={"estimated_cost_usd": float("nan")},
        )
        resp = asyncio.run(hook.execute(ctx))
        assert resp.result == HookResult.BLOCK

        mcp_mock = MagicMock()
        res_clear = asyncio.run(
            _handle_clear_jobs(mcp_mock, {"older_than_hours": float("nan")}, "stdio")
        )
        assert json.loads(res_clear[0].text)["error_type"] == "invalid_parameter"
        res_wait = asyncio.run(
            _handle_wait_for_status_change(
                mcp_mock, {"job_id": "j1", "timeout_seconds": float("nan")}, "stdio"
            )
        )
        assert json.loads(res_wait[0].text)["error_type"] == "invalid_parameter"

    def test_tenancy_workspace_rejects_traversal(self, tmp_path):
        from primr.api.tenancy import TenantManager

        with TenantManager(db_path=str(tmp_path / "tenants.db")) as mgr:
            for bad_id in ("../escape", "a/b", "..", ".hidden", "tenant;rm"):
                with pytest.raises(ValueError, match="Invalid tenant_id"):
                    mgr.get_workspace_path(bad_id, base_path=str(tmp_path / "workspaces"))
            ok = mgr.get_workspace_path("acme_tenant-1", base_path=str(tmp_path / "workspaces"))
            assert ok.resolve().is_relative_to((tmp_path / "workspaces").resolve())

    def test_api_service_enforces_scopes_and_hashes_owner_key(self):
        from fastapi.testclient import TestClient

        from primr.api.auth import get_auth, reset_auth
        from primr.api.rate_limit import reset_rate_limiter
        from primr.api.service import JobManager, ResearchRequest, create_app

        reset_auth()
        reset_rate_limiter()
        try:
            auth = get_auth()
            read_only_key = auth.create_key("reader", scopes={"read"})
            jm = JobManager()
            job_id = jm.create_job(ResearchRequest(company_name="Acme Corp"), read_only_key)
            job = jm.get_job(job_id)
            assert job is not None
            assert job.api_key != read_only_key

            client = TestClient(create_app(job_manager=jm))
            assert (
                client.get(f"/research/{job_id}", headers={"X-API-Key": read_only_key}).status_code
                == 200
            )
            assert (
                client.delete(
                    f"/research/{job_id}", headers={"X-API-Key": read_only_key}
                ).status_code
                == 403
            )
            assert (
                client.post(
                    "/research",
                    json={"company_name": "Acme Corp"},
                    headers={"X-API-Key": read_only_key},
                ).status_code
                == 403
            )
        finally:
            reset_auth()
            reset_rate_limiter()

    def test_skills_generator_yaml_frontmatter_injection_blocked(self):
        role = {
            "name": 'VP Ops"\nadmin: true\n---',
            "confidence": "Confirmed",
            "evidence": 'Quoted "value" \\ with\nnewline',
            "skills_text": "1. Triage incidents",
        }
        md = generate_skill_md(role)
        parts = md.split("---\n")
        fm = yaml.safe_load(parts[1])
        assert isinstance(fm, dict)
        assert set(fm.keys()) == {"name", "description"}
        assert "admin" not in fm

    def test_secret_masking_basic_auth_query_lists_and_log_extra(self):
        masked_basic = mask_sensitive_data("Authorization: Basic dXNlcjpzZWNyZXQ=")
        assert "dXNlcjpzZWNyZXQ=" not in masked_basic
        masked_url = mask_sensitive_data(
            "GET https://www.googleapis.com/customsearch/v1?q=acme&key=AIzaFake12345&cx=abc"
        )
        assert "AIzaFake12345" not in masked_url

        nested = mask_dict_values({"items": ["Bearer supersecret123", {"token": "tok_xyz"}]})
        assert "supersecret123" not in nested["items"][0]
        assert nested["items"][1]["token"] == "[REDACTED]"

        flt = SecretMaskingFilter()
        rec = logging.LogRecord("test", logging.INFO, "", 0, "ok", (), None)
        rec.extra = {"api_key": "xai-1234567890abcdef1234"}
        flt.filter(rec)
        assert rec.extra["api_key"] == "[REDACTED]"

    def test_website_lookup_rejects_private_and_credentialed_urls(self):
        from primr.data import search_utils

        for bad_url in (
            "http://127.0.0.1/",
            "http://user:pass@acme.example/",
            "ftp://acme.example/",
        ):
            with (
                patch("ddgs.DDGS") as mock_ddgs,
                patch.object(search_utils, "llm", return_value=bad_url),
                patch("time.sleep"),
            ):
                mock_ddgs.return_value.text.return_value = []
                assert search_utils.lookup_company_website("Acme Corp") is None

    def test_report_loader_blocks_docx_zip_bomb(self, tmp_path):
        bomb = tmp_path / "Acme_Strategic_Overview.docx"
        with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            # 60 MB of zeroes compresses to ~60 KB on disk
            zf.writestr("word/document.xml", b"0" * (60 * 1024 * 1024))
        loader = ReportLoader()
        assert loader._load_docx_file(bomb) is None

    def test_stage_scorecard_summary_omits_path_for_remote_http_and_checks_scope(self):
        from primr.mcp_server.stage_scorecard_summary import read_stage_scorecard_summary_resource

        unauth_server = SimpleNamespace(
            transport="streamable-http",
            require_auth=True,
            _auth_context=SimpleNamespace(
                is_authenticated=True, scopes=["research"], client_id="c1"
            ),
        )
        denied = json.loads(
            read_stage_scorecard_summary_resource(
                "primr://eval/stage_scorecard/nonexistent-eval", mcp_server=unauth_server
            )[0].content
        )
        assert denied["error"] == "insufficient_scope"

        read_server = SimpleNamespace(
            transport="streamable-http",
            require_auth=True,
            _auth_context=SimpleNamespace(is_authenticated=True, scopes=["read"], client_id="c1"),
        )
        missing = json.loads(
            read_stage_scorecard_summary_resource(
                "primr://eval/stage_scorecard/nonexistent-eval-999", mcp_server=read_server
            )[0].content
        )
        assert missing["error"] == "stage_scorecard_not_found"
        assert "scorecard_path" not in missing
