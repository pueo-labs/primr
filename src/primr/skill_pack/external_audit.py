"""Optional offline advisory audit adapter for synthetic generated skill packs.

Provides a strictly bounded, non-authoritative seam for running an independent
offline scanner (such as SkillSpector) against a materialized skill-pack
directory while keeping ``primr.skill_pack.validator`` as the sole shipping
gate.

Security and governance invariants:
- No automatic installation, downloads, or paid API calls.
- Child process environment is allowlist-scrubbed so no API keys, tokens, or
  user credentials are passed to an external scanner.
- Symlinked or escaping artifact paths are rejected before scanning.
- Unreviewed scanner output never blocks shipping (``authoritative=False``,
  ``blocks_shipping=False``).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from primr.utils.fs_safety import (
    path_contains_link_or_reparse_point,
    path_is_linked_or_nonregular_file,
)

AUTHORITATIVE_VALIDATOR = "primr.skill_pack.validator"
DEFAULT_SCANNER_BINARY = "skillspector"
DEFAULT_SCANNER_TIMEOUT_SECONDS = 30

_SAFE_ENV_KEYS = frozenset(
    {
        "COMSPEC",
        "LANG",
        "LC_ALL",
        "PATH",
        "PATHEXT",
        "SYSTEMDRIVE",
        "SYSTEMROOT",
        "TEMP",
        "TMP",
        "TZ",
        "WINDIR",
    }
)


@dataclass(frozen=True)
class ArtifactDigest:
    """Deterministic digest record for one regular file inside a skill pack."""

    relative_path: str
    size_bytes: int
    sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "relative_path": self.relative_path,
            "size_bytes": self.size_bytes,
            "sha256": self.sha256,
        }


@dataclass(frozen=True)
class ExternalAuditCoverage:
    """Scope summary of the local artifacts hashed and offered to the scanner."""

    files_total: int
    skill_markdown_files: int
    total_bytes: int

    def to_dict(self) -> dict[str, int]:
        return {
            "files_total": self.files_total,
            "skill_markdown_files": self.skill_markdown_files,
            "total_bytes": self.total_bytes,
        }


@dataclass(frozen=True)
class ExternalAuditFinding:
    """One advisory finding parsed from an optional external scanner."""

    rule_id: str
    severity: str
    message: str
    path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "severity": self.severity,
            "message": self.message,
            "path": self.path,
        }


@dataclass(frozen=True)
class ExternalScannerAuditReport:
    """Structured advisory report from an optional offline external scanner."""

    schema_version: str
    scanner_name: str
    scanner_version: str | None
    status: str
    bundle_sha256: str
    coverage: ExternalAuditCoverage
    artifacts: tuple[ArtifactDigest, ...]
    findings: tuple[ExternalAuditFinding, ...] = field(default_factory=tuple)
    note: str = ""
    authoritative: bool = False
    blocks_shipping: bool = False
    authoritative_validator: str = AUTHORITATIVE_VALIDATOR
    credentials_transmitted: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "scanner_name": self.scanner_name,
            "scanner_version": self.scanner_version,
            "status": self.status,
            "bundle_sha256": self.bundle_sha256,
            "coverage": self.coverage.to_dict(),
            "artifacts": [item.to_dict() for item in self.artifacts],
            "findings": [item.to_dict() for item in self.findings],
            "note": self.note,
            "authoritative": self.authoritative,
            "blocks_shipping": self.blocks_shipping,
            "authoritative_validator": self.authoritative_validator,
            "credentials_transmitted": self.credentials_transmitted,
        }


def build_scrubbed_scanner_env(source_env: dict[str, str] | None = None) -> dict[str, str]:
    """Return a minimal runtime environment stripped of keys and credentials."""
    env = source_env if source_env is not None else dict(os.environ)
    scrubbed = {key: value for key, value in env.items() if key.upper() in _SAFE_ENV_KEYS}
    scrubbed["NO_COLOR"] = "1"
    return scrubbed


def collect_pack_artifact_digests(
    pack_dir: Path,
) -> tuple[tuple[ArtifactDigest, ...], ExternalAuditCoverage, str]:
    """Hash every regular file in ``pack_dir`` while rejecting symlinks/escapes."""
    if not pack_dir.exists() or not pack_dir.is_dir():
        raise ValueError(f"Skill pack directory does not exist: {pack_dir}")
    if pack_dir.is_symlink() or path_contains_link_or_reparse_point(pack_dir):
        raise ValueError(f"Refusing symlinked or reparse skill pack directory: {pack_dir}")

    resolved_root = pack_dir.resolve()
    records: list[ArtifactDigest] = []
    skill_md_count = 0
    total_bytes = 0

    for candidate in sorted(resolved_root.rglob("*")):
        if candidate.is_symlink() or path_contains_link_or_reparse_point(candidate):
            raise ValueError(f"Refusing symlinked path inside skill pack: {candidate}")
        resolved_candidate = candidate.resolve()
        if not resolved_candidate.is_relative_to(resolved_root):
            raise ValueError(f"Refusing path escaping skill pack root: {candidate}")
        if candidate.is_dir():
            continue
        if path_is_linked_or_nonregular_file(resolved_candidate):
            raise ValueError(f"Refusing non-regular file inside skill pack: {candidate}")

        raw = resolved_candidate.read_bytes()
        rel = resolved_candidate.relative_to(resolved_root).as_posix()
        digest = hashlib.sha256(raw).hexdigest()
        records.append(ArtifactDigest(relative_path=rel, size_bytes=len(raw), sha256=digest))
        total_bytes += len(raw)
        if resolved_candidate.name == "SKILL.md":
            skill_md_count += 1

    bundle_hasher = hashlib.sha256()
    for record in records:
        bundle_hasher.update(f"{record.relative_path}:{record.sha256}\n".encode())

    coverage = ExternalAuditCoverage(
        files_total=len(records),
        skill_markdown_files=skill_md_count,
        total_bytes=total_bytes,
    )
    return tuple(records), coverage, bundle_hasher.hexdigest()


def _resolve_scanner_command(scanner_cmd: list[str] | None) -> list[str] | None:
    if scanner_cmd is not None:
        if not scanner_cmd or not scanner_cmd[0].strip():
            return None
        return list(scanner_cmd)
    resolved = shutil.which(DEFAULT_SCANNER_BINARY)
    if resolved is None:
        return None
    return [resolved]


def _probe_scanner_version(command: list[str], env: dict[str, str], timeout: int) -> str | None:
    try:
        completed = subprocess.run(
            [*command, "--version"],
            capture_output=True,
            text=True,
            env=env,
            timeout=min(timeout, 10),
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    output = (completed.stdout or completed.stderr or "").strip()
    if not output:
        return None
    return output.splitlines()[0].strip()


def _parse_scanner_findings(stdout: str) -> tuple[ExternalAuditFinding, ...]:
    text = stdout.strip()
    if not text:
        return ()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return ()

    raw_items: list[Any]
    if isinstance(parsed, dict) and isinstance(parsed.get("findings"), list):
        raw_items = parsed["findings"]
    elif isinstance(parsed, list):
        raw_items = parsed
    else:
        return ()

    findings: list[ExternalAuditFinding] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        rule_id = str(item.get("rule_id") or item.get("id") or "external_finding")
        severity = str(item.get("severity") or "info").lower()
        message = str(item.get("message") or "").strip()
        if not message:
            continue
        path_val = item.get("path")
        findings.append(
            ExternalAuditFinding(
                rule_id=rule_id,
                severity=severity,
                message=message,
                path=str(path_val) if isinstance(path_val, str) and path_val else None,
            )
        )
    return tuple(findings)


def run_offline_external_audit(
    pack_dir: Path,
    *,
    scanner_cmd: list[str] | None = None,
    scanner_name: str = DEFAULT_SCANNER_BINARY,
    extra_args: tuple[str, ...] = ("--format", "json"),
    timeout_seconds: int = DEFAULT_SCANNER_TIMEOUT_SECONDS,
) -> ExternalScannerAuditReport:
    """Run an optional offline external scanner on a synthetic skill pack.

    Never installs tools, never transmits credentials, and never converts
    unreviewed scanner findings into a shipping gate.
    """
    artifacts, coverage, bundle_sha256 = collect_pack_artifact_digests(pack_dir)
    command = _resolve_scanner_command(scanner_cmd)
    if command is None:
        return ExternalScannerAuditReport(
            schema_version="1.0",
            scanner_name=scanner_name,
            scanner_version=None,
            status="unavailable",
            bundle_sha256=bundle_sha256,
            coverage=coverage,
            artifacts=artifacts,
            findings=(),
            note=(
                f"Optional offline scanner '{scanner_name}' is not installed. "
                "No automatic install or network call was attempted; "
                f"{AUTHORITATIVE_VALIDATOR} remains authoritative."
            ),
            authoritative=False,
            blocks_shipping=False,
            credentials_transmitted=False,
        )

    scrubbed_env = build_scrubbed_scanner_env()
    version = _probe_scanner_version(command, scrubbed_env, timeout_seconds)
    try:
        completed = subprocess.run(
            [*command, *extra_args, str(pack_dir.resolve())],
            capture_output=True,
            text=True,
            env=scrubbed_env,
            timeout=timeout_seconds,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return ExternalScannerAuditReport(
            schema_version="1.0",
            scanner_name=scanner_name,
            scanner_version=version,
            status="error",
            bundle_sha256=bundle_sha256,
            coverage=coverage,
            artifacts=artifacts,
            findings=(),
            note=(
                f"Optional offline scanner '{scanner_name}' did not complete ({exc}). "
                f"{AUTHORITATIVE_VALIDATOR} remains authoritative."
            ),
            authoritative=False,
            blocks_shipping=False,
            credentials_transmitted=False,
        )

    findings = _parse_scanner_findings(completed.stdout)
    status = "completed" if completed.returncode == 0 else "completed_with_findings"
    if completed.returncode != 0 and not findings:
        status = "error"
    note = (
        f"Advisory-only offline scan via {scanner_name} (exit={completed.returncode}); "
        f"{AUTHORITATIVE_VALIDATOR} remains authoritative and unreviewed scanner "
        "output never gates shipping."
    )
    return ExternalScannerAuditReport(
        schema_version="1.0",
        scanner_name=scanner_name,
        scanner_version=version,
        status=status,
        bundle_sha256=bundle_sha256,
        coverage=coverage,
        artifacts=artifacts,
        findings=findings,
        note=note,
        authoritative=False,
        blocks_shipping=False,
        credentials_transmitted=False,
    )


__all__ = [
    "AUTHORITATIVE_VALIDATOR",
    "DEFAULT_SCANNER_BINARY",
    "ArtifactDigest",
    "ExternalAuditCoverage",
    "ExternalAuditFinding",
    "ExternalScannerAuditReport",
    "build_scrubbed_scanner_env",
    "collect_pack_artifact_digests",
    "run_offline_external_audit",
]
