"""Machine-readable completion manifest for ``primr render`` Host/Zero reports."""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from primr.core.collection_coverage import coverage_from_index
from primr.core.evidence_bundle_input import PreparedEvidence, load_prepared_evidence
from primr.core.trusted_report import ReportSnapshotError
from primr.output.collection_coverage import CollectionCoverage
from primr.qa.report_analyzer import ReportAnalyzer
from primr.utils.atomic_io import atomic_write_text
from primr.utils.url_helpers import normalized_hostname, public_web_url

COMPLETION_MANIFEST_SCHEMA = "primr.host-report-completion"
COMPLETION_MANIFEST_VERSION = "1.0"
COMPLETION_MANIFEST_SUFFIX = "_completion_manifest.json"
MAX_UNMATCHED_URLS = 50

_URL_RE = re.compile(r"https?://[^\s<>\]\)\"']+")
_H2_RE = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)
_HEADING_RE = re.compile(r"^#{1,6}\s+\S", re.MULTILINE)
_CONFIDENCE_RE = re.compile(
    r"\b(Confirmed|Reported|Estimated|Hypothesis)\b",
    re.IGNORECASE,
)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _file_artifact_record(path: Path | None) -> dict[str, Any] | None:
    if path is None or not path.is_file():
        return None
    data = path.read_bytes()
    return {
        "path": str(path),
        "sha256": _sha256_bytes(data),
        "size_bytes": len(data),
    }


def _markdown_artifact_record(source_path: Path, markdown_text: str) -> dict[str, Any]:
    data = markdown_text.encode("utf-8")
    return {
        "path": str(source_path),
        "sha256": _sha256_bytes(data),
        "size_bytes": len(data),
    }


def _fallback_confidence_counts(markdown_text: str) -> dict[str, int]:
    counts = {"confirmed": 0, "reported": 0, "estimated": 0, "hypothesis": 0}
    for match in _CONFIDENCE_RE.findall(markdown_text):
        key = match.lower()
        if key in counts:
            counts[key] += 1
    return counts


def _build_report_metrics(source_path: Path, markdown_text: str) -> dict[str, Any]:
    sections = [match.strip() for match in _H2_RE.findall(markdown_text)]
    heading_count = len(_HEADING_RE.findall(markdown_text))
    word_count = len(markdown_text.split())
    confidence_labels = _fallback_confidence_counts(markdown_text)
    discipline_summary: dict[str, Any] | None = None

    try:
        with tempfile.TemporaryDirectory(prefix="primr-render-qa-") as directory:
            temp_md = Path(directory) / (source_path.name or "report.md")
            temp_md.write_text(markdown_text, encoding="utf-8")
            analyzer = ReportAnalyzer(str(temp_md))
            score, _components = analyzer.compute_quality_score()
            confidence = analyzer.analyze_confidence_labels()
            leakage = analyzer.analyze_scaffolding_leakage()
            grade = (
                "Excellent"
                if score >= 90
                else "Good"
                if score >= 75
                else "Fair"
                if score >= 60
                else "Poor"
            )
            label_counts = confidence.get("label_counts", {})
            if isinstance(label_counts, dict):
                confidence_labels = {
                    key: int(label_counts.get(key, 0))
                    for key in ("confirmed", "reported", "estimated", "hypothesis")
                }
            discipline_summary = {
                "discipline_only": True,
                "score": round(float(score), 1),
                "grade": grade,
                "report_type": analyzer.report_type,
                "scaffolding_leaked": int(leakage.get("total_leaked", 0)),
            }
    except Exception:
        discipline_summary = None

    return {
        "word_count": word_count,
        "heading_count": heading_count,
        "sections": sections,
        "confidence_labels": confidence_labels,
        "artifact_discipline": discipline_summary,
    }


def _normalize_url_for_reconciliation(raw_url: str) -> str:
    cleaned = raw_url.strip().rstrip(".,;:)]>\"'")
    canonical = public_web_url(cleaned)
    if not canonical:
        return ""
    split = urlsplit(canonical)
    host = normalized_hostname(canonical, strip_www=True)
    if not host:
        return ""
    host_token = f"[{host}]" if ":" in host else host
    netloc = f"{host_token}:{split.port}" if split.port is not None else host_token
    path = split.path.rstrip("/")
    return urlunsplit((split.scheme, netloc, path, split.query, ""))


def _extract_cited_urls(markdown_text: str) -> dict[str, str]:
    cited: dict[str, str] = {}
    for raw in _URL_RE.findall(markdown_text):
        normalized = _normalize_url_for_reconciliation(raw)
        if normalized and normalized not in cited:
            cited[normalized] = public_web_url(raw.rstrip(".,;:)]>\"'")) or raw
    return cited


