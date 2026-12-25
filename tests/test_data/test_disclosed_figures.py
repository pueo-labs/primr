"""Hermetic tests for domain-anchored SEC XBRL disclosed figures (#406)."""

from __future__ import annotations

import json
from typing import Any

from primr.core.collection_coverage import load_prep_coverage
from primr.core.evidence_bundle import collect_evidence_bundle
from primr.core.evidence_bundle_input import load_prepared_evidence
from primr.data.disclosed_figures import (
    EDGAR_COMPANYFACTS_BASE,
    EDGAR_TICKER_INDEX,
    DisclosedFigure,
    collect_disclosed_figures,
    compute_derived_ratios,
    extract_disclosed_figures,
    format_figure_value,
    render_disclosed_figures_block,
)
from primr.data.wikipedia_identity import (
    WIKIDATA_API,
    WIKIPEDIA_API,
    VerifiedCompanyIdentity,
    find_verified_company_identity,
    find_verified_wikipedia_title,
)


def _synthetic_companyfacts() -> dict[str, Any]:
    return {
        "cik": 123456,
        "entityName": "Acme Corp",
        "facts": {
            "us-gaap": {
                "RevenueFromContractWithCustomerExcludingAssessedTax": {
                    "units": {
                        "USD": [
                            # Quarterly row inside a 10-K comparative note (must be skipped)
                            {
                                "start": "2025-10-01",
                                "end": "2025-12-31",
                                "val": 999,
                                "form": "10-K",
                                "filed": "2026-02-20",
                                "accn": "0000123456-26-000010",
                            },
                            # Older filing for FY2025 (must be superseded by amended filing)
                            {
                                "start": "2025-01-01",
                                "end": "2025-12-31",
                                "val": 100_000_000,
                                "form": "10-K",
                                "filed": "2026-02-20",
                                "accn": "0000123456-26-000010",
                            },
                            {
                                "start": "2025-01-01",
                                "end": "2025-12-31",
                                "val": 101_500_000,
                                "form": "10-K/A",
                                "filed": "2026-03-15",
                                "accn": "0000123456-26-000042",
                            },
                            {
                                "start": "2024-01-01",
                                "end": "2024-12-31",
                                "val": 85_000_000,
                                "form": "10-K",
                                "filed": "2025-02-18",
                                "accn": "0000123456-25-000009",
                            },
                            {
                                "start": "2023-01-01",
                                "end": "2023-12-31",
                                "val": 70_000_000,
                                "form": "10-K",
                                "filed": "2024-02-18",
                                "accn": "0000123456-24-000008",
                            },
                        ]
                    }
                },
                "OperatingIncomeLoss": {
                    "units": {
                        "USD": [
                            {
                                "start": "2025-01-01",
                                "end": "2025-12-31",
                                "val": -4_200_000,
                                "form": "10-K",
                                "filed": "2026-02-20",
                                "accn": "0000123456-26-000010",
                            }
                        ]
                    }
                },
                "CashAndCashEquivalentsAtCarryingValue": {
                    "units": {
                        "USD": [
                            {
                                "end": "2025-12-31",
                                "val": 40_000_000,
                                "form": "10-K",
                                "filed": "2026-02-20",
                                "accn": "0000123456-26-000010",
                            }
                        ]
                    }
                },
            },
            "dei": {
                "EntityCommonStockSharesOutstanding": {
                    "units": {
                        "shares": [
                            {
                                "end": "2026-02-01",
                                "val": 12_345_678,
                                "form": "10-K",
                                "filed": "2026-02-20",
                                "accn": "0000123456-26-000010",
                            }
                        ]
                    }
                }
            },
        },
    }


