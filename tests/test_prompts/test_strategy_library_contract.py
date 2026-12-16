"""Contract tests across Primr's complete YAML strategy library and Primr Zero briefs."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from primr.core.deep_budget import _DEEP_RESEARCH_STRATEGIES
from primr.core.host_briefs import render_strategy_briefs, render_strategy_library_briefs
from primr.core.strategy_estimate import GENERIC_STRATEGY_IDS
from primr.mcp_server.strategy_catalog import GENERIC_STRATEGY_YAMLS, get_strategy_catalog
from primr.mcp_server.tool_catalog import build_base_tools
from primr.mcp_server.types import StrategyType
from primr.prompts.composer import PromptComposer, PromptContext

PROMPTS_DIR = Path(__file__).parents[2] / "src" / "primr" / "prompts"
STRATEGIES_DIR = PROMPTS_DIR / "strategies"
PERSONAS_PATH = PROMPTS_DIR / "shared" / "personas.yaml"

EXECUTIVE_STRATEGIES = (
    "ai_strategy",
    "customer_experience",
    "modern_security_compliance",
    "data_fabric_strategy",
    "cloud_migration",
    "data_strategy",
)

BANNED_PERSUASION_PHRASES = (
    "adoption psychology",
    "ghostwritten",
    "ikea effect",
    "stakeholder inception",
    "hero of the story",
    "yes ladder",
    "burning platform",
    "file search store",
)


def _defined_personas() -> set[str]:
    data = yaml.safe_load(PERSONAS_PATH.read_text(encoding="utf-8"))
    return set(data["personas"].keys())


@pytest.mark.parametrize("strategy_key", EXECUTIVE_STRATEGIES)
def test_executive_strategy_is_active_role_agnostic_and_contract_clean(strategy_key: str) -> None:
    path = STRATEGIES_DIR / f"{strategy_key}.yaml"
    raw_text = path.read_text(encoding="utf-8")
    data = yaml.safe_load(raw_text)
    meta = data["meta"]

    assert meta.get("status", "active") != "placeholder"
    assert data["persona"] in _defined_personas(), f"Unknown persona in {strategy_key}"

    expected_pages = str(meta.get("expected_pages", ""))
    assert expected_pages.startswith("30"), f"{strategy_key} expected_pages={expected_pages!r}"

    lowered = raw_text.lower()
    for banned in BANNED_PERSUASION_PHRASES:
        assert banned not in lowered, f"Banned phrase {banned!r} found in {strategy_key}.yaml"
    assert "\u2014" not in raw_text, f"Em dash found in {strategy_key}.yaml"


def test_no_placeholder_strategies_remain() -> None:
    for yaml_path in sorted(STRATEGIES_DIR.glob("*.yaml")):
        data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        assert data.get("meta", {}).get("status") != "placeholder", yaml_path.name


@pytest.mark.parametrize(
    "strategy_name",
    [
        "customer_experience",
        "modern_security_compliance",
        "data_fabric_strategy",
        "cloud_migration",
        "data_strategy",
    ],
)
def test_strategy_composes_cleanly_and_renders_host_brief(strategy_name: str) -> None:
    composer = PromptComposer()
    prompt = composer.compose_strategy(
        strategy_name,
        PromptContext(company_name="Acme Corp", website_url="https://acme.example"),
    )
    assert "Acme Corp" in prompt.content
    assert prompt.section_count >= 8

    brief = render_strategy_briefs(strategy_name)
    assert f"`{strategy_name}`" in brief
    assert "## Sections" in brief
    assert "\u2014" not in brief


def test_strategy_library_briefs_cover_all_additional_executive_strategies() -> None:
    combined = render_strategy_library_briefs()
    for key in (
        "customer_experience",
        "modern_security_compliance",
        "data_fabric_strategy",
        "cloud_migration",
        "data_strategy",
    ):
        assert f"`{key}`" in combined
    assert "\u2014" not in combined


def test_strategy_catalog_parity_across_cli_budget_and_mcp() -> None:
    expected_generic = {
        "customer_experience",
        "modern_security_compliance",
        "data_fabric_strategy",
        "cloud_migration",
        "data_strategy",
        "skills",
    }
    assert GENERIC_STRATEGY_IDS == expected_generic
    assert _DEEP_RESEARCH_STRATEGIES == expected_generic
    assert set(GENERIC_STRATEGY_YAMLS.keys()) == expected_generic
    assert {s.value for s in StrategyType} == {"ai_strategy", *expected_generic}

    catalog_ids = {str(item["id"]) for item in get_strategy_catalog()}
    assert catalog_ids == {"ai_strategy", *expected_generic}

    tools = {tool.name: tool for tool in build_base_tools()}
    for tool_name in ("estimate_strategy", "generate_strategy"):
        enum_vals = set(tools[tool_name].input_schema["properties"]["strategy_type"]["enum"])
        assert enum_vals == {"ai_strategy", *expected_generic}
