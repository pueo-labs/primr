"""Render provider-backed section briefs for host-written Primr Zero reports.

A Zero host writes the same documents the provider-backed pipeline writes.
Rendering its briefs from the pipeline's own prompt YAML keeps one source of
truth: the host gets each section's purpose, coverage checklist, depth, and
word floor instead of a bare list of titles, and the two paths cannot drift.
"""

from __future__ import annotations

from primr.core.section_planning import _get_section_word_target
from primr.prompts.loader import SectionConfig, load_prompt_config


def overview_word_floor() -> int:
    """Total Strategic Overview word floor shared with the provider-backed writer."""
    return sum(_get_section_word_target(s) for s in load_prompt_config("company_overview").sections)


def render_overview_briefs() -> str:
    """Return the Strategic Overview section briefs as Markdown."""
    config = load_prompt_config("company_overview")
    lines = [
        "# Strategic Overview Section Briefs",
        "",
        "These are the section specifications the provider-backed Primr writer uses.",
        "Write every section to its brief. A word floor is a minimum for a section",
        "with evidence behind it, not permission to pad: when evidence is thin,",
        "write the honest shorter section and name the gap in Coverage Notes.",
        f"Combined floor: {overview_word_floor():,} words across {len(config.sections)} sections.",
        "",
        "## Document purpose",
        "",
        config.document_purpose.strip(),
        "",
        *_rule_lines("Epistemic rules", config.epistemic_rules),
        *_rule_lines("Formatting", config.formatting),
        "## Sections",
        "",
    ]
    for number, section in enumerate(config.sections, start=1):
        floor = _get_section_word_target(section)
        lines.extend(_section_lines(f"{number}. {section.name}", section, floor))
    return "\n".join(lines).rstrip() + "\n"


def render_ai_strategy_briefs() -> str:
    """Return the AI Strategy briefs, including its hard requirements, as Markdown."""
    config = load_prompt_config("strategies/ai_strategy")
    raw = config.raw_config
    lines = [
        "# AI Strategy Section Briefs",
        "",
        "These are the requirements the provider-backed AI Strategy writer uses.",
        "Follow the narrative order and every hard requirement below.",
        "",
        "## Document purpose",
        "",
        config.document_purpose.strip(),
        "",
    ]
    for key, title in (
        ("hard_requirements", "Hard requirements"),
        ("writing_standards", "Writing standards"),
    ):
        text = str(raw.get(key) or "").strip()
        if text:
            lines.extend([f"## {title}", "", text, ""])
    lines.extend(_rule_lines("Epistemic rules", config.epistemic_rules))
    lines.extend(["## Sections", ""])
    for number, section in enumerate(config.sections, start=1):
        lines.extend(_section_lines(f"{number}. {section.name}", section, floor=None))
    return "\n".join(lines).rstrip() + "\n"


_LIBRARY_STRATEGY_KEYS: tuple[str, ...] = (
    "customer_experience",
    "modern_security_compliance",
    "data_fabric_strategy",
    "cloud_migration",
    "data_strategy",
)


def render_strategy_briefs(strategy_key: str) -> str:
    """Return section briefs for one active YAML strategy module as Markdown."""
    config = load_prompt_config(f"strategies/{strategy_key}")
    raw = config.raw_config
    meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
    title = str(meta.get("name") or strategy_key.replace("_", " ").title())
    expected_pages = str(meta.get("expected_pages") or "30-45")
    output_filename = str(meta.get("output_filename") or f"{{company_name}}_{strategy_key}")
    lines = [
        f"# {title} Section Briefs",
        "",
        f"Strategy key: `{strategy_key}` | Output stem: `{output_filename}` | Target length: {expected_pages} pages.",
        "",
        "## Document purpose",
        "",
        config.document_purpose.strip(),
        "",
    ]
    for key, heading in (
        ("hard_requirements", "Hard requirements"),
        ("writing_standards", "Writing standards"),
    ):
        text = str(raw.get(key) or "").strip()
        if text:
            lines.extend([f"## {heading}", "", text, ""])
    lines.extend(_rule_lines("Epistemic rules", config.epistemic_rules))
    lines.extend(["## Sections", ""])
    for number, section in enumerate(config.sections, start=1):
        lines.extend(_section_lines(f"{number}. {section.name}", section, floor=None))
    return "\n".join(lines).rstrip() + "\n"


def render_strategy_library_briefs() -> str:
    """Return one combined Markdown brief for all additional active YAML strategies."""
    lines = [
        "# Additional Strategy Library Briefs",
        "",
        "Use this reference when the user asks for a strategy document beyond the default",
        "Business-First AI Strategy (`ai-strategy-briefs.md`). Every brief below is rendered",
        "directly from Primr's YAML strategy library so Primr Zero stays aligned with the",
        "provider-backed pipeline at $0 Primr API spend.",
        "",
        "## Available strategies",
        "",
        "| Key | Strategy | Output stem | Target |",
        "|---|---|---|---|",
    ]
    configs = [(key, load_prompt_config(f"strategies/{key}")) for key in _LIBRARY_STRATEGY_KEYS]
    for key, config in configs:
        meta = (
            config.raw_config.get("meta") if isinstance(config.raw_config.get("meta"), dict) else {}
        )
        name = str(meta.get("name") or key)
        stem = str(meta.get("output_filename") or f"{{company_name}}_{key}")
        pages = str(meta.get("expected_pages") or "30-45")
        lines.append(f"| `{key}` | {name} | `{stem}` | {pages} pages |")
    lines.append("")

    for key, config in configs:
        meta = (
            config.raw_config.get("meta") if isinstance(config.raw_config.get("meta"), dict) else {}
        )
        name = str(meta.get("name") or key)
        stem = str(meta.get("output_filename") or f"{{company_name}}_{key}")
        lines.extend(
            [
                f"## {name} (`{key}`)",
                "",
                f"Output file: `{stem}_<date>.md`, then render with `primr render ... --evidence-bundle ...`.",
                "",
                config.document_purpose.strip(),
                "",
            ]
        )
        for number, section in enumerate(config.sections, start=1):
            lines.extend(_section_lines(f"{number}. {section.name}", section, floor=None))
    return "\n".join(lines).rstrip() + "\n"


def _rule_lines(title: str, rules: dict[str, str]) -> list[str]:
    if not rules:
        return []
    lines = [f"## {title}", ""]
    for name, text in rules.items():
        # Keep the rule text verbatim: several rules carry their own lists.
        lines.extend([f"**{name.replace('_', ' ').capitalize()}.**", str(text).strip(), ""])
    return lines


def _section_lines(heading: str, section: SectionConfig, floor: int | None) -> list[str]:
    lines = [f"### {heading}", ""]
    if floor is not None:
        lines.append(f"- Word floor: {floor:,}")
    if section.purpose:
        lines.append(f"- Purpose: {' '.join(section.purpose.split())}")
    if section.covers:
        lines.append("- Must cover:")
        lines.extend(f"  - {' '.join(item.split())}" for item in section.covers)
    for sub in section.subsections:
        lines.append(f"- Subsection **{sub.name}**:")
        lines.extend(f"  - {' '.join(item.split())}" for item in sub.covers)
    if section.depth:
        lines.append(f"- Depth: {' '.join(section.depth.split())}")
    lines.append("")
    return lines


__all__ = [
    "overview_word_floor",
    "render_ai_strategy_briefs",
    "render_overview_briefs",
    "render_strategy_briefs",
    "render_strategy_library_briefs",
]