def _wikidata_http_get(
    url: str,
    *,
    timeout: float = 10.0,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    max_body_bytes: int = 8_000_000,
) -> tuple[int | None, bytes | None, str | None]:
    del timeout, headers, max_body_bytes
    params = params or {}
    if url == WIKIPEDIA_API and params.get("list") == "search":
        body = {"query": {"search": [{"title": "Acme Corp"}]}}
        return 200, json.dumps(body).encode("utf-8"), url
    if url == WIKIPEDIA_API and params.get("prop") == "pageprops":
        body = {
            "query": {
                "pages": {
                    "1": {"title": "Acme Corp", "pageprops": {"wikibase_item": "Q42"}},
                }
            }
        }
        return 200, json.dumps(body).encode("utf-8"), url
    if url == WIKIDATA_API and params.get("action") == "wbgetentities":
        body = {
            "entities": {
                "Q42": {
                    "claims": {
                        "P856": [
                            {
                                "rank": "preferred",
                                "mainsnak": {
                                    "snaktype": "value",
                                    "datavalue": {"value": "https://acme.example"},
                                },
                            }
                        ],
                        "P5531": [
                            {
                                "rank": "normal",
                                "mainsnak": {
                                    "snaktype": "value",
                                    "datavalue": {"value": "123456"},
                                },
                            }
                        ],
                        "P1278": [
                            {
                                "rank": "normal",
                                "mainsnak": {
                                    "snaktype": "value",
                                    "datavalue": {"value": "549300EXAMPLELEI0001"},
                                },
                            }
                        ],
                        "P249": [
                            {
                                "rank": "normal",
                                "mainsnak": {
                                    "snaktype": "value",
                                    "datavalue": {"value": "ACME"},
                                },
                            }
                        ],
                    }
                }
            }
        }
        return 200, json.dumps(body).encode("utf-8"), url
    if url == f"{EDGAR_COMPANYFACTS_BASE}/CIK0000123456.json":
        return 200, json.dumps(_synthetic_companyfacts()).encode("utf-8"), url
    if url == EDGAR_TICKER_INDEX:
        body = {
            "0": {"cik_str": 999999, "ticker": "ACMX", "title": "Acme Holdings International"},
        }
        return 200, json.dumps(body).encode("utf-8"), url
    return 404, b"", url


def test_wikidata_identity_extracts_regulatory_claims() -> None:
    identity = find_verified_company_identity(
        "Acme Corp", "https://acme.example", http_get=_wikidata_http_get, timeout=5.0
    )
    assert identity is not None
    assert identity.title == "Acme Corp"
    assert identity.wikidata_id == "Q42"
    assert identity.cik == "0000123456"
    assert identity.lei == "549300EXAMPLELEI0001"
    assert identity.ticker == "ACME"
    assert (
        find_verified_wikipedia_title(
            "Acme Corp", "https://acme.example", http_get=_wikidata_http_get, timeout=5.0
        )
        == "Acme Corp"
    )


def test_collect_requires_sec_contact(monkeypatch) -> None:
    monkeypatch.delenv("PRIMR_SEC_CONTACT", raising=False)
    calls: list[str] = []

    def _spy(url: str, **kwargs: Any) -> tuple[int | None, bytes | None, str | None]:
        calls.append(url)
        return _wikidata_http_get(url, **kwargs)

    result = collect_disclosed_figures("Acme Corp", "https://acme.example", http_get=_spy)
    assert result.status == "not_queried"
    assert "PRIMR_SEC_CONTACT" in result.reason
    assert calls == []


def test_collect_domain_anchored_and_extracts_latest_amended_annuals(monkeypatch) -> None:
    monkeypatch.setenv("PRIMR_SEC_CONTACT", "research@acme.example")
    result = collect_disclosed_figures(
        "Acme Corp", "https://acme.example", http_get=_wikidata_http_get
    )
    assert result.status == "captured"
    assert result.match_basis == "wikidata_p856_p5531"
    assert result.cik == "0000123456"
    assert result.ticker == "ACME"
    assert result.lei == "549300EXAMPLELEI0001"
    revenues = [fig for fig in result.figures if fig.metric == "Revenue"]
    assert [(fig.period, fig.value, fig.form) for fig in revenues] == [
        ("2025-12-31", 101_500_000, "10-K/A"),
        ("2024-12-31", 85_000_000, "10-K"),
        ("2023-12-31", 70_000_000, "10-K"),
    ]
    block = render_disclosed_figures_block(result)
    assert "=== DISCLOSED FIGURES (SEC XBRL) ===" in block
    assert "$101,500,000" in block
    assert "-$4,200,000" in block
    assert "0000123456-26-000042" in block


def test_private_company_rejects_substring_false_positive(monkeypatch) -> None:
    monkeypatch.setenv("PRIMR_SEC_CONTACT", "research@acme.example")

    def _no_wikidata(url: str, **kwargs: Any) -> tuple[int | None, bytes | None, str | None]:
        if url == EDGAR_TICKER_INDEX:
            return _wikidata_http_get(url, **kwargs)
        return 404, b"", url

    # "Acme" must NOT substring-match "Acme Holdings International".
    result = collect_disclosed_figures(
        "Acme Labs", "https://acmelabs.example", http_get=_no_wikidata
    )
    assert result.status == "not_applicable"
    assert result.match_basis == "none"
    assert result.figures == ()


