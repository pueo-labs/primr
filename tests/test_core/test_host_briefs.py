"""Host briefs must mirror the provider-backed writer's own section specs."""

from __future__ import annotations

from primr.core.host_briefs import (
    overview_word_floor,
    render_ai_strategy_briefs,
    render_overview_briefs,
)
from primr.core.section_planning import _get_section_word_target
from primr.prompts.loader import load_prompt_config


def test_overview_briefs_cover_every_pipeline_section_with_its_floor() -> None:
    config = load_prompt_config("company_overview")
    briefs = render_overview_briefs()

    for number, section in enumerate(config.sections, start=1):
        heading = f"### {number}. {section.name}"
        assert heading in briefs
        block = briefs.split(heading, 1)[1].split("\n### ", 1)[0]
        assert f"- Word floor: {_get_section_word_target(section):,}" in block
        for item in section.covers:
            assert " ".join(item.split()) in block
    assert f"Combined floor: {overview_word_floor():,} words" in briefs


def test_overview_briefs_keep_multiline_epistemic_rules_intact() -> None:
    briefs = render_overview_briefs()

    assert "## Epistemic rules" in briefs
    assert "\n    - **Confirmed**" in briefs or "\n- **Confirmed**" in briefs
    assert "not permission to pad" in briefs


def test_ai_strategy_briefs_carry_hard_requirements_and_subsections() -> None:
    config = load_prompt_config("strategies/ai_strategy")
    briefs = render_ai_strategy_briefs()

    assert "## Hard requirements" in briefs
    assert "REQUIRED NARRATIVE ORDER" in briefs
    for section in config.sections:
        assert section.name in briefs
        for sub in section.subsections:
            assert f"Subsection **{sub.name}**" in briefs
    assert "Word floor" not in briefs
