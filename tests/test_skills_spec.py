"""Validation tests for host-neutral skills frontmatter, agent instructions, and bake-off catalog."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import yaml

from primr.config.models import PrimrModels

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILLS_DIR = REPO_ROOT / "skills"
ALLOWED_AGENT_SKILL_FIELDS = frozenset(
    {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
)

EXPECTED_SKILLS: dict[str, dict[str, str]] = {
    "company-research": {
        "tools": "estimate_run research_company check_jobs wait_for_status_change",
        "resources": "primr://research/modes",
    },
    "hypothesis-tracking": {
        "tools": "get_hypotheses save_hypothesis",
        "resources": "primr://context",
    },
    "qa-iteration": {
        "tools": "run_qa generate_strategy",
        "resources": "primr://output/latest primr://strategies/available",
    },
    "scrape-strategy": {
        "tools": "estimate_run check_jobs",
        "resources": "primr://research/modes primr://research/status",
    },
}


def _parse_frontmatter(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), f"{path} must start with YAML frontmatter"
    _, rest = text.split("---\n", 1)
    frontmatter_raw, _ = rest.split("\n---", 1)
    parsed = yaml.safe_load(frontmatter_raw)
    assert isinstance(parsed, dict)
    return parsed


def test_repo_skills_conform_to_agent_skills_frontmatter_spec() -> None:
    discovered = sorted(p.parent.name for p in SKILLS_DIR.glob("*/SKILL.md"))
    assert discovered == sorted(EXPECTED_SKILLS)

    for skill_name, expected in EXPECTED_SKILLS.items():
        skill_path = SKILLS_DIR / skill_name / "SKILL.md"
        fm = _parse_frontmatter(skill_path)
        unexpected = set(fm) - ALLOWED_AGENT_SKILL_FIELDS
        assert not unexpected, f"{skill_path} has non-spec top-level keys: {sorted(unexpected)}"
        assert fm["name"] == skill_name
        assert isinstance(fm["description"], str) and fm["description"].strip()

        metadata = fm.get("metadata")
        assert isinstance(metadata, dict) and metadata, f"{skill_path} missing metadata block"
        for key, value in metadata.items():
            assert isinstance(key, str)
            assert isinstance(value, str), f"{skill_path} metadata.{key} must be a string"

        assert metadata.get("mcp-server") == "primr"
        assert metadata.get("version")
        for token in expected["tools"].split():
            assert token in metadata.get("tools", "")
        for token in expected["resources"].split():
            assert token in metadata.get("resources", "")


def test_skills_readme_documents_metadata_convention() -> None:
    readme = (SKILLS_DIR / "README.md").read_text(encoding="utf-8")
    assert "`metadata`" in readme
    assert "Agent Skills specification" in readme


def test_agent_instructions_adopt_baseline_v1_and_stay_concise() -> None:
    claude_md = (REPO_ROOT / "CLAUDE.md").read_text(encoding="utf-8").strip()
    assert claude_md == "@AGENTS.md"

    agents_path = REPO_ROOT / "AGENTS.md"
    agents_text = agents_path.read_text(encoding="utf-8")
    lines = agents_text.splitlines()
    assert len(agents_text.encode("utf-8")) < 32 * 1024
    assert len(lines) <= 200
    assert (
        "<!-- agent-baseline v1. Shared across repositories. Edit the canonical copy, not this block. -->"
        in agents_text
    )
    assert "<!-- end agent-baseline v1 -->" in agents_text
    assert "\u2014" not in agents_text
    assert "\u2013" not in agents_text


def test_provider_bakeoff_matrix_resolves_against_current_catalog() -> None:
    bakeoff_path = REPO_ROOT / "scripts" / "eval" / "provider_bakeoff.py"
    spec = importlib.util.spec_from_file_location("provider_bakeoff", bakeoff_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(spec.name, None)

    model_ids = [model_id for _, _, model_id in module.MATRIX]
    assert "gemini-4-hydrogen" in model_ids
    assert "gemini-3.8-flash" in model_ids

    all_entries = [*module.MATRIX, *module.OPENROUTER_MATRIX, module.FABLE]
    for label, _provider, model_id in all_entries:
        price = PrimrModels.get_price(model_id)
        assert price is not None, f"{label} ({model_id}) failed catalog lookup"
