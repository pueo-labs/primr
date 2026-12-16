"""Regression tests for Wave 3 roadmap foundations (zero billable spend).

Covers:
1. Governed run history: profile staleness, safe deletion, `primr memory clear`,
   and opt-in automatic `record_run` on completed research runs.
2. Skill-pack strategy intake (`--strategy-report`, sibling strategy discovery)
   and deterministic `--opportunity-links` wiring.
3. Deterministic first-party leadership extraction from local working folders
   wired into `--execs` report finalization.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

from primr.agentic.company_profiles import CompanyProfileStore
from primr.agentic.memory import ResearchMemory
from primr.agentic.models import ConfidenceLevel, Hypothesis
from primr.core.cli import main as cli_main
from primr.core.cli import parse_args
from primr.core.cli_research_result import finalize_research_command
from primr.data.leadership_extraction import extract_first_party_leadership_sources
from primr.data.leadership_identity import StopReason
from primr.skill_pack.cli import _estimate, run_skills_cli
from primr.skill_pack.config import SkillPackConfig
from primr.skill_pack.discovery import (
    attach_strategy_report_evidence,
    load_full_evidence,
)
from primr.skill_pack.opportunity_link import load_opportunity_needs
from primr.skill_pack.pipeline import run_skill_pack_pipeline
from primr.skill_pack.schema import (
    BundledFile,
    IndustryClassification,
    Role,
    RoleEvidence,
    RolePlan,
    RoleProvenance,
    Skill,
    ValidationReport,
)
from primr.skill_pack.verifier_asset import (
    VERIFY_ARTIFACT_INVOCATION,
    VERIFY_ARTIFACT_SCRIPT,
    VERIFY_ARTIFACT_SCRIPT_PATH,
)

# =============================================================================
# 1. Governed Run History (v1.46+)
# =============================================================================


def test_company_profile_staleness_and_safe_deletion(tmp_path: Path) -> None:
    store = CompanyProfileStore(root_path=tmp_path)
    profile = store.track("Acme Corp", "https://acme.example")
    assert profile.freshness_status == "unrun"
    assert profile.staleness_status() == "unrun"
    assert not profile.is_stale()

    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    fresh_ts = (now - timedelta(days=5)).isoformat()
    stale_ts = (now - timedelta(days=45)).isoformat()

    fresh = store.record_run("Acme Corp", "run-fresh", recorded_at=fresh_ts)
    assert fresh.freshness_status == "tracked"
    assert fresh.staleness_status(now=now) == "fresh"
    assert not fresh.is_stale(now=now)

    stale = store.record_run("Acme Corp", "run-stale", recorded_at=stale_ts)
    assert stale.freshness_status == "tracked"
    assert stale.staleness_status(now=now) == "stale"
    assert stale.is_stale(now=now)

    unknown = store.record_run("Acme Corp", "run-bad-ts", recorded_at="not-a-timestamp")
    assert unknown.staleness_status(now=now) == "unknown"

    assert store.delete_profile("Acme Corp") is True
    assert store.get_profile("Acme Corp") is None
    assert store.delete_profile("Acme Corp") is False

    store.track("Alpha Co", "https://alpha.example")
    store.track("Beta Co", "https://beta.example")
    assert store.clear_all() == 2
    assert store.list_profiles() == []


def test_research_memory_clear_all_removes_regular_files(tmp_path: Path) -> None:
    memory = ResearchMemory(storage_path=tmp_path)
    memory.save_hypotheses(
        "Acme Corp",
        [Hypothesis(id="h1", claim="Uses hybrid cloud", confidence=ConfidenceLevel.UNTESTED)],
    )
    memory.save_hypotheses(
        "ExampleCo",
        [Hypothesis(id="h2", claim="Expands APAC sales", confidence=ConfidenceLevel.VALIDATED)],
    )
    assert len(memory.list_companies()) == 2
    removed = memory.clear_all()
    assert removed == 2
    assert memory.list_companies() == []
    assert memory.get_hypotheses("Acme Corp") == []


def test_cli_memory_clear_requires_yes_non_interactively_and_clears_both_stores(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PRIMR_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr("primr.core.cli_memory.can_prompt_for_input", lambda: False)

    memory = ResearchMemory()
    memory.save_hypotheses(
        "Acme Corp",
        [Hypothesis(id="h1", claim="Migrating ERP", confidence=ConfidenceLevel.UNTESTED)],
    )
    store = CompanyProfileStore()
    store.track("Acme Corp", "https://acme.example")
    store.track("Beta Corp", "https://beta.example")

    # Non-interactive refusal without --yes
    rc_refused = cli_main(["memory", "clear", "Acme Corp"])
    assert rc_refused == 1
    assert store.get_profile("Acme Corp") is not None
    assert len(ResearchMemory().get_hypotheses("Acme Corp")) == 1

    # Single-company clear with --yes removes both memory and tracked profile
    rc_one = cli_main(["memory", "clear", "Acme Corp", "--yes"])
    assert rc_one == 0
    assert store.get_profile("Acme Corp") is None
    assert ResearchMemory().get_hypotheses("Acme Corp") == []
    assert store.get_profile("Beta Corp") is not None

    # Clear all with --yes removes remaining profile
    rc_all = cli_main(["memory", "clear", "--all", "--yes"])
    assert rc_all == 0
    assert store.list_profiles() == []

    # `primr memory list` rewrites cleanly
    parsed_list = parse_args(["memory", "list"])
    assert parsed_list.memory_list is True


def test_finalize_research_command_records_run_only_for_tracked_companies(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PRIMR_DATA_DIR", str(tmp_path / "data"))
    working = tmp_path / "working_run_001"
    working.mkdir()
    state_file = working / "_run_state.json"
    state_file.write_text(
        json.dumps(
            {
                "strategy_status": "not_requested",
                "strategy_expected_targets": [],
                "strategy_completed_targets": [],
                "strategy_failed_targets": [],
                "strategy_skipped_targets": [],
                "vendor_refresh_status": "not_requested",
                "vendor_refresh_expected": [],
                "vendor_refresh_started": [],
                "vendor_refresh_completed": [],
                "vendor_refresh_failed": [],
                "vendor_refresh_skipped": [],
            }
        ),
        encoding="utf-8",
    )
    report = tmp_path / "Acme_Corp_Strategic_Overview.md"
    report.write_text("# Acme Corp\n", encoding="utf-8")
    docx = report.with_suffix(".docx")
    docx.write_bytes(b"placeholder-docx")

    # Untracked company: must NOT auto-create a profile (opt-in privacy invariant)
    rc = finalize_research_command(
        result_path=str(report),
        run_context={"working_folder": str(working)},
        company_name="Acme Corp",
        website="https://acme.example",
        mode="full",
        json_output=True,
        open_after=False,
        open_result=lambda _p: None,
    )
    assert rc == 0
    store = CompanyProfileStore()
    assert store.get_profile("Acme Corp") is None

    # Tracked company: records a body-free run pointer automatically
    store.track("Acme Corp", "https://acme.example")
    rc2 = finalize_research_command(
        result_path=str(report),
        run_context={"working_folder": str(working)},
        company_name="Acme Corp",
        website="https://acme.example",
        mode="full",
        json_output=True,
        open_after=False,
        open_result=lambda _p: None,
    )
    assert rc2 == 0
    updated = store.get_profile("Acme Corp")
    assert updated is not None
    assert updated.last_run_at is not None
    assert len(updated.run_pointers) == 1
    pointer = updated.run_pointers[0]
    assert pointer.run_id == "working_run_001"
    assert pointer.status == "completed"
    assert str(report) in pointer.artifacts
    assert str(docx) in pointer.artifacts
    assert pointer.manifest_path == str(state_file.resolve())


# =============================================================================
# 2. Skill-Pack Strategy Intake & Opportunity Linkage (v1.42 / #302)
# =============================================================================


def test_skill_pack_discovery_merges_sibling_strategy_context(tmp_path: Path) -> None:
    (tmp_path / "ExampleCo_Strategic_Overview_12-15-2026.md").write_text(
        "# Strategic Overview\n\nCore manufacturing footprint across North America.\n",
        encoding="utf-8",
    )
    (tmp_path / "ExampleCo_AI_Strategy_AZURE_12-15-2026.md").write_text(
        "# AI Strategy\n\nPriority 1: Automated invoice exception triage.\n",
        encoding="utf-8",
    )

    _, _, research = load_full_evidence(tmp_path)
    assert "Core manufacturing footprint" in research
    assert "## Strategy Context" in research
    assert "Automated invoice exception triage" in research


def test_attach_strategy_report_evidence_and_dry_run_zero_delta(tmp_path: Path) -> None:
    strategy_file = tmp_path / "Acme_Cloud_Migration_Strategy.md"
    strategy_file.write_text("# Cloud Migration\n\nMove legacy ERP workloads.\n", encoding="utf-8")
    links_file = tmp_path / "opportunities.json"
    links_file.write_text(
        json.dumps(
            {
                "opportunities": [
                    {
                        "opportunity_id": "opp-1",
                        "workflow": "Invoice triage",
                        "intervention_class": "reusable skill",
                        "intervention_name": "Invoice exception review skill",
                        "skill_names": ["triage-invoice-exceptions"],
                        "basis": "strategy_card",
                        "evidence_note": "Backed by AI Strategy opportunity card 1.",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )

    written = attach_strategy_report_evidence(
        working_dir=tmp_path / "work",
        strategy_report_path=str(strategy_file),
        company_name="Acme Corp",
    )
    assert written.is_file()
    _, _, research = load_full_evidence(tmp_path / "work")
    assert "Move legacy ERP workloads" in research

    base_cost, _ = _estimate(SkillPackConfig(), will_collect_evidence=False)
    linked_cost, _ = _estimate(
        SkillPackConfig(
            strategy_report_path=str(strategy_file),
            opportunity_links_path=str(links_file),
        ),
        will_collect_evidence=False,
    )
    assert linked_cost == base_cost

    rc = run_skills_cli(
        [
            "skills",
            "Acme Corp",
            "--strategy-report",
            str(strategy_file),
            "--opportunity-links",
            str(links_file),
            "--dry-run",
        ]
    )
    assert rc == 0


def test_load_opportunity_needs_rejects_savings_figures_and_bad_payloads(tmp_path: Path) -> None:
    bad_figures = tmp_path / "bad.json"
    bad_figures.write_text(
        json.dumps(
            [
                {
                    "opportunity_id": "opp-1",
                    "workflow": "Billing",
                    "intervention_class": "reusable skill",
                    "intervention_name": "Save $500k",
                    "skill_names": ["review-invoices"],
                    "basis": "strategy_card",
                    "evidence_note": "Cuts costs by 20 percent.",
                }
            ]
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="savings figure"):
        load_opportunity_needs(bad_figures)


def test_pipeline_wires_opportunity_links_and_preserves_refusals(tmp_path: Path) -> None:
    working_dir = tmp_path / "work"
    working_dir.mkdir()
    (working_dir / "report.md").write_text("# ExampleCo Overview\n", encoding="utf-8")

    links_file = tmp_path / "opportunities.json"
    links_file.write_text(
        json.dumps(
            {
                "opportunities": [
                    {
                        "opportunity_id": "opp-invoice",
                        "workflow": "AP invoice exception handling",
                        "intervention_class": "reusable skill",
                        "intervention_name": "Invoice exception triage skill",
                        "skill_names": ["triage-invoice-exceptions"],
                        "basis": "strategy_card",
                        "evidence_note": "Matches Priority 1 on the AI Strategy card.",
                    },
                    {
                        "opportunity_id": "opp-weak",
                        "workflow": "Generic HR inquiry",
                        "intervention_class": "reusable skill",
                        "intervention_name": "HR FAQ helper",
                        "skill_names": ["triage-invoice-exceptions"],
                        "basis": "hiring_ad",
                        "evidence_note": "Only inferred from a single job ad.",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    role = Role(
        name="finance-analyst",
        display_name="Finance Analyst",
        confidence="Confirmed",
        summary="Handles AP invoice review.",
        evidence=RoleEvidence(
            sources=["hiring:Finance Analyst"],
            dns_signals=[],
            posting_count=2,
            provenance=RoleProvenance.POSTING,
        ),
    )
    plan = RolePlan(
        observed=[role],
        plausible=[],
        gap_flagged=[],
        final_roster=[role],
        industry=IndustryClassification(
            business_model="B2B",
            industry_vertical="Industrial",
            company_stage="Growth",
            employee_estimate="200-500",
            confidence="Confirmed",
            source="research",
        ),
        evidence_summary={"hiring_chars": 100},
        plan_json_path=str(working_dir / "role_plan.json"),
    )

    def _fake_author_all_roles(**kwargs):
        for authored_role in kwargs["roles"]:
            authored_role.skills = [
                Skill(
                    name="triage-invoice-exceptions",
                    display_name="Triage invoice exceptions",
                    description=(
                        "Use when the user asks to triage, review, or resolve an "
                        "accounts-payable invoice exception after a vendor mismatch."
                    ),
                    body=(
                        "## What This Skill Does\n\n"
                        "ExampleCo finance analysts review vendor mismatches on "
                        "accounts-payable invoices before payment leaves the company.\n\n"
                        "Required inputs:\n"
                        "- Invoice id, vendor name, mismatch reason, and the business owner.\n\n"
                        "Produces:\n"
                        "- A triage note, a hold-or-pay recommendation, and a human checkpoint.\n\n"
                        "## Workflow\n\n"
                        "1. Confirm the invoice, vendor, and mismatch reason.\n"
                        "2. Compare the invoice to the purchase order already on file.\n"
                        "3. Write the hold-or-pay recommendation with the named evidence.\n"
                        "4. Pause for the finance owner before any payment is released.\n\n"
                        "Scope guardrail: This skill prepares the triage note. It does not "
                        "release payment or change vendor master data.\n"
                        "Human checkpoint: Pause before payment when the mismatch is unresolved.\n"
                    ),
                ),
                Skill(
                    name="validating-invoice-exceptions",
                    display_name="Validate invoice exception notes",
                    description=(
                        "Use when the user asks to validate or review an invoice "
                        "exception triage note before it is handed to finance."
                    ),
                    body=(
                        "## What This Skill Does\n\n"
                        "Check that an invoice exception note names the invoice and vendor.\n\n"
                        "## Workflow\n\n"
                        "1. Confirm the note names the invoice and the mismatch.\n\n"
                        f"{VERIFY_ARTIFACT_INVOCATION}\n\n"
                        "## Output Format\n\n"
                        "| field | value |\n|---|---|\n| ok | yes |\n"
                    ),
                    bundled_files=[
                        BundledFile(
                            relpath=VERIFY_ARTIFACT_SCRIPT_PATH,
                            content=VERIFY_ARTIFACT_SCRIPT,
                        )
                    ],
                ),
            ]

    config = SkillPackConfig(
        roles_count=1,
        skills_per_role=1,
        max_refine_iterations=0,
        run_pack_coherence_pass=False,
        opportunity_links_path=str(links_file),
    )

    with (
        patch("primr.skill_pack.pipeline.plan_roles", return_value=plan),
        patch("primr.skill_pack.pipeline.author_all_roles", side_effect=_fake_author_all_roles),
        patch("primr.skill_pack.pipeline.validate_pack", return_value=ValidationReport(issues=[])),
    ):
        pack, artifacts = run_skill_pack_pipeline(
            company_name="ExampleCo",
            company_url="https://acme.example",
            working_dir=working_dir,
            config=config,
            output_dir=tmp_path / "out",
        )

    assert pack.plan is not None
    assert len(pack.plan.opportunity_links) == 1
    assert pack.plan.opportunity_links[0].opportunity_id == "opp-invoice"
    assert pack.plan.opportunity_links[0].skill_name == "triage-invoice-exceptions"
    assert len(pack.plan.opportunity_refusals) == 1
    assert pack.plan.opportunity_refusals[0].opportunity_id == "opp-weak"
    assert pack.plan.opportunity_refusals[0].reason == "hiring_ad"

    saved_plan = json.loads((working_dir / "role_plan.json").read_text(encoding="utf-8"))
    assert len(saved_plan["opportunity_links"]) == 1
    assert len(saved_plan["opportunity_refusals"]) == 1

    assert artifacts.report_md_path is not None
    pack_report = Path(artifacts.report_md_path).read_text(encoding="utf-8")
    assert "triage-invoice-exceptions" in pack_report
    assert "opp-invoice" in pack_report
    assert "Refused opp-weak: hiring_ad" in pack_report


# =============================================================================
# 3. Deterministic First-Party Leadership Extraction (#301 --execs)
# =============================================================================


def test_extract_first_party_leadership_from_jsonld_and_leadership_pages(tmp_path: Path) -> None:
    raw_dir = tmp_path / "_raw_scrapes"
    raw_dir.mkdir()

    # First-party /leadership page with clean heading + title and inline lines
    (raw_dir / "page_leadership_abcd1234.txt").write_text(
        "URL: https://acme.example/leadership\n"
        "Tier: requests\n" + "-" * 60 + "\n\n"
        "# Our Leadership Team\n\n"
        "## Ada Lovelace\n"
        "Chief Executive Officer\n"
        "https://profiles.example/ada-lovelace\n\n"
        "Grace Hopper | Chief Technology Officer\n\n"
        "Contact Us\n"
        "Chief Executive Officer announced a new quarterly expansion plan today.\n",
        encoding="utf-8",
    )

    # First-party homepage with JSON-LD Organization founder + unsafe sameAs filtered
    jsonld = json.dumps(
        {
            "@context": "https://schema.org",
            "@type": "Organization",
            "name": "ExampleCo",
            "founder": {
                "@type": "Person",
                "name": "Katherine Johnson",
                "jobTitle": "Co-Founder and Chief Scientist",
                "sameAs": [
                    "https://profiles.example/katherine",
                    "http://127.0.0.1/private",
                ],
            },
        }
    )
    (raw_dir / "homepage.txt").write_text(
        "URL: https://acme.example/\n"
        "Tier: requests\n"
        + "-" * 60
        + f'\n\n<script type="application/ld+json">{jsonld}</script>\n',
        encoding="utf-8",
    )

    # External scrape file and off-domain URL must be completely ignored
    (raw_dir / "ext_001_news.txt").write_text(
        "URL: https://news.other.example/leadership\n"
        + "-" * 60
        + "\n\nMallory Faker | Chief Executive Officer\n",
        encoding="utf-8",
    )
    (raw_dir / "page_offdomain_11111111.txt").write_text(
        "URL: https://impostor.example/leadership\n"
        + "-" * 60
        + "\n\nEve Impostor | Chief Financial Officer\n",
        encoding="utf-8",
    )

    sources = extract_first_party_leadership_sources(
        tmp_path,
        company_name="ExampleCo",
        website="https://acme.example",
    )
    by_name = {item.subject_name: item for item in sources}
    assert set(by_name) == {"Ada Lovelace", "Grace Hopper", "Katherine Johnson"}
    assert by_name["Ada Lovelace"].role == "Chief Executive Officer"
    assert by_name["Ada Lovelace"].profile_urls == ("https://profiles.example/ada-lovelace",)
    assert by_name["Grace Hopper"].role == "Chief Technology Officer"
    assert by_name["Katherine Johnson"].profile_urls == ("https://profiles.example/katherine",)
    assert all(item.company_linked and not item.self_asserted for item in sources)


def test_finalize_research_with_execs_populates_brief_from_local_working_folder(
    tmp_path: Path,
) -> None:
    working = tmp_path / "working"
    working.mkdir()
    (working / "scraped_content.txt").write_text(
        "# ExampleCo - Scraped Content\n\n"
        + "=" * 60
        + "\nURL: https://acme.example/about/leadership\n"
        + "=" * 60
        + "\nAda Lovelace - Chief Executive Officer\n"
        + "Grace Hopper, Chief Financial Officer\n",
        encoding="utf-8",
    )
    report = tmp_path / "ExampleCo_Strategic_Overview.md"
    original = "# ExampleCo\n\nPrimary strategic overview.\n"
    report.write_text(original, encoding="utf-8")

    finalize_research_command(
        result_path=str(report),
        run_context={"leadership": "requested", "working_folder": str(working)},
        company_name="ExampleCo",
        website="https://acme.example",
        mode="full",
        json_output=True,
        open_after=False,
        open_result=lambda _p: None,
    )

    # Overview untouched
    assert report.read_text(encoding="utf-8") == original
    brief_md = tmp_path / "ExampleCo_leadership_context.md"
    brief_docx = tmp_path / "ExampleCo_leadership_context.docx"
    assert brief_md.is_file()
    assert brief_docx.is_file()
    text = brief_md.read_text(encoding="utf-8")
    assert StopReason.COVERAGE_ADEQUATE.value in text
    assert "- Ada Lovelace, Chief Executive Officer. Basis: first-party profile link." in text
    assert "- Grace Hopper, Chief Financial Officer." in text
    assert "did not supply structured leadership sources" not in text
