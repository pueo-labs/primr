"""Repository hygiene checks for AGENTS.md writing and console rules."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Disallowed emoji and warning/cross pictographs in shipped source and scripts.
# Plain typographic markers used in console spinners/tables (for example check
# marks, ballot crosses, arrows, and box-drawing characters) are kept out of
# this pattern intentionally.
_DISALLOWED_EMOJI_RE = re.compile(r"[\ufe0f\u26a0\u274c\U0001F300-\U0001FAFF]")


def _tracked_source_and_script_files() -> list[Path]:
    output = subprocess.run(
        ["git", "ls-files", "src", "scripts"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    paths: list[Path] = []
    for line in output.splitlines():
        path = ROOT / line
        if path.suffix in {".py", ".sh", ".ps1", ".yaml", ".yml"} and path.is_file():
            paths.append(path)
    return paths


_NON_RESERVED_EXAMPLE_CO_RE = re.compile(r"https?://example\.co\b", re.IGNORECASE)


def test_no_disallowed_emoji_in_src_or_scripts() -> None:
    """Keep source and operator scripts free of emoji status marks (#400)."""
    violations: list[str] = []
    for path in _tracked_source_and_script_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        for line_number, line in enumerate(text.splitlines(), start=1):
            if _DISALLOWED_EMOJI_RE.search(line):
                rel = path.relative_to(ROOT).as_posix()
                violations.append(f"{rel}:{line_number}: {line.strip()[:80]}")

    assert not violations, "Disallowed emoji found in src/ or scripts/:\n" + "\n".join(violations)


def test_no_non_reserved_example_co_urls() -> None:
    """Keep active docs, skills, and source on RFC 2606 example.com/example (#399)."""
    output = subprocess.run(
        ["git", "ls-files", "src", "docs", "claude-code", ".claude", ".agents", "agent-plugin"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    violations: list[str] = []
    for line in output.splitlines():
        if line == "docs/CHANGELOG.md":
            continue
        path = ROOT / line
        if path.suffix in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".woff2"}:
            continue
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for line_number, text_line in enumerate(text.splitlines(), start=1):
            if _NON_RESERVED_EXAMPLE_CO_RE.search(text_line):
                violations.append(f"{line}:{line_number}: {text_line.strip()[:80]}")

    assert not violations, (
        "Replace non-reserved example.co placeholders with RFC 2606 example.com:\n"
        + "\n".join(violations)
    )