def _coverage_from_prepared(
    prepared: PreparedEvidence, index: dict[str, Any]
) -> CollectionCoverage:
    captured_characters = {source.source_id: len(source.text) for source in prepared.sources}
    for row in index.get("sources", []):
        if (
            isinstance(row, dict)
            and row.get("source_type") != "hiring"
            and "captured_characters" not in row
        ):
            row["captured_characters"] = captured_characters.get(str(row.get("source_id", "")), 0)
    return coverage_from_index(index, usable=prepared.status == "completed")


def _build_evidence_bundle_section(
    evidence_bundle_dir: str | Path,
    markdown_text: str,
    coverage: CollectionCoverage | None,
) -> dict[str, Any]:
    try:
        prepared = load_prepared_evidence(evidence_bundle_dir)
    except ReportSnapshotError as exc:
        raise ValueError("Cannot read a stable prep bundle") from exc

    index = json.loads(prepared.source_index)
    resolved_coverage = (
        coverage if coverage is not None else _coverage_from_prepared(prepared, index)
    )
    bundle_urls: set[str] = set()
    for row in index.get("sources", []):
        if not isinstance(row, dict):
            continue
        raw_url = row.get("url")
        if isinstance(raw_url, str) and raw_url.strip():
            normalized = _normalize_url_for_reconciliation(raw_url)
            if normalized:
                bundle_urls.add(normalized)

    cited_map = _extract_cited_urls(markdown_text)
    matched_count = sum(1 for norm in cited_map if norm in bundle_urls)
    unmatched_urls = sorted(
        display for norm, display in cited_map.items() if norm not in bundle_urls
    )

    return {
        "bundle_dir": str(prepared.root),
        "company_name": prepared.company,
        "status": prepared.status,
        "prep_manifest_sha256": prepared.manifest_sha256,
        "source_index_sha256": _sha256_bytes(prepared.source_index.encode("utf-8")),
        "indexed_sources": prepared.indexed_sources,
        "collection_coverage": {
            "pages_captured": resolved_coverage.pages_captured,
            "first_party_pages": resolved_coverage.first_party_pages,
            "hiring_postings": resolved_coverage.hiring_postings,
            "usable": resolved_coverage.usable,
        },
        "citation_reconciliation": {
            "cited_url_count": len(cited_map),
            "bundle_matched_url_count": matched_count,
            "unmatched_url_count": len(unmatched_urls),
            "unmatched_urls": unmatched_urls[:MAX_UNMATCHED_URLS],
        },
    }


def default_completion_manifest_path(dest_dir: Path, stem: str) -> Path:
    """Return the sibling completion manifest path for a rendered report."""
    return dest_dir / f"{stem}{COMPLETION_MANIFEST_SUFFIX}"


def build_host_completion_manifest(
    *,
    source_path: Path,
    markdown_text: str,
    docx_path: Path,
    txt_path: Path | None,
    evidence_bundle_dir: str | Path | None = None,
    coverage: CollectionCoverage | None = None,
) -> dict[str, Any]:
    """Assemble a machine-readable completion manifest for a host-written report."""
    evidence_section = (
        _build_evidence_bundle_section(evidence_bundle_dir, markdown_text, coverage)
        if evidence_bundle_dir is not None
        else None
    )
    return {
        "schema": COMPLETION_MANIFEST_SCHEMA,
        "version": COMPLETION_MANIFEST_VERSION,
        "rendered_at": datetime.now(UTC).isoformat(),
        "execution": {
            "mode": "primr-render",
            "model_calls_made": 0,
            "incremental_api_cost_usd": 0.0,
            "network_access": False,
        },
        "artifacts": {
            "markdown": _markdown_artifact_record(source_path, markdown_text),
            "docx": _file_artifact_record(docx_path),
            "txt": _file_artifact_record(txt_path),
        },
        "report_metrics": _build_report_metrics(source_path, markdown_text),
        "evidence_bundle": evidence_section,
    }


def write_host_completion_manifest(manifest_path: Path, payload: dict[str, Any]) -> Path:
    """Atomically persist the host completion manifest JSON."""
    serialized = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    atomic_write_text(manifest_path, serialized)
    return manifest_path


__all__ = [
    "COMPLETION_MANIFEST_SCHEMA",
    "COMPLETION_MANIFEST_SUFFIX",
    "COMPLETION_MANIFEST_VERSION",
    "build_host_completion_manifest",
    "default_completion_manifest_path",
    "write_host_completion_manifest",
]
