"""Tests for typed search outcomes, model-written labels, and engine probes (#407)."""

from __future__ import annotations

import time
from unittest.mock import MagicMock, patch

from primr.core import cli_doctor
from primr.core.fast_run_summary import finalize_fast_run
from primr.core.strategy_outcome import StrategyOutcomeTracker
from primr.core.vendor_refresh_outcome import VendorRefreshTracker
from primr.data import search_utils


class TestTypedSearchOutcomes:
    def setup_method(self) -> None:
        search_utils._search_circuit.reset_all()

    def test_ok_outcome_uses_pinned_general_engines_and_labels_grokipedia(self) -> None:
        mock_results = [
            {"title": "News", "href": "https://news.example/story"},
            {"title": "AI Wiki", "href": "https://grokipedia.com/page/acme"},
            {"title": "Self", "href": "https://acme.example/about"},
        ]
        with (
            patch("primr.data.search_utils.time.sleep"),
            patch("ddgs.DDGS") as mock_ddgs,
        ):
            mock_ddgs.return_value.text.return_value = mock_results
            outcome = search_utils._search_ddg_with_outcome("news", "Acme", "https://acme.example")

        assert outcome.status == "ok"
        assert outcome.count == 2
        assert outcome.engines == search_utils.GENERAL_SEARCH_ENGINES
        assert outcome.model_written_count == 1
        assert outcome.results[0] == {"title": "News", "url": "https://news.example/story"}
        assert outcome.results[1] == {
            "title": "AI Wiki",
            "url": "https://grokipedia.com/page/acme",
            "source_class": "model_synthesis",
        }
        sent_backend = mock_ddgs.return_value.text.call_args.kwargs["backend"]
        assert "wikipedia" not in sent_backend
        assert "grokipedia" not in sent_backend

    def test_empty_outcome(self) -> None:
        with (
            patch("primr.data.search_utils.time.sleep"),
            patch("ddgs.DDGS") as mock_ddgs,
        ):
            mock_ddgs.return_value.text.return_value = []
            outcome = search_utils._search_ddg_with_outcome("news", "Acme", "https://acme.example")

        assert outcome.status == "empty"
        assert outcome.count == 0
        assert outcome.is_degraded is False

    def test_rate_limited_timeout_error_and_circuit_open(self) -> None:
        from ddgs.exceptions import DDGSException, RatelimitException, TimeoutException

        with (
            patch("primr.data.search_utils.time.sleep"),
            patch("ddgs.DDGS") as mock_ddgs,
        ):
            mock_ddgs.return_value.text.side_effect = RatelimitException("429")
            r = search_utils._search_ddg_with_outcome("q1", "Acme", "https://acme.example")
            assert r.status == "rate_limited"
            assert r.is_degraded is True

            mock_ddgs.return_value.text.side_effect = TimeoutException("timed out")
            t = search_utils._search_ddg_with_outcome("q2", "Acme", "https://acme.example")
            assert t.status == "timeout"
            assert t.is_degraded is True

            mock_ddgs.return_value.text.side_effect = DDGSException("backend failure")
            e = search_utils._search_ddg_with_outcome("q3", "Acme", "https://acme.example")
            assert e.status == "error"
            assert e.is_degraded is True

            # Three failures opened the circuit breaker.
            c = search_utils._search_ddg_with_outcome("q4", "Acme", "https://acme.example")
            assert c.status == "circuit_open"
            assert c.is_degraded is True

    def test_ddgs_no_results_exception_maps_to_empty(self) -> None:
        from ddgs.exceptions import DDGSException

        with (
            patch("primr.data.search_utils.time.sleep"),
            patch("ddgs.DDGS") as mock_ddgs,
        ):
            mock_ddgs.return_value.text.side_effect = DDGSException("No results found.")
            outcome = search_utils._search_ddg_with_outcome("q", "Acme", "https://acme.example")

        assert outcome.status == "empty"
        assert outcome.is_degraded is False

    def test_search_outcome_summary_counts_only(self) -> None:
        summary = search_utils.SearchOutcomeSummary()
        summary.record(
            search_utils.SearchOutcome(
                status="ok",
                results=[{"title": "T", "url": "https://secret.example"}],
                count=1,
                engines=("brave",),
                model_written_count=1,
            )
        )
        summary.record(
            search_utils.SearchOutcome(
                status="rate_limited",
                results=[],
                count=0,
                engines=("duckduckgo",),
                error="429",
            )
        )
        data = summary.to_dict()
        assert data == {
            "total_queries": 2,
            "degraded_queries": 1,
            "counts_by_status": {"ok": 1, "rate_limited": 1},
            "engines_used": ["brave", "duckduckgo"],
            "model_written_hits": 1,
        }
        assert "secret.example" not in str(data)
        assert summary.degraded_summary() == "rate_limited=1"