def test_extract_and_format_helpers() -> None:
    figures = extract_disclosed_figures(_synthetic_companyfacts())
    assert len(figures) == 6
    assert format_figure_value(1_250_000, "USD") == "$1,250,000"
    assert format_figure_value(-4_200_000, "USD") == "-$4,200,000"
    assert format_figure_value(12_345_678, "shares") == "12,345,678"


def test_extract_skips_non_finite_values_and_sanitizes_filed() -> None:
    payload = _synthetic_companyfacts()
    usd_rows = payload["facts"]["us-gaap"]["RevenueFromContractWithCustomerExcludingAssessedTax"][
        "units"
    ]["USD"]
    usd_rows.append(
        {
            "start": "2026-01-01",
            "end": "2026-12-31",
            "val": float("nan"),
            "form": "10-K",
            "filed": "2027-02-20",
            "accn": "0000123456-27-000001",
        }
    )
    usd_rows.append(
        {
            "start": "2027-01-01",
            "end": "2027-12-31",
            "val": float("inf"),
            "form": "10-K",
            "filed": "2028-02-20",
            "accn": "0000123456-28-000001",
        }
    )
    usd_rows.append(
        {
            "start": "2022-01-01",
            "end": "2022-12-31",
            "val": 60_000_000,
            "form": "10-K",
            "filed": "2023-02-15|injected\nrow",
            "accn": "0000123456-23-000007",
        }
    )
    figures = extract_disclosed_figures(payload)
    revenues = [fig for fig in figures if fig.metric == "Revenue"]
    assert all(fig.period not in {"2026-12-31", "2027-12-31"} for fig in revenues)

    # Confirm the sanitized filed date when selected as a top annual row.
    payload_sanitized = {
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [
                            {
                                "start": "2022-01-01",
                                "end": "2022-12-31",
                                "val": 60_000_000,
                                "form": "10-K",
                                "filed": "2023-02-15|bad\nrow",
                                "accn": "0000123456-23-000007",
                            }
                        ]
                    }
                }
            }
        }
    }
    sanitized_figures = extract_disclosed_figures(payload_sanitized)
    assert len(sanitized_figures) == 1
    assert "|" not in sanitized_figures[0].filed
    assert "\n" not in sanitized_figures[0].filed
    from primr.data.disclosed_figures import DisclosedFiguresResult

    rendered = render_disclosed_figures_block(
        DisclosedFiguresResult(
            status="captured",
            entity_name="Acme Corp",
            cik="0000123456",
            source_url=f"{EDGAR_COMPANYFACTS_BASE}/CIK0000123456.json",
            figures=sanitized_figures,
        )
    )
    table_row = next(line for line in rendered.splitlines() if line.startswith("| Revenue |"))
    assert table_row.count("|") == 9


def test_prep_bundle_includes_regulatory_figures_without_breaking_integrity(
    monkeypatch, tmp_path
) -> None:
    from primr.data.disclosed_figures import DisclosedFiguresResult

    disclosed = DisclosedFiguresResult(
        status="captured",
        match_basis="wikidata_p856_p5531",
        cik="0000123456",
        entity_name="Acme Corp",
        ticker="ACME",
        lei="549300EXAMPLELEI0001",
        source_url=f"{EDGAR_COMPANYFACTS_BASE}/CIK0000123456.json",
        figures=(
            DisclosedFigure(
                metric="Revenue",
                value=101_500_000,
                unit="USD",
                period="2025-12-31",
                form="10-K/A",
                filed="2026-03-15",
                accession="0000123456-26-000042",
                concept="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax",
            ),
        ),
    )
    monkeypatch.setattr(
        "primr.utils.validators.validate_url_for_request",
        lambda url: (True, url, None),
    )
    monkeypatch.setattr(
        "primr.data.scrape.fetch_web_content",
        lambda **kwargs: {
            "https://acme.example/": "Acme Corp sells enterprise workflow software to legal teams."
        },
    )
    monkeypatch.setattr(
        "primr.skill_pack.evidence.collect_evidence",
        lambda **kwargs: {},
    )
    monkeypatch.setattr(
        "primr.data.disclosed_figures.collect_disclosed_figures",
        lambda *args, **kwargs: disclosed,
    )
    from primr.data.gleif_entity import CorporateStructureResult

    monkeypatch.setattr(
        "primr.data.gleif_entity.collect_corporate_structure",
        lambda *args, **kwargs: CorporateStructureResult(status="not_applicable", reason="test"),
    )

    result = collect_evidence_bundle(
        "Acme Corp",
        "https://acme.example",
        output_root=tmp_path,
        include_recon=False,
        include_hiring=False,
    )
    assert result.status == "completed"
    manifest = json.loads(result.manifest_path.read_text(encoding="utf-8"))
    assert manifest["coverage"]["source_classes"]["regulatory_filings"]["state"] == "captured"
    assert (result.bundle_dir / "disclosed_figures.json").is_file()
    packet = result.host_packet_path.read_text(encoding="utf-8")
    assert "Disclosed figures (SEC XBRL)" in packet
    assert "$101,500,000" in packet

    prepared = load_prepared_evidence(result.bundle_dir)
    assert len(prepared.sources) == 2
    coverage = load_prep_coverage(result.bundle_dir)
    assert coverage.pages_captured == 2
    assert coverage.first_party_pages == 1


