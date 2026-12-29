"""Offline tests for the optional synthetic skill-pack external audit seam (#458)."""

from __future__ import annotations

import json
import sys
import textwrap
from pathlib import Path

import pytest

from primr.skill_pack.external_audit import (
    AUTHORITATIVE_VALIDATOR,
    build_scrubbed_scanner_env,
    collect_pack_artifact_digests,
    run_offline_external_audit,
)
from primr.skill_pack.schema import IssueSeverity, Skill
from primr.skill_pack.validator import validate_skill
from tests.skill_pack.test_validator import GOOD_BODY


def _write_synthetic_pack(pack_dir: Path) -> Skill:
    """Create a synthetic, validator-clean skill pack on disk with zero model calls."""
    skill = Skill(
        name="triaging-onboarding-intake",
        display_name="Triaging Onboarding Intake",
        description=(
            "Use when the user asks to review onboarding intake readiness, "
            "identify launch blockers, or draft a structured checklist for ExampleCo."
        ),
        body=GOOD_BODY,
    )

    skill_dir = pack_dir / "skills" / skill.name
    skill_dir.mkdir(parents=True, exist_ok=True)
    skill_md = f'---\nname: {skill.name}\ndescription: "{skill.description}"\n---\n\n{skill.body}\n'
    (skill_dir / "SKILL.md").write_text(skill_md, encoding="utf-8")
    (pack_dir / "manifest.json").write_text(
        json.dumps({"company": "ExampleCo", "synthetic": True}, indent=2) + "\n",
        encoding="utf-8",
    )
    return skill


def test_build_scrubbed_scanner_env_strips_secrets() -> None:
    raw_env = {
        "PATH": "/usr/bin",
        "TEMP": "/tmp",
        "XAI_API_KEY": "xai-secret-value",
        "GEMINI_API_KEY": "gemini-secret-value",
        "OPENROUTER_API_KEY": "or-secret-value",
        "OPENAI_API_KEY": "sk-secret-value",
        "ANTHROPIC_API_KEY": "ant-secret-value",
        "AWS_SECRET_ACCESS_KEY": "aws-secret-value",
        "GITHUB_TOKEN": "ghp-secret-value",
    }

    scrubbed = build_scrubbed_scanner_env(raw_env)

    assert scrubbed["PATH"] == "/usr/bin"
    assert scrubbed["TEMP"] == "/tmp"
    assert scrubbed["NO_COLOR"] == "1"
    for forbidden in (
        "XAI_API_KEY",
        "GEMINI_API_KEY",
        "OPENROUTER_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "AWS_SECRET_ACCESS_KEY",
        "GITHUB_TOKEN",
    ):
        assert forbidden not in scrubbed


def test_missing_optional_scanner_records_digests_without_blocking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack_dir = tmp_path / "synthetic_pack"
    skill = _write_synthetic_pack(pack_dir)
    issues = validate_skill(skill, role_name="operations-manager")
    hard_issues = [i for i in issues if i.severity == IssueSeverity.HARD]
    assert hard_issues == []

    monkeypatch.setattr("primr.skill_pack.external_audit.shutil.which", lambda _name: None)
    report = run_offline_external_audit(pack_dir, scanner_name="skillspector")

    assert report.status == "unavailable"
    assert report.scanner_name == "skillspector"
    assert report.scanner_version is None
    assert report.authoritative is False
    assert report.blocks_shipping is False
    assert report.authoritative_validator == AUTHORITATIVE_VALIDATOR
    assert report.credentials_transmitted is False
    assert report.coverage.files_total == 2
    assert report.coverage.skill_markdown_files == 1
    assert len(report.bundle_sha256) == 64
    assert report.to_dict()["bundle_sha256"] == report.bundle_sha256


def test_stub_offline_scanner_records_version_findings_and_never_receives_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack_dir = tmp_path / "synthetic_pack"
    skill = _write_synthetic_pack(pack_dir)
    issues = validate_skill(skill, role_name="operations-manager")
    assert not [i for i in issues if i.severity == IssueSeverity.HARD]

    monkeypatch.setenv("XAI_API_KEY", "xai-must-not-leak")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-must-not-leak")
    monkeypatch.setenv("OPENROUTER_API_KEY", "openrouter-must-not-leak")

    stub_script = tmp_path / "fake_skillspector.py"
    stub_script.write_text(
        textwrap.dedent(
            """\
            import json
            import os
            import sys

            if "--version" in sys.argv:
                print("skillspector 2.14.0-synthetic")
                raise SystemExit(0)

            leaked = [
                k for k in ("XAI_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY")
                if k in os.environ
            ]
            if leaked:
                print(json.dumps({"findings": [{"rule_id": "LEAK", "severity": "critical", "message": ",".join(leaked)}]}))
                raise SystemExit(2)

            print(json.dumps({
                "findings": [
                    {
                        "rule_id": "ADV-001",
                        "severity": "medium",
                        "message": "Advisory note on synthetic skill",
                        "path": "skills/triaging-onboarding-intake/SKILL.md",
                    }
                ]
            }))
            raise SystemExit(1)
            """
        ),
        encoding="utf-8",
    )

    report = run_offline_external_audit(
        pack_dir,
        scanner_cmd=[sys.executable, str(stub_script)],
        scanner_name="skillspector",
    )

    assert report.status == "completed_with_findings"
    assert report.scanner_version == "skillspector 2.14.0-synthetic"
    assert report.authoritative is False
    assert report.blocks_shipping is False
    assert report.credentials_transmitted is False
    assert len(report.findings) == 1
    assert report.findings[0].rule_id == "ADV-001"
    assert report.findings[0].severity == "medium"
    assert report.findings[0].path == "skills/triaging-onboarding-intake/SKILL.md"
    assert "ADV-001" in json.dumps(report.to_dict())


def test_scanner_error_is_non_blocking_and_preserves_authoritative_boundary(tmp_path: Path) -> None:
    pack_dir = tmp_path / "synthetic_pack"
    _write_synthetic_pack(pack_dir)

    report = run_offline_external_audit(
        pack_dir,
        scanner_cmd=[sys.executable, "-c", "import sys; sys.exit(2)"],
        scanner_name="skillspector",
    )

    assert report.status == "error"
    assert report.findings == ()
    assert report.authoritative is False
    assert report.blocks_shipping is False


def test_collect_pack_artifact_digests_rejects_missing_or_symlink_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(ValueError, match="does not exist"):
        collect_pack_artifact_digests(tmp_path / "missing")

    pack_dir = tmp_path / "synthetic_pack"
    _write_synthetic_pack(pack_dir)
    monkeypatch.setattr(
        "primr.skill_pack.external_audit.path_contains_link_or_reparse_point",
        lambda _p: True,
    )
    with pytest.raises(ValueError, match="Refusing symlinked"):
        collect_pack_artifact_digests(pack_dir)