class TestProbeAndDoctorEngineAttribution:
    def test_probe_skips_failed_engine_and_names_answering_engine(self, monkeypatch) -> None:
        from ddgs.exceptions import RatelimitException

        monkeypatch.setenv("SEARCH_PROVIDER", "auto")

        def fake_text(query, max_results=1, backend=None):
            if backend == "duckduckgo":
                raise RatelimitException("429")
            if backend == "brave":
                return [{"title": "ok", "href": "https://news.example"}]
            return []

        with patch("ddgs.DDGS") as mock_ddgs:
            mock_ddgs.return_value.text.side_effect = fake_text
            outcome = search_utils.probe_search_engine("test")

        assert outcome.status == "ok"
        assert outcome.engines == ("brave",)

        with (
            patch("ddgs.DDGS") as mock_ddgs,
            patch("primr.core.cli_doctor.console") as mock_console,
        ):
            mock_ddgs.return_value.text.side_effect = fake_text
            ok, warnings = cli_doctor._check_search_connectivity(True, 0)

        assert ok is True
        assert warnings == 0
        mock_console.ok.assert_called_once_with("Web search working via brave (no API key needed)")


class TestSummaryDegradedExternalLabel:
    def test_degraded_cause_shown_beside_external_count(self, monkeypatch, tmp_path) -> None:
        monkeypatch.setattr(
            "primr.ai.grok_client.get_grok_session_usage",
            lambda: {"input_tokens": 100, "output_tokens": 50, "cached_input_tokens": 0},
        )
        monkeypatch.setattr("primr.utils.run_budget.observed_session_spend", lambda: 0.1)
        monkeypatch.setattr("primr.core.fast_run_summary._update_run_state", lambda *a, **kw: None)
        monkeypatch.setattr("primr.utils.usage_tracker.get_usage_tracker", lambda: MagicMock())

        with (
            patch("primr.core.fast_run_summary.log_job_summary"),
            patch("primr.core.fast_run_summary.console") as mock_console,
        ):
            finalize_fast_run(
                start_time=time.time() - 10,
                docx_path=str(tmp_path / "Acme_Strategic_Overview.docx"),
                strategy_paths={},
                output_dir=str(tmp_path),
                company_name="Acme",
                display_name="Acme",
                folder_path=str(tmp_path),
                written_sections_count=23,
                expected_sections_count=23,
                report_complete=True,
                total_words=10000,
                validated_source_count=4,
                pages_scraped=20,
                grok_tier="hybrid",
                report_trust_stats=[],
                strategy_trust_stats=[],
                search_query_count=8,
                vendor_refresh_tasks_started=0,
                strategy_outcome=StrategyOutcomeTracker(()).snapshot(),
                vendor_refresh_outcome=VendorRefreshTracker(()).snapshot(),
                search_outcomes={
                    "total_queries": 8,
                    "degraded_queries": 3,
                    "counts_by_status": {"ok": 5, "rate_limited": 2, "timeout": 1},
                    "engines_used": ["duckduckgo"],
                    "model_written_hits": 0,
                },
            )
        summary_items = dict(mock_console.summary.call_args.args[0])
        assert summary_items["External"] == "4 (rate_limited=2, timeout=1)"


