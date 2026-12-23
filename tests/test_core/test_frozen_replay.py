"""Hermetic tests for frozen writer-input persistence and replay (#409)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

from primr.core.fast_run_gaps import FROZEN_WRITER_INPUTS_NAME, deepen_research
from primr.core.fast_run_hiring import FROZEN_HIRING_BLOCK_NAME, collect_hiring_block
from primr.core.fast_run_validation import cross_validate_and_enrich
from primr.core.frozen_replay import (
    COLLECTION_CACHE_NAME,
    FROZEN_CV_ENRICHMENT_NAME,
    load_frozen_writer_inputs,
)

if TYPE_CHECKING:
    import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def _load_replay_script():
    path = REPO_ROOT / "scripts" / "eval" / "replay_writer.py"
    spec = importlib.util.spec_from_file_location("replay_writer", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_hiring_gaps_and_validation_persist_frozen_inputs(monkeypatch, tmp_path: Path) -> None:
    signals = SimpleNamespace(
        source="greenhouse",
        postings_found=2,
        postings_selected=2,
        postings_extracted=2,
        company_slug="acme",
        tech_stack=["Python"],
        strategic_initiatives=["Platform"],
        is_empty=lambda: False,
    )
    monkeypatch.setattr("primr.data.hiring_signals.gather_hiring_signals", lambda *a, **k: signals)
    monkeypatch.setattr(
        "primr.data.hiring_signals.render_for_prompt",
        lambda _s: "Hiring 2 platform engineers.",
    )
    monkeypatch.setattr("primr.core.fast_run_hiring._update_run_state", lambda *a, **k: None)
    monkeypatch.setattr(
        "primr.core.fast_run_hiring._refresh_working_brief_hiring", lambda *a, **k: None
    )
    monkeypatch.setattr(
        "primr.core.collection_coverage.record_run_collection", lambda *a, **k: None
    )

    hiring_block = collect_hiring_block(
        company_label="Acme Corp",
        website="https://acme.example",
        scraped_data={"https://acme.example": "About Acme"},
        folder_path=str(tmp_path),
    )
    assert (tmp_path / FROZEN_HIRING_BLOCK_NAME).read_text(encoding="utf-8") == hiring_block

    monkeypatch.setattr(
        "primr.core.fast_run_gaps._fast_gap_analysis",
        lambda *a, **k: (["acme revenue"], "GAP: revenue\nQUERY: acme revenue"),
    )
    from primr.data.search_utils import SearchOutcome

    monkeypatch.setattr(
        "primr.core.fast_run_gaps.search_web_with_outcome",
        lambda *a, **k: SearchOutcome(
            status="ok",
            results=[{"url": "https://press.example/acme-earnings"}],
            count=1,
            engines=("duckduckgo",),
        ),
    )
    monkeypatch.setattr(
        "primr.core.fast_run_gaps.scrape_external_sources_validated",
        lambda cands, **k: {cands[0]["url"]: "Acme reported $10M ARR."},
    )
    monkeypatch.setattr("primr.core.fast_run_gaps._update_run_state", lambda *a, **k: None)

    insights_file = tmp_path / "insights.txt"
    source_urls = ["https://news.example/initial"]
    source_urls_seen = set(source_urls)
    ext_text = ["[Source: https://news.example/initial]\nInitial text"]
    ext_raw = ["[Source: https://news.example/initial]\nInitial raw"]
    gaps = deepen_research(
        company_name="Acme Corp",
        company_label="Acme Corp",
        website="https://acme.example",
        raw_corpus="[Page: https://acme.example]\nAbout Acme",
        external_sources_raw="[Source: https://news.example/initial]\nInitial raw",
        combined_insights="initial insights",
        summarized="site summary",
        hiring_block=hiring_block,
        source_urls=source_urls,
        source_urls_seen=source_urls_seen,
        external_text_parts=ext_text,
        external_raw_parts=ext_raw,
        grok_reasoning="grok-4.7",
        folder_path=str(tmp_path),
        insights_file=str(insights_file),
        total_phases=5,
    )
    assert (tmp_path / FROZEN_WRITER_INPUTS_NAME).is_file()

    monkeypatch.setattr(
        "primr.pipeline.integration.cross_validate_with_recovery",
        lambda exec_, fn, fp: SimpleNamespace(success=True, output=fn(), skip_reason=None),
    )
    monkeypatch.setattr(
        "primr.core.fast_run_validation.search_web_with_outcome",
        lambda *a, **k: SearchOutcome(
            status="ok",
            results=[{"url": "https://analyst.example/acme"}],
            count=1,
            engines=("duckduckgo",),
        ),
    )
    monkeypatch.setattr(
        "primr.core.fast_run_validation.scrape_external_sources_validated",
        lambda cands, **k: {cands[0]["url"]: "Extra analyst evidence."},
    )
    monkeypatch.setattr(
        "primr.core.fast_run_validation._fast_regenerate_section",
        lambda *a, **k: "## Executive Summary\nEnriched text.\n",
    )

    cross_validate_and_enrich(
        company_name="Acme Corp",
        company_label="Acme Corp",
        website="https://acme.example",
        report_content="## Executive Summary\nOriginal text.\n",
        source_urls=source_urls,
        source_urls_seen=source_urls_seen,
        review_report=lambda *a, **k: {
            "weak_sections": [{"title": "Executive Summary", "queries": ["acme analyst"]}],
            "contradictions": [],
        },
        analysis_workbook="workbook",
        grok_reasoning="grok-4.7",
        grok_writing="grok-4.7",
        reasoning_session=None,
        recovery_executor=MagicMock(),
        folder_path=str(tmp_path),
        total_phases=5,
    )
    assert (tmp_path / FROZEN_CV_ENRICHMENT_NAME).is_file()

    loaded = load_frozen_writer_inputs(tmp_path)
    assert loaded.is_complete
    assert loaded.source == FROZEN_WRITER_INPUTS_NAME
    assert loaded.hiring_block == hiring_block
    assert loaded.external_sources_raw == gaps.external_sources_raw
    assert "https://press.example/acme-earnings" in loaded.source_urls
    assert len(loaded.cv_enrichment_sections) == 1
    assert loaded.cv_enrichment_sections[0]["section_title"] == "Executive Summary"


def test_legacy_collection_cache_flags_missing_artifacts(tmp_path: Path) -> None:
    (tmp_path / COLLECTION_CACHE_NAME).write_text(
        json.dumps(
            {
                "version": 1,
                "scraped_data": {"https://acme.example": "About Acme"},
                "pages_scraped": 1,
                "summarized": "Summary",
                "raw_corpus": "[Page: https://acme.example]\nAbout Acme",
                "total_scraped_chars": 10,
                "external_data": {"https://news.example/a": "Body A"},
                "external_query_count": 1,
            }
        ),
        encoding="utf-8",
    )
    loaded = load_frozen_writer_inputs(tmp_path)
    assert not loaded.is_complete
    assert loaded.source == COLLECTION_CACHE_NAME
    assert "post_gap_sources" in loaded.degraded_missing
    assert FROZEN_HIRING_BLOCK_NAME in loaded.degraded_missing
    assert FROZEN_CV_ENRICHMENT_NAME in loaded.degraded_missing


def test_replay_script_dry_run_and_cost_gates(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    (tmp_path / FROZEN_WRITER_INPUTS_NAME).write_text(
        json.dumps(
            {
                "version": 1,
                "company_label": "Acme Corp",
                "website": "https://acme.example",
                "raw_corpus": "corpus",
                "external_sources_raw": "external",
                "combined_insights": "insights",
                "summarized": "summary",
                "hiring_block": "hiring",
                "source_urls": ["https://news.example/a"],
                "external_text_parts": ["part"],
                "external_raw_parts": ["raw"],
                "hypothesis_block": "",
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / FROZEN_CV_ENRICHMENT_NAME).write_text(
        json.dumps({"version": 1, "sections": []}), encoding="utf-8"
    )
    replay = _load_replay_script()

    rc_dry = replay.main([str(tmp_path), "--dry-run", "--json"])
    assert rc_dry == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["live_collection"] is False
    assert payload["inventory"]["is_complete"] is True
    assert payload["estimate"]["total_estimated_usd"] > 0

    rc_no_yes = replay.main([str(tmp_path), "--max-cost", "10.0"])
    assert rc_no_yes == 2

    rc_over_cap = replay.main([str(tmp_path), "--yes", "--max-cost", "0.01"])
    assert rc_over_cap == 2

    called = False

    def _fail_if_called(*_args, **_kwargs) -> int:
        nonlocal called
        called = True
        return 0

    replay._run_replay = _fail_if_called
    for bad_cap in ("nan", "inf", "-1"):
        rc_bad_cap = replay.main([str(tmp_path), "--yes", "--max-cost", bad_cap])
        assert rc_bad_cap == 2
    assert called is False
