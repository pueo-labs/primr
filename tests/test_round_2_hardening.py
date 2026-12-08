"""Regression tests for Round 2 reliability, QoL, and security hardening."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from primr.agentic.memory import CompanyMemory, ResearchMemory
from primr.core.cli import parse_args
from primr.core.run_state_io import _mutate_run_state
from primr.core.vendor_research import get_vendor_research_path
from primr.data.scraping.cache import ScrapeCache
from primr.data.scraping.content import extract_main_content
from primr.data.scraping.rate_limiter import RateLimitConfig, RateLimiter
from primr.data.search_utils import _is_excluded_search_url
from primr.mcp_server.auth import AuthConfig, PrimrTokenVerifier
from primr.mcp_server.security import RateLimiter as MCPRateLimiter
from primr.output.citation_processor import CitationProcessor
from primr.output.markdown_converter import markdown_to_docx
from primr.pipeline.model_breaker import FallbackChain, ModelCircuitBreaker
from primr.utils.chat_logger import _safe_session_log_path
from primr.utils.circuit_breaker import CircuitBreaker, CircuitBreakerConfig
from primr.utils.url_security import validate_redirect_url
from primr.utils.version_check import fetch_latest_version


class TestRound2ReliabilityAndQoL:
    def test_search_excluded_sites_does_not_drop_x_com_suffix_domains(self):
        assert _is_excluded_search_url("https://www.fedex.com/en-us/news.html") is False
        assert _is_excluded_search_url("https://netflix.com/investors") is False
        assert _is_excluded_search_url("https://spacex.com/updates") is False
        assert _is_excluded_search_url("https://dropbox.com/blog") is False
        assert _is_excluded_search_url("https://x.com/example/status/1") is True
        assert _is_excluded_search_url("https://mobile.x.com/example") is True
        assert _is_excluded_search_url("https://support.example.com/help") is True
        assert _is_excluded_search_url("https://example.com/support.html") is False

    def test_model_breaker_does_not_deadlock_half_open_on_non_quota_error(self):
        import time

        breaker = ModelCircuitBreaker(failure_threshold=1, recovery_timeout=0.01)
        chain = FallbackChain(name="test", models=("gemini-3.8-flash", "grok-4.7"))
        breaker.record_failure("gemini-3.8-flash")
        time.sleep(0.02)  # allow OPEN -> HALF_OPEN probe

        def _boom(_model: str):
            raise RuntimeError("transient 500")

        with pytest.raises(RuntimeError, match="transient 500"):
            breaker.execute_with_fallback(chain, _boom)

        # gemini-3.8-flash re-opened (failure recorded) rather than permanently wedged at HALF_OPEN
        time.sleep(0.02)
        assert breaker.is_healthy("gemini-3.8-flash") is True

    def test_model_breaker_reset_clears_quota_exhausted(self):
        breaker = ModelCircuitBreaker()
        breaker.mark_quota_exhausted("gemini")
        assert "gemini" in breaker._quota_exhausted
        breaker.reset()
        assert "gemini" not in breaker._quota_exhausted

    def test_circuit_breaker_reset_zeros_closed_failure_count(self):
        cb = CircuitBreaker(CircuitBreakerConfig(failure_threshold=3))
        cb.record_failure("svc")
        cb.record_failure("svc")
        assert cb.get_stats("svc").failure_count == 2
        cb.reset("svc")
        assert cb.get_stats("svc").failure_count == 0

    def test_mutate_run_state_aborts_on_transient_oserror_without_wiping(self, tmp_path: Path):
        state_file = tmp_path / "_run_state.json"
        original = {"phase": "scraping_complete", "completed_sections": ["overview"]}
        state_file.write_text(json.dumps(original), encoding="utf-8")

        with patch(
            "primr.core.run_state_io._load_run_state",
            return_value={"_recovered_from_corruption": True, "_corrupt_reason": "OSError: locked"},
        ):
            _mutate_run_state(str(tmp_path), lambda s: s.update({"phase": "wiped"}))

        persisted = json.loads(state_file.read_text(encoding="utf-8"))
        assert persisted == original

    def test_cli_csv_with_enrich_routes_to_enrich_command(self):
        config = parse_args(["--csv", "companies.csv", "--enrich"])
        assert config.command.value == "enrich"
        assert config.csv_file == "companies.csv"

    def test_scrape_cache_rejects_future_dated_entries(self, tmp_path: Path):
        cache = ScrapeCache(cache_dir=str(tmp_path), disk_ttl_hours=24)
        url = "https://acme.example/about"
        cache.set_raw(url, b"<html>hello</html>")
        cache.raw_memory.clear()

        meta_files = list(tmp_path.glob("*_meta.json"))
        assert len(meta_files) == 1
        meta = json.loads(meta_files[0].read_text(encoding="utf-8"))
        meta["timestamp"] = (datetime.now() + timedelta(hours=2)).isoformat()
        meta_files[0].write_text(json.dumps(meta), encoding="utf-8")

        assert cache.get_raw(url) is None

    def test_rate_limiter_uses_monotonic_clock(self):
        rl = RateLimiter(RateLimitConfig(per_host_requests_per_minute=60, per_host_burst=2))
        rl.acquire("acme.example")
        rl.backoff("acme.example", retry_after=0.01)
        assert rl._backoff_until["acme.example"] > 0

    def test_extract_main_content_strips_html_comments(self):
        html = b"<html><body><main><p>Real company fact.</p><!-- SECRET_CMS_NOTE --></main></body></html>"
        text = extract_main_content(html)
        assert "Real company fact." in text
        assert "SECRET_CMS_NOTE" not in text

    def test_markdown_to_docx_handles_pipeless_gfm_table_escaped_pipe_and_triple_dash_text(
        self, tmp_path: Path
    ):
        from docx import Document

        md = (
            "## Summary\n\n"
            "Col A | Col B\n"
            "--- | ---\n"
            "A \\| 1 | B2\n\n"
            "--- Leading dashes paragraph should survive.\n\n"
            "---\n"
        )
        out = tmp_path / "test.docx"
        markdown_to_docx(md, out)
        doc = Document(str(out))
        assert len(doc.tables) == 1
        assert len(doc.tables[0].rows) == 2  # header + 1 data row (separator skipped)
        assert doc.tables[0].rows[1].cells[0].text == "A | 1"
        assert doc.tables[0].rows[1].cells[1].text == "B2"
        all_paras = "\n".join(p.text for p in doc.paragraphs)
        assert "Leading dashes paragraph should survive." in all_paras

    def test_citation_processor_normalizes_uppercase_scheme_and_query_order(self):
        proc = CitationProcessor()
        r1 = proc.process_content("See [A](HTTPS://acme.example/doc?b=2&a=1).")
        r2 = proc.process_content("See [B](https://acme.example/doc?a=1&b=2&utm_source=x).")
        assert "[1]" in r1.transformed_content
        assert "[1]" in r2.transformed_content
        assert len(proc.citations) == 1


class TestRound2SecurityHardening:
    @pytest.mark.parametrize(
        "bad", ["//evil.com", "/\\evil.com", "\\\\evil.com", " /ok", "/ok\r\nX:1"]
    )
    def test_validate_redirect_url_blocks_backslash_and_control_chars(self, bad: str):
        assert validate_redirect_url(bad) is False

    def test_validate_redirect_url_allows_clean_relative(self):
        assert validate_redirect_url("/reports/123") is True

    def test_vendor_research_path_rejects_traversal(self):
        with pytest.raises(ValueError, match="Unsupported vendor"):
            get_vendor_research_path("../../etc", "2026-12")
        with pytest.raises(ValueError, match="Invalid vendor research month"):
            get_vendor_research_path("aws", "../../etc")

    def test_auth_config_rejects_invalid_admin_token_max_age_in_cloud_mode(self, monkeypatch):
        monkeypatch.setenv("AZURE_CLIENT_ID", "test-cloud-client")
        monkeypatch.setenv("MCP_ADMIN_TOKEN_MAX_AGE_HOURS", "24h")
        with pytest.raises(ValueError, match="MCP_ADMIN_TOKEN_MAX_AGE_HOURS"):
            AuthConfig.from_env()

    def test_jwt_rejects_admin_prefix_subject_collision(self):
        verifier = PrimrTokenVerifier(AuthConfig(jwt_secret="s" * 40))
        err = verifier._validate_jwt_claims({"sub": "admin-deadbeef1234", "exp": 9999999999})
        assert err == "Reserved subject claim"

    def test_version_check_rejects_terminal_escape_payload(self):
        fake_resp = MagicMock()
        fake_resp.content = b'{"info":{"version":"99.0.0\\u001b]2;pwn\\u0007"}}'
        fake_resp.json.return_value = {"info": {"version": "99.0.0\x1b]2;pwn\x07"}}
        with patch("requests.get", return_value=fake_resp):
            assert fetch_latest_version() is None

    def test_chat_logger_rejects_path_traversal_session_id(self):
        with pytest.raises(ValueError, match="Invalid chat log session_id"):
            _safe_session_log_path("../../escape")

    def test_research_memory_rejects_punctuation_only_company_name(self, tmp_path: Path):
        mem = ResearchMemory(storage_path=tmp_path)
        with pytest.raises(ValueError, match="alphanumeric"):
            mem._save_company(CompanyMemory(company_name="!!!"))

    def test_mcp_rate_limiter_has_expensive_buckets_and_bounds_clients(self):
        rl = MCPRateLimiter()
        assert "generate_skill_pack" in rl.DEFAULT_LIMITS
        assert "delegate_to_agent" in rl.DEFAULT_LIMITS
        assert "read_resource" in rl.DEFAULT_LIMITS
        rl._MAX_TRACKED_CLIENTS = 5
        for i in range(10):
            rl.check_and_record(f"client-{i}", "read_resource")
        assert len(rl._clients) <= 5

    @pytest.mark.asyncio
    async def test_mcp_resources_require_read_scope_over_http(self):
        from primr.mcp_server.server import PrimrMCPServer
        from tests.mcp_server.sdk_compat import read_resource_handler

        server = PrimrMCPServer(transport="streamable-http", require_auth=True)
        server._auth_context = SimpleNamespace(
            client_id="delegate-only",
            is_authenticated=True,
            is_admin=False,
            scopes=["delegate"],
        )
        res = await read_resource_handler(server, "primr://research/status")
        payload = json.loads(res.contents[0].text)
        assert payload["error"] == "insufficient_scope"

    @pytest.mark.asyncio
    async def test_a2a_server_blocks_non_loopback_plaintext_without_opt_in(self):
        from primr.a2a.server import PrimrA2AServer
        from primr.mcp_server.server import PrimrMCPServer

        mcp_server = PrimrMCPServer(transport="streamable-http", require_auth=True)
        a2a_server = PrimrA2AServer(mcp_server, host="0.0.0.0", port=9000, require_auth=True)
        with pytest.raises(ValueError, match="allow_plaintext"):
            await a2a_server.run()