class TestCollectionWarnsOnDegradedOutcomes:
    def test_collection_warns_and_records_outcomes_on_degraded_returns(self, tmp_path) -> None:
        from primr.core import fast_run_collection

        outcomes = iter(
            [
                search_utils.SearchOutcome(
                    status="rate_limited", results=[], count=0, engines=("duckduckgo",), error="429"
                ),
                search_utils.SearchOutcome(
                    status="timeout", results=[], count=0, engines=("duckduckgo",), error="timeout"
                ),
                search_utils.SearchOutcome(
                    status="circuit_open",
                    results=[],
                    count=0,
                    engines=("duckduckgo",),
                    error="open",
                ),
            ]
        )
        run_state_updates: dict = {}

        with (
            patch.object(fast_run_collection, "fetch_web_content", return_value={}),
            patch.object(
                fast_run_collection,
                "generate_external_search_queries",
                return_value=["q1", "q2", "q3"],
            ),
            patch.object(
                fast_run_collection,
                "search_web_with_outcome",
                side_effect=lambda *a, **kw: next(outcomes),
            ),
            patch.object(
                fast_run_collection,
                "_update_run_state",
                side_effect=lambda _fp, **kw: run_state_updates.update(kw),
            ),
            patch.object(
                fast_run_collection, "_build_resilience_event_listener", return_value=None
            ),
            patch.object(fast_run_collection, "_emit_working_brief_after_collection"),
            patch.object(fast_run_collection, "console") as mock_console,
            patch("primr.pipeline.integration.create_pipeline_executor", return_value=MagicMock()),
            patch("primr.core.source_relevance._assess_source_relevance", return_value={}),
        ):
            fast_run_collection._collect_research_data_fresh(
                company_name="Acme",
                website=None,
                folder_path=str(tmp_path),
                total_phases=6,
            )

        warn_messages = [
            str(call.args[0]) for call in mock_console.warn.call_args_list if call.args
        ]
        assert any(
            "3/3 search queries failed" in msg
            and "rate_limited=1" in msg
            and "timeout=1" in msg
            and "circuit_open=1" in msg
            for msg in warn_messages
        )
        assert run_state_updates["search_outcomes"]["degraded_queries"] == 3
        assert run_state_updates["search_outcomes"]["counts_by_status"] == {
            "rate_limited": 1,
            "timeout": 1,
            "circuit_open": 1,
        }


class TestGoogleFallbackQueryNoneCompanyName:
    def setup_method(self) -> None:
        search_utils._search_circuit.reset_all()

    def test_empty_google_fallback_omits_literal_none(self, monkeypatch) -> None:
        seen_queries: list[str] = []

        def fake_get(_url, params=None, timeout=15):
            del timeout
            seen_queries.append(str((params or {}).get("q", "")))
            resp = MagicMock()
            resp.raise_for_status.return_value = None
            resp.json.return_value = {}
            return resp

        monkeypatch.setattr(search_utils, "_google_api_available", True)
        monkeypatch.setattr(search_utils, "SEARCH_API_KEY", "fake-key")
        monkeypatch.setattr(search_utils, "SEARCH_ENGINE_ID", "fake-cx")
        monkeypatch.setattr(search_utils, "MAX_RETRIES", 2)
        monkeypatch.setattr(search_utils.time, "sleep", lambda _s: None)
        monkeypatch.setattr(search_utils.requests, "get", fake_get)

        outcome = search_utils._search_google_with_outcome("earnings", None, None)
        assert outcome.status == "empty"
        assert seen_queries == ["earnings", "earnings"]
        assert all("None" not in q for q in seen_queries)