def test_fast_run_collection_wires_disclosed_figures_after_relevance(monkeypatch, tmp_path) -> None:
    from types import SimpleNamespace

    from primr.core.fast_run_collection import collect_research_data
    from primr.data.disclosed_figures import DisclosedFiguresResult
    from primr.data.search_utils import SearchOutcome

    source_url = f"{EDGAR_COMPANYFACTS_BASE}/CIK0000123456.json"
    disclosed = DisclosedFiguresResult(
        status="captured",
        match_basis="wikidata_p856_p5531",
        cik="0000123456",
        entity_name="Acme Corp",
        ticker="ACME",
        source_url=source_url,
        figures=(
            DisclosedFigure(
                metric="Revenue",
                value=101_500_000,
                unit="USD",
                period="2025-12-31",
                form="10-K/A",
                filed="2026-03-15",
                accession="0000123456-26-000042",
                concept="us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax",
            ),
        ),
    )
    recorded_state: dict[str, Any] = {}
    monkeypatch.setattr(
        "primr.core.fast_run_collection.fetch_web_content",
        lambda *a, **k: {"https://acme.example/about": "About Acme"},
    )
    monkeypatch.setattr(
        "primr.core.fast_run_collection.summarize_scraped_content",
        lambda *a, **k: "summary",
    )
    monkeypatch.setattr(
        "primr.core.fast_run_collection.generate_external_search_queries",
        lambda *a, **k: ["acme"],
    )
    monkeypatch.setattr(
        "primr.core.fast_run_collection.search_web_with_outcome",
        lambda *a, **k: SearchOutcome(status="empty", results=[], count=0),
    )
    monkeypatch.setattr(
        "primr.core.fast_run_collection._update_run_state",
        lambda _fp, **updates: recorded_state.update(updates),
    )
    monkeypatch.setattr(
        "primr.core.fast_run_collection._build_resilience_event_listener",
        lambda _fp: lambda _ev: None,
    )
    monkeypatch.setattr(
        "primr.pipeline.integration.create_pipeline_executor",
        lambda _fp, event_listener=None: SimpleNamespace(),
    )
    monkeypatch.setattr(
        "primr.core.source_relevance._assess_source_relevance",
        lambda _c, data, folder_path=None: {},
    )
    monkeypatch.setattr(
        "primr.data.disclosed_figures.collect_disclosed_figures",
        lambda *a, **k: disclosed,
    )
    from primr.data.gleif_entity import CorporateStructureResult

    monkeypatch.setattr(
        "primr.data.gleif_entity.collect_corporate_structure",
        lambda *a, **k: CorporateStructureResult(status="not_applicable", reason="test"),
    )

    result = collect_research_data(
        company_name="Acme Corp",
        website="https://acme.example",
        folder_path=str(tmp_path),
        total_phases=5,
    )
    assert source_url in result.source_urls
    assert any("DISCLOSED FIGURES (SEC XBRL)" in part for part in result.external_raw_parts)
    assert (tmp_path / "disclosed_figures.json").is_file()
    assert recorded_state["disclosed_figures"]["status"] == "captured"
    assert recorded_state["disclosed_figures"]["figure_count"] == 1


