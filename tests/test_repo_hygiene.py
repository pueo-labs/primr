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