class TestOutcomeSummaryMergeAndCompat:
    def test_merge_dicts_combines_phases_and_deduplicates_engines(self) -> None:
        merged = search_utils.SearchOutcomeSummary.merge_dicts(
            None,
            {
                "total_queries": 4,
                "degraded_queries": 1,
                "counts_by_status": {"ok": 3, "rate_limited": 1},
                "engines_used": ["duckduckgo", "brave"],
                "model_written_hits": 1,
            },
            {
                "total_queries": 3,
                "degraded_queries": 2,
                "counts_by_status": {"timeout": 1, "circuit_open": 1, "ok": 1},
                "engines_used": ["brave", "yahoo"],
                "model_written_hits": 2,
            },
        )
        assert merged == {
            "total_queries": 7,
            "degraded_queries": 3,
            "counts_by_status": {"ok": 4, "rate_limited": 1, "timeout": 1, "circuit_open": 1},
            "engines_used": ["duckduckgo", "brave", "yahoo"],
            "model_written_hits": 3,
        }
        assert (
            search_utils.format_degraded_search_counts(merged)
            == "rate_limited=1, timeout=1, circuit_open=1"
        )

    def test_search_web_outcome_compat_uses_typed_path_when_unpatched(self) -> None:
        expected = search_utils.SearchOutcome(
            status="rate_limited",
            results=[],
            count=0,
            engines=("duckduckgo",),
            error="429",
        )
        with patch.object(search_utils, "search_web_with_outcome", return_value=expected) as mock:
            outcome = search_utils.search_web_outcome_compat("news", "Acme", "https://acme.example")

        assert outcome is expected
        mock.assert_called_once()

    def test_search_web_outcome_compat_honors_patched_search_web(self, monkeypatch) -> None:
        monkeypatch.setattr(
            search_utils,
            "search_web",
            lambda _q, _c, _w: [
                {"title": "Story", "url": "https://news.example/a"},
                {"title": "AI Wiki", "url": "https://grokipedia.com/page/acme"},
            ],
        )
        outcome = search_utils.search_web_outcome_compat("news", "Acme", "https://acme.example")
        assert outcome.status == "ok"
        assert outcome.count == 2
        assert outcome.model_written_count == 1

    def test_search_web_outcome_compat_honors_custom_search_fn(self) -> None:
        outcome = search_utils.search_web_outcome_compat(
            "news",
            "Acme",
            "https://acme.example",
            search_fn=lambda _q, _c, _w: [],
        )
        assert outcome.status == "empty"
        assert outcome.count == 0
        assert outcome.is_degraded is False