def test_extended_metrics_and_derived_ratios_and_identity_reuse(monkeypatch) -> None:
    monkeypatch.setenv("PRIMR_SEC_CONTACT", "research@acme.example")
    payload = _synthetic_companyfacts()
    us_gaap = payload["facts"]["us-gaap"]
    us_gaap["GrossProfit"] = {
        "units": {
            "USD": [
                {
                    "start": "2025-01-01",
                    "end": "2025-12-31",
                    "val": 60_900_000,
                    "form": "10-K/A",
                    "filed": "2026-03-15",
                    "accn": "0000123456-26-000042",
                }
            ]
        }
    }
    us_gaap["ResearchAndDevelopmentExpense"] = {
        "units": {
            "USD": [
                {
                    "start": "2025-01-01",
                    "end": "2025-12-31",
                    "val": 15_225_000,
                    "form": "10-K/A",
                    "filed": "2026-03-15",
                    "accn": "0000123456-26-000042",
                }
            ]
        }
    }
    us_gaap["PaymentsToAcquirePropertyPlantAndEquipment"] = {
        "units": {
            "USD": [
                {
                    "start": "2025-01-01",
                    "end": "2025-12-31",
                    "val": 5_000_000,
                    "form": "10-K/A",
                    "filed": "2026-03-15",
                    "accn": "0000123456-26-000042",
                }
            ]
        }
    }
    us_gaap["StockholdersEquity"] = {
        "units": {
            "USD": [
                {
                    "end": "2025-12-31",
                    "val": 90_000_000,
                    "form": "10-K/A",
                    "filed": "2026-03-15",
                    "accn": "0000123456-26-000042",
                }
            ]
        }
    }
    us_gaap["LongTermDebt"] = {
        "units": {
            "USD": [
                {
                    "end": "2025-12-31",
                    "val": 12_000_000,
                    "form": "10-K/A",
                    "filed": "2026-03-15",
                    "accn": "0000123456-26-000042",
                }
            ]
        }
    }

    figures = extract_disclosed_figures(payload)
    metrics_seen = {fig.metric for fig in figures}
    assert {"Gross Profit", "R&D Expense", "Capital Expenditures", "Stockholders Equity"} <= (
        metrics_seen
    )

    ratios = {ratio.name: ratio for ratio in compute_derived_ratios(figures)}
    assert ratios["Revenue YoY Growth"].value_display == "+19.4%"
    assert ratios["Gross Margin"].value_display == "60.0%"
    assert ratios["Operating Margin"].value_display == "-4.1%"
    assert ratios["R&D Intensity"].value_display == "15.0%"
    assert ratios["Net Cash / (Net Debt)"].value_display == "$28,000,000 (net cash)"

    # Zero/negative prior revenue must not emit misleading YoY growth or divide by zero.
    zero_rev = (
        DisclosedFigure("Revenue", 100, "USD", "2025-12-31", "10-K", "2026-01-01", "a", "c"),
        DisclosedFigure("Revenue", 0, "USD", "2024-12-31", "10-K", "2025-01-01", "b", "c"),
    )
    assert compute_derived_ratios(zero_rev) == ()

    # Passing verified_identity avoids duplicate Wikipedia/Wikidata requests.
    calls: list[str] = []

    def _spy(url: str, **kwargs: Any) -> tuple[int | None, bytes | None, str | None]:
        calls.append(url)
        return _wikidata_http_get(url, **kwargs)

    shared = VerifiedCompanyIdentity(
        title="Acme Corp",
        wikidata_id="Q42",
        cik="0000123456",
        lei="549300EXAMPLELEI0001",
        ticker="ACME",
    )
    reused = collect_disclosed_figures(
        "Acme Corp", "https://acme.example", verified_identity=shared, http_get=_spy
    )
    assert reused.status == "captured"
    assert calls == [f"{EDGAR_COMPANYFACTS_BASE}/CIK0000123456.json"]

    from primr.data.disclosed_figures import DisclosedFiguresResult

    res_obj = DisclosedFiguresResult(
        status="captured",
        match_basis="wikidata_p856_p5531",
        cik="0000123456",
        entity_name="Acme Corp",
        ticker="ACME",
        source_url=f"{EDGAR_COMPANYFACTS_BASE}/CIK0000123456.json",
        figures=figures,
    )
    rendered = render_disclosed_figures_block(res_obj)
    assert "Derived ratios (computed deterministically from reported XBRL rows above):" in rendered
    assert "Revenue YoY Growth: +19.4%" in rendered
    assert len(res_obj.to_dict()["derived_ratios"]) == 5
