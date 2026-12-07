"""Token-based decision utility scoring for model evaluation reports.

Scores each non-bibliography report section on three independent indicator
families (actionability, risks/constraints, and validation probes) using
whole-token and token-sequence matching so substrings inside unrelated words
(such as "transaction", "interaction", "ownership", or "asterisk") cannot
inflate the score.
"""

from __future__ import annotations

import re

_SECTION_HEADING_RE = re.compile(r"^##\s+(.+?)\s*$", flags=re.MULTILINE)
_TOKEN_RE = re.compile(r"[a-z0-9]+")

_BIBLIOGRAPHY_HEADINGS = frozenset(
    {
        "sources",
        "references",
        "bibliography",
        "citations",
        "works cited",
        "sources and references",
    }
)

_TOKEN_STEMS: dict[str, str] = {
    "actions": "action",
    "assumptions": "assumption",
    "blockers": "blocker",
    "bottlenecks": "bottleneck",
    "caveats": "caveat",
    "constraints": "constraint",
    "downsides": "downside",
    "gaps": "gap",
    "hypotheses": "hypothesis",
    "milestones": "milestone",
    "mitigations": "mitigation",
    "owners": "owner",
    "priorities": "priority",
    "questions": "question",
    "recommendations": "recommendation",
    "recommended": "recommend",
    "recommends": "recommend",
    "risks": "risk",
    "roadmaps": "roadmap",
    "steps": "step",
    "timelines": "timeline",
    "tradeoffs": "tradeoff",
    "unknowns": "unknown",
}

_ACTION_TOKENS = frozenset(
    {
        "action",
        "milestone",
        "owner",
        "priority",
        "recommend",
        "recommendation",
        "roadmap",
        "timeline",
    }
)
_ACTION_PHRASES: tuple[tuple[str, ...], ...] = (
    ("next", "step"),
    ("action", "plan"),
    ("action", "item"),
    ("action", "items"),
)

_RISK_TOKENS = frozenset(
    {
        "assumption",
        "blocker",
        "bottleneck",
        "caveat",
        "constraint",
        "downside",
        "mitigation",
        "risk",
        "tradeoff",
    }
)
_RISK_PHRASES: tuple[tuple[str, ...], ...] = (
    ("trade", "off"),
    ("trade", "offs"),
    ("key", "risk"),
)

_PROBE_TOKENS = frozenset(
    {
        "hypothesis",
        "unknown",
    }
)
_PROBE_PHRASES: tuple[tuple[str, ...], ...] = (
    ("key", "question"),
    ("discovery", "question"),
    ("open", "question"),
    ("what", "to", "validate"),
    ("worth", "validating"),
    ("to", "validate"),
    ("evidence", "gap"),
)


def _tokenize(text: str) -> list[str]:
    return [_TOKEN_STEMS.get(tok, tok) for tok in _TOKEN_RE.findall(text.lower())]


def _has_phrase(tokens: list[str], phrase: tuple[str, ...]) -> bool:
    width = len(phrase)
    if width == 0 or len(tokens) < width:
        return False
    target = list(phrase)
    return any(tokens[i : i + width] == target for i in range(len(tokens) - width + 1))


def _has_family(
    tokens: list[str],
    token_set: set[str],
    single_tokens: frozenset[str],
    phrases: tuple[tuple[str, ...], ...],
) -> bool:
    if token_set & single_tokens:
        return True
    return any(_has_phrase(tokens, phrase) for phrase in phrases)


def _extract_body_sections(content: str) -> list[str]:
    matches = list(_SECTION_HEADING_RE.finditer(content))
    if not matches:
        stripped = content.strip()
        return [stripped] if stripped else []

    sections: list[str] = []
    for idx, match in enumerate(matches):
        heading = " ".join(_TOKEN_RE.findall(match.group(1).lower()))
        if heading in _BIBLIOGRAPHY_HEADINGS:
            continue
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(content)
        body = content[start:end].strip()
        sections.append(f"{match.group(1)}\n{body}" if body else match.group(1))
    return sections


def compute_decision_utility(content: str) -> float:
    """Return average per-section decision-utility share in [0.0, 1.0].

    Each non-bibliography ``##`` section contributes ``(action + risk + probe) / 3``
    where each indicator family is counted at most once per section.
    """
    sections = _extract_body_sections(content)
    if not sections:
        return 0.0

    total = 0.0
    for section in sections:
        tokens = _tokenize(section)
        token_set = set(tokens)
        has_action = _has_family(tokens, token_set, _ACTION_TOKENS, _ACTION_PHRASES)
        has_risk = _has_family(tokens, token_set, _RISK_TOKENS, _RISK_PHRASES)
        has_probe = _has_family(tokens, token_set, _PROBE_TOKENS, _PROBE_PHRASES)
        total += (int(has_action) + int(has_risk) + int(has_probe)) / 3.0

    return round(total / len(sections), 4)