class TestRemainingCallerOutcomeVisibility:
    def test_summary_merges_gap_cv_refine_outcomes_and_model_written_hits(
        self, monkeypatch, tmp_path
    ) -> None:
        import json

        (tmp_path / "_run_state.json").write_text(
            json.dumps(
                {
                    "gap_search_outcomes": {
                        "total_queries": 2,
                        "degraded_queries": 1,
                        "counts_by_status": {"ok": 1, "timeout": 1},
                        "engines_used": ["brave"],
                        "model_written_hits": 1,
                    },
                    "cv_search_outcomes": {
                        "total_queries": 2,
                        "degraded_queries": 1,
                        "counts_by_status": {"ok": 1, "circuit_open": 1},
                        "engines_used": ["duckduckgo"],
                        "model_written_hits": 0,
                    },
                    "refine_search_outcomes": {
                        "total_queries": 1,
                        "degraded_queries": 1,
                        "counts_by_status": {"error": 1},
                        "engines_used": ["duckduckgo"],
                        "model_written_hits": 1,
                    },
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setattr(
            "primr.ai.grok_client.get_grok_session_usage",
            lambda: {"input_tokens": 100, "output_tokens": 50, "cached_input_tokens": 0},
        )
        monkeypatch.setattr("primr.utils.run_budget.observed_session_spend", lambda: 0.1)
        monkeypatch.setattr("primr.core.fast_run_summary._update_run_state", lambda *a, **kw: None)
        monkeypatch.setattr("primr.utils.usage_tracker.get_usage_tracker", lambda: MagicMock())

        with (
            patch("primr.core.fast_run_summary.log_job_summary"),
            patch("primr.core.fast_run_summary.console") as mock_console,
        ):
            finalize_fast_run(
                start_time=time.time() - 10,
                docx_path=str(tmp_path / "Acme_Strategic_Overview.docx"),
                strategy_paths={},
                output_dir=str(tmp_path),
                company_name="Acme",
                display_name="Acme",
                folder_path=str(tmp_path),
                written_sections_count=23,
                expected_sections_count=23,
                report_complete=True,
                total_words=10000,
                validated_source_count=6,
                pages_scraped=20,
                grok_tier="hybrid",
                report_trust_stats=[],
                strategy_trust_stats=[],
                search_query_count=8,
                vendor_refresh_tasks_started=0,
                strategy_outcome=StrategyOutcomeTracker(()).snapshot(),
                vendor_refresh_outcome=VendorRefreshTracker(()).snapshot(),
                search_outcomes={
                    "total_queries": 3,
                    "degraded_queries": 1,
                    "counts_by_status": {"ok": 2, "rate_limited": 1},
                    "engines_used": ["duckduckgo"],
                    "model_written_hits": 0,
                },
            )
        summary_items = dict(mock_console.summary.call_args.args[0])
        assert (
            summary_items["External"]
            == "6 (rate_limited=1, timeout=1, circuit_open=1, error=1, model_written=2)"
        )

    def test_refine_default_gather_persists_and_warns_on_degraded_outcomes(
        self, tmp_path, caplog
    ) -> None:
        import json
        import logging

        from primr.core.refine import WeakSection, _default_gather

        (tmp_path / "_run_state.json").write_text("{}", encoding="utf-8")
        degraded = search_utils.SearchOutcome(
            status="rate_limited",
            results=[],
            count=0,
            engines=("duckduckgo",),
            error="429",
        )
        section = WeakSection(
            title="Competitive Landscape",
            word_count=80,
            citation_count=0,
            confidence_labels=0,
            reasons=("no citations",),
        )
        with (
            caplog.at_level(logging.WARNING, logger="primr.core.refine"),
            patch.object(search_utils, "search_web_with_outcome", return_value=degraded),
        ):
            evidence = _default_gather(
                "Acme",
                "https://acme.example",
                section,
                str(tmp_path),
            )

        assert evidence == ""
        assert any("rate_limited=2" in rec.getMessage() for rec in caplog.records)
        state = json.loads((tmp_path / "_run_state.json").read_text(encoding="utf-8"))
        assert state["refine_search_outcomes"]["degraded_queries"] == 2
        assert state["refine_search_outcomes"]["counts_by_status"] == {"rate_limited": 2}

    def test_research_agent_collect_external_sources_warns_on_degraded(self) -> None:
        from primr.core import research_agent

        degraded = search_utils.SearchOutcome(
            status="timeout",
            results=[],
            count=0,
            engines=("duckduckgo",),
            error="timeout",
        )
        with (
            patch.object(
                research_agent, "generate_external_search_queries", return_value=["q1", "q2"]
            ),
            patch.object(search_utils, "search_web_with_outcome", return_value=degraded),
            patch.object(research_agent, "console") as mock_console,
        ):
            data = research_agent._collect_standard_external_sources("Acme", "https://acme.example")

        assert data == {}
        assert any(
            "timeout=" in str(call.args[0])
            for call in mock_console.warn.call_args_list
            if call.args
        )

    def test_structured_research_gather_reports_degraded_search(self) -> None:
        from primr.core import structured_research

        degraded = search_utils.SearchOutcome(
            status="circuit_open",
            results=[],
            count=0,
            engines=("duckduckgo",),
            error="open",
        )
        messages: list[str] = []
        with (
            patch.object(structured_research, "fetch_web_content", return_value={}),
            patch.object(
                structured_research, "generate_external_search_queries", return_value=["q1"]
            ),
            patch.object(search_utils, "search_web_with_outcome", return_value=degraded),
        ):
            scraped = structured_research._collect_data(
                "Acme",
                "https://acme.example",
                progress=messages.append,
            )

        assert scraped.external_sources == {}
        assert any("circuit_open=" in msg for msg in messages)

    def test_verifier_subagent_records_typed_search_outcomes(self, tmp_path) -> None:
        import asyncio

        from primr.agentic.subagents.base import SubagentContext
        from primr.agentic.subagents.verifier import (
            ClaimVerification,
            VerifiableClaim,
            VerifierSubagent,
        )

        report = tmp_path / "report.md"
        report.write_text("# Report\n\nAcme raised $50M in 2025.\n", encoding="utf-8")
        ctx = SubagentContext(
            company_name="Acme",
            company_url="https://acme.example",
            working_dir=tmp_path,
            parent_results={"report_path": str(report)},
        )
        verifier = VerifierSubagent(ctx)
        claim = VerifiableClaim(
            claim_text="Acme raised $50M in 2025",
            section="Overview",
            importance=5,
        )
        degraded = search_utils.SearchOutcome(
            status="rate_limited",
            results=[],
            count=0,
            engines=("duckduckgo",),
            error="429",
        )

        async def _fake_classify(_claims, _results):
            return [ClaimVerification(claim=claim, status="unverified")]

        with (
            patch.object(verifier, "_extract_claims", return_value=[claim]),
            patch.object(verifier, "_classify_results", side_effect=_fake_classify),
            patch.object(search_utils, "search_web_with_outcome", return_value=degraded),
        ):
            sub_result = asyncio.run(verifier.execute())

        assert sub_result.is_success
        assert sub_result.data is not None
        assert sub_result.data.search_outcomes is not None
        assert sub_result.data.search_outcomes["degraded_queries"] == 1
        assert sub_result.data.search_outcomes["counts_by_status"] == {"rate_limited": 1}
        assert sub_result.metrics["search_outcomes"]["degraded_queries"] == 1
        assert sub_result.data.to_dict()["search_outcomes"]["counts_by_status"] == {
            "rate_limited": 1
        }

    def test_legacy_research_reports_degraded_external_search(self, tmp_path) -> None:
        from primr.core import legacy_research

        degraded = search_utils.SearchOutcome(
            status="error",
            results=[],
            count=0,
            engines=("duckduckgo",),
            error="network",
        )
        messages: list[str] = []
        services = legacy_research.LegacyServices(
            folder=lambda _c, _w: str(tmp_path),
            fetch=lambda *_a, **_kw: {"https://acme.example": "A" * 5000},
            validate=lambda _d: (True, "ok"),
            external_queries=lambda _c, _w, **_kw: ["q1"],
            summarize=lambda *_a, **_kw: "summary",
            model=lambda *_a, **_kw: "Section content " * 10,
            grade=lambda *_a, **_kw: (95, False, ""),
            save=lambda *_a, **_kw: None,
            prompts={},
        )
        with (
            patch.object(search_utils, "search_web_with_outcome", return_value=degraded),
            patch("primr.output.working_brief.emit_after_structured_scrape"),
            patch("primr.core.collection_coverage.record_run_collection"),
        ):
            legacy_research.run_research(
                "Acme",
                "https://acme.example",
                on_progress=messages.append,
                services=services,
                overview_fn=lambda *_a, **_kw: "Overview",
                section_fn=lambda *_a, **_kw: "Section",
            )

        assert any("error=" in msg for msg in messages)
