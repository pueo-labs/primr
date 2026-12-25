"""Hermetic tests for primr.core.host_completion_manifest and render --json/--manifest."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from primr.core.cli_render import run_render
from primr.core.host_completion_manifest import (
    COMPLETION_MANIFEST_SCHEMA,
    COMPLETION_MANIFEST_VERSION,
    build_host_completion_manifest,
    default_completion_manifest_path,
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_verified_prep_bundle(bundle_dir: Path) -> Path:
    bundle_dir.mkdir(parents=True, exist_ok=True)
    body1 = "Acme Corp builds industrial sensors."
    body2 = "Acme Corp opened a European hub in 2026."
    scraped_text = (
        f"# Acme Corp - Scraped Content\n\n"
        f"{'=' * 60}\nURL: https://acme.example/\n{'=' * 60}\n{body1}\n\n"
        f"{'=' * 60}\nURL: https://www.acme.example/news\n{'=' * 60}\n{body2}\n"
    )
    scraped_bytes = scraped_text.encode("utf-8")
    (bundle_dir / "scraped_content.txt").write_bytes(scraped_bytes)

    index_payload = {
        "schema": "primr.evidence-source-index",
        "version": "1.0",
        "sources": [
            {
                "source_id": "S001",
                "url": "https://acme.example/",
                "source_type": "first_party",
                "characters": len(body1),
                "captured_characters": len(body1),
                "captured_text_sha256": _sha256_bytes(body1.encode("utf-8")),
            },
            {
                "source_id": "S002",
                "url": "https://www.acme.example/news",
                "source_type": "first_party",
                "characters": len(body2),
                "captured_characters": len(body2),
                "captured_text_sha256": _sha256_bytes(body2.encode("utf-8")),
            },
            {
                "source_id": "S003",
                "url": "https://jobs.acme.example/role-1",
                "source_type": "hiring",
                "identity": "verified",
                "characters": 0,
            },
        ],
    }
    index_bytes = json.dumps(index_payload, indent=2).encode("utf-8")
    (bundle_dir / "source_index.json").write_bytes(index_bytes)

    manifest_payload = {
        "schema": "primr.host-evidence-bundle",
        "version": "1.0",
        "company_name": "Acme Corp",
        "status": "completed",
        "artifacts": [
            {
                "path": "source_index.json",
                "size_bytes": len(index_bytes),
                "sha256": _sha256_bytes(index_bytes),
            },
            {
                "path": "scraped_content.txt",
                "size_bytes": len(scraped_bytes),
                "sha256": _sha256_bytes(scraped_bytes),
            },
        ],
    }
    (bundle_dir / "prep_manifest.json").write_text(
        json.dumps(manifest_payload, indent=2),
        encoding="utf-8",
    )
    return bundle_dir


def test_build_host_completion_manifest_with_verified_bundle_and_reconciliation(
    tmp_path: Path,
) -> None:
    bundle_dir = _write_verified_prep_bundle(tmp_path / "Acme_Prep")
    report_md = tmp_path / "Acme_Strategic_Overview.md"
    markdown_text = (
        "# Acme Corp Strategic Overview\n\n"
        "## Executive Summary\n\n"
        "Acme manufactures sensors (Confirmed) [cite: 1].\n\n"
        "## Strategic Positioning Hypothesis\n\n"
        "Acme expands into Europe (Reported) [cite: 2], while margin upside stays unverified (Hypothesis).\n\n"
        "## Sources\n\n"
        "[cite: 1] https://www.acme.example\n"
        "[cite: 2] https://acme.example/news/\n"
        "[cite: 3] https://external.example/analyst-note.\n"
    )
    report_md.write_text(markdown_text, encoding="utf-8")
    docx_path = tmp_path / "Acme_Strategic_Overview.docx"
    txt_path = tmp_path / "Acme_Strategic_Overview.txt"
    docx_path.write_bytes(b"fake-docx-bytes")
    txt_path.write_text(markdown_text, encoding="utf-8")

    payload = build_host_completion_manifest(
        source_path=report_md,
        markdown_text=markdown_text,
        docx_path=docx_path,
        txt_path=txt_path,
        evidence_bundle_dir=bundle_dir,
    )

    assert payload["schema"] == COMPLETION_MANIFEST_SCHEMA
    assert payload["version"] == COMPLETION_MANIFEST_VERSION
    assert payload["execution"] == {
        "mode": "primr-render",
        "model_calls_made": 0,
        "incremental_api_cost_usd": 0.0,
        "network_access": False,
    }
    assert payload["artifacts"]["markdown"]["sha256"] == _sha256_bytes(
        markdown_text.encode("utf-8")
    )
    assert payload["artifacts"]["docx"]["size_bytes"] == len(b"fake-docx-bytes")
    assert payload["artifacts"]["txt"]["sha256"] == _sha256_bytes(txt_path.read_bytes())

    metrics = payload["report_metrics"]
    assert metrics["sections"] == [
        "Executive Summary",
        "Strategic Positioning Hypothesis",
        "Sources",
    ]
    assert metrics["confidence_labels"]["confirmed"] >= 1
    assert metrics["artifact_discipline"]["discipline_only"] is True
    assert isinstance(metrics["artifact_discipline"]["score"], float)

    eb = payload["evidence_bundle"]
    assert eb["company_name"] == "Acme Corp"
    assert eb["status"] == "completed"
    assert eb["collection_coverage"] == {
        "pages_captured": 2,
        "first_party_pages": 2,
        "hiring_postings": 1,
        "usable": True,
    }
    reconciliation = eb["citation_reconciliation"]
    assert reconciliation["cited_url_count"] == 3
    assert reconciliation["bundle_matched_url_count"] == 2
    assert reconciliation["unmatched_url_count"] == 1
    assert reconciliation["unmatched_urls"] == ["https://external.example/analyst-note"]


def test_render_with_evidence_bundle_writes_manifest_and_json_stdout(
    tmp_path: Path, capsys
) -> None:
    bundle_dir = _write_verified_prep_bundle(tmp_path / "Acme_Prep")
    report_md = tmp_path / "Acme_Strategic_Overview.md"
    report_md.write_text(
        "# Acme Corp\n\n## Executive Summary\n\nSummary (Confirmed) [cite: 1].\n\n"
        "## Sources\n\n[cite: 1] https://acme.example/\n",
        encoding="utf-8",
    )

    rc = run_render(["render", str(report_md), "--evidence-bundle", str(bundle_dir), "--json"])
    assert rc == 0
    captured = capsys.readouterr()
    parsed = json.loads(captured.out)
    assert parsed["schema_version"] == "primr.render.v1"
    assert parsed["operation"] == "render"
    assert parsed["ok"] is True

    manifest_path = default_completion_manifest_path(tmp_path, report_md.stem)
    assert Path(parsed["manifest_path"]) == manifest_path
    assert manifest_path.is_file()
    on_disk = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert on_disk["evidence_bundle"]["citation_reconciliation"]["bundle_matched_url_count"] == 1
    assert on_disk["artifacts"]["docx"]["size_bytes"] > 0


def test_render_standalone_no_manifest_by_default_and_explicit_manifest_flag(
    tmp_path: Path,
) -> None:
    report_md = tmp_path / "Standalone.md"
    report_md.write_text(
        "# Standalone\n\n## Executive Summary\n\nBody.\n",
        encoding="utf-8",
    )

    assert run_render(["render", str(report_md), "--no-txt"]) == 0
    manifest_path = default_completion_manifest_path(tmp_path, report_md.stem)
    assert not manifest_path.exists()

    assert run_render(["render", str(report_md), "--no-txt", "--manifest"]) == 0
    assert manifest_path.is_file()
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert payload["artifacts"]["txt"] is None
    assert payload["evidence_bundle"] is None


def test_render_no_manifest_flag_with_bundle_and_json_error_contract(
    tmp_path: Path, capsys
) -> None:
    bundle_dir = _write_verified_prep_bundle(tmp_path / "Acme_Prep")
    report_md = tmp_path / "Acme.md"
    report_md.write_text("# Acme\n\n## Executive Summary\n\nBody.\n", encoding="utf-8")

    rc = run_render(
        [
            "render",
            str(report_md),
            "--evidence-bundle",
            str(bundle_dir),
            "--no-manifest",
            "--json",
        ]
    )
    assert rc == 0
    out_ok = json.loads(capsys.readouterr().out)
    assert out_ok["ok"] is True
    assert out_ok["manifest_path"] is None
    assert not default_completion_manifest_path(tmp_path, report_md.stem).exists()

    # Tamper source_index.json so bundle verification fails cleanly with --json
    (bundle_dir / "source_index.json").write_text("{}", encoding="utf-8")
    rc_err = run_render(["render", str(report_md), "--evidence-bundle", str(bundle_dir), "--json"])
    assert rc_err == 1
    out_err = json.loads(capsys.readouterr().out)
    assert out_err["error"] is True
    assert out_err["operation"] == "render"
    assert out_err["error_type"] == "invalid_evidence_bundle"
