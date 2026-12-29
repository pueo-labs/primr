"""Bounded, scope-split MCP resources for job-scoped Primr Zero evidence bundles."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from mcp.server.lowlevel.helper_types import ReadResourceContents
from mcp.types import Resource

from primr.mcp_server.resource_auth import (
    caller_can_read_report,
    caller_client_id,
    caller_granted_scopes,
    caller_owns_job_resource,
)
from primr.mcp_server.skills_extension import PRIMR_ZERO_SKILL_URI
from primr.mcp_server.tool_authz import REPORT_SCOPE
from primr.utils.content_sanitizer import fence_untrusted
from primr.utils.fs_safety import (
    path_contains_link_or_reparse_point,
    path_is_linked_or_nonregular_file,
)

BUNDLE_MANIFEST_BY_JOB_URI = "primr://bundle/manifest/by_job"
BUNDLE_SOURCES_BY_JOB_URI = "primr://bundle/sources/by_job"
BUNDLE_PACKET_BY_JOB_URI = "primr://bundle/packet/by_job"

DEFAULT_SOURCES_LIMIT = 50
MAX_SOURCES_LIMIT = 200
DEFAULT_PACKET_CHUNK_CHARS = 24_000
MIN_PACKET_CHUNK_CHARS = 1_000
MAX_PACKET_CHUNK_CHARS = 48_000

_SAFE_SOURCE_METADATA_FIELDS = (
    "source_id",
    "url",
    "source_type",
    "collection_method",
    "characters",
    "captured_characters",
    "captured_text_sha256",
    "identity",
    "title",
    "status",
)

BUNDLE_MANIFEST_BY_JOB_RESOURCE = Resource(
    uri=f"{BUNDLE_MANIFEST_BY_JOB_URI}/{{job_id}}",
    name="Prep Bundle Manifest by Job ID",
    description=(
        "Body-free Primr Zero bundle manifest, coverage summary, artifact metadata, "
        "and packet chunk counts for one owned prep job."
    ),
    mime_type="application/json",
)

BUNDLE_SOURCES_BY_JOB_RESOURCE = Resource(
    uri=f"{BUNDLE_SOURCES_BY_JOB_URI}/{{job_id}}",
    name="Prep Bundle Sources by Job ID",
    description=(
        "Paginated body-free evidence source index for one owned prep job. "
        "Supports offset and limit query parameters."
    ),
    mime_type="application/json",
)

BUNDLE_PACKET_BY_JOB_RESOURCE = Resource(
    uri=f"{BUNDLE_PACKET_BY_JOB_URI}/{{job_id}}",
    name="Prep Bundle Packet Chunk by Job ID",
    description=(
        "Bounded, untrusted-fenced chunk of research_packet.md for one owned prep job "
        "(requires report scope over HTTP). Supports chunk and chunk_chars query parameters."
    ),
    mime_type="application/json",
)


def _json_contents(data: object) -> list[ReadResourceContents]:
    return [ReadResourceContents(content=json.dumps(data, indent=2), mime_type="application/json")]


def _parse_job_id(uri: str, base_uri: str) -> str:
    match = re.match(rf"{re.escape(base_uri)}/([^/?]+)", uri)
    if not match:
        raise ValueError(f"Invalid job ID in bundle resource URI: {uri}")
    return match.group(1)


def _query(uri: str) -> dict[str, list[str]]:
    return parse_qs(urlsplit(uri).query, keep_blank_values=True)


def _parse_non_negative_int(
    query: dict[str, list[str]],
    key: str,
    *,
    default: int,
    minimum: int = 0,
    maximum: int | None = None,
) -> tuple[int, str | None]:
    raw_values = query.get(key)
    if not raw_values:
        return default, None
    raw = raw_values[-1].strip()
    try:
        parsed = int(raw)
    except ValueError:
        return default, f"invalid_{key}"
    if parsed < minimum:
        return default, f"invalid_{key}"
    if maximum is not None:
        return min(parsed, maximum), None
    return parsed, None


def _bundle_dir_from_job(job: Any) -> Path | None:
    """Resolve bundle directory strictly from owned job output_paths."""
    for raw_path in getattr(job, "output_paths", None) or []:
        if not raw_path:
            continue
        candidate = Path(str(raw_path))
        if candidate.name == "prep_manifest.json":
            return candidate.parent
        if candidate.name in {"source_index.json", "research_packet.md", "HOST_WORKFLOW.md"}:
            manifest_sibling = candidate.parent / "prep_manifest.json"
            if manifest_sibling.exists():
                return candidate.parent
    return None


def _safe_bundle_file(bundle_dir: Path, filename: str) -> tuple[Path | None, str | None]:
    """Ensure a bundle file resolves directly inside bundle_dir without symlinks or reparse points."""
    if path_contains_link_or_reparse_point(bundle_dir):
        return None, "unsafe_bundle_path"
    resolved_root = bundle_dir.resolve()
    target = (resolved_root / filename).resolve()
    if not target.is_relative_to(resolved_root):
        return None, "unsafe_bundle_path"
    if path_is_linked_or_nonregular_file(target):
        return None, "unsafe_bundle_path"
    if not target.is_file():
        return None, "file_not_found"
    return target, None


def _resolve_owned_bundle(
    mcp_server: Any,
    *,
    base_uri: str,
    uri: str,
    client_id: str | None,
) -> tuple[str, Any | None, Path | None, list[ReadResourceContents] | None]:
    job_id = _parse_job_id(uri, base_uri)
    resolved_client_id = client_id if client_id is not None else caller_client_id(mcp_server)
    job = mcp_server.job_store.get_by_id(job_id)
    if job is None or not caller_owns_job_resource(mcp_server, job, resolved_client_id):
        return (
            job_id,
            None,
            None,
            _json_contents(
                {
                    "error": "job_not_found",
                    "message": f"No job found with ID: {job_id}",
                    "job_id": job_id,
                    "full_content_included": False,
                    "content_included": False,
                }
            ),
        )

    bundle_dir = _bundle_dir_from_job(job)
    if bundle_dir is None:
        return (
            job_id,
            job,
            None,
            _json_contents(
                {
                    "error": "bundle_not_found",
                    "message": f"Job {job_id} has no completed prep evidence bundle",
                    "job_id": job_id,
                    "status": job.get_status().value,
                    "full_content_included": False,
                    "content_included": False,
                }
            ),
        )
    if path_contains_link_or_reparse_point(bundle_dir):
        return (
            job_id,
            job,
            None,
            _json_contents(
                {
                    "error": "unsafe_bundle_path",
                    "message": "Evidence bundle path failed symlink and safety checks",
                    "job_id": job_id,
                    "full_content_included": False,
                    "content_included": False,
                }
            ),
        )
    return job_id, job, bundle_dir.resolve(), None


def _read_json_file(path: Path) -> dict[str, Any]:
    parsed = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError(f"Expected JSON object in {path.name}")
    return parsed


def read_bundle_manifest_by_job_resource(
    mcp_server: Any,
    uri: str,
    *,
    client_id: str | None = None,
) -> list[ReadResourceContents]:
    """Read compact, body-free prep bundle manifest metadata for an owned job."""
    job_id, job, bundle_dir, error_response = _resolve_owned_bundle(
        mcp_server,
        base_uri=BUNDLE_MANIFEST_BY_JOB_URI,
        uri=uri,
        client_id=client_id,
    )
    if error_response is not None or job is None or bundle_dir is None:
        return error_response or _json_contents({"error": "bundle_not_found", "job_id": job_id})

    manifest_path, file_error = _safe_bundle_file(bundle_dir, "prep_manifest.json")
    if file_error is not None or manifest_path is None:
        return _json_contents(
            {
                "error": file_error or "bundle_not_found",
                "message": "Prep manifest could not be loaded safely",
                "job_id": job_id,
                "full_content_included": False,
            }
        )

    try:
        manifest = _read_json_file(manifest_path)
    except (OSError, ValueError) as exc:
        return _json_contents(
            {
                "error": "invalid_bundle",
                "message": f"Invalid prep manifest: {exc}",
                "job_id": job_id,
                "full_content_included": False,
            }
        )

    packet_total_chars = 0
    packet_path, packet_err = _safe_bundle_file(bundle_dir, "research_packet.md")
    if packet_err is None and packet_path is not None:
        packet_total_chars = len(packet_path.read_text(encoding="utf-8"))
    packet_chunk_count = (
        math.ceil(packet_total_chars / DEFAULT_PACKET_CHUNK_CHARS) if packet_total_chars > 0 else 0
    )

    artifacts = manifest.get("artifacts")
    return _json_contents(
        {
            "schema_version": "1.0",
            "resource": BUNDLE_MANIFEST_BY_JOB_URI,
            "job_id": job.job_id,
            "status": job.get_status().value,
            "bundle_schema": manifest.get("schema"),
            "bundle_version": manifest.get("version"),
            "bundle_status": manifest.get("status"),
            "company_name": manifest.get("company_name") or job.company_name,
            "company_url": manifest.get("company_url"),
            "execution": manifest.get("execution"),
            "coverage": manifest.get("coverage"),
            "quality": manifest.get("quality"),
            "artifacts": artifacts if isinstance(artifacts, list) else [],
            "packet_total_chars": packet_total_chars,
            "packet_chunk_chars": DEFAULT_PACKET_CHUNK_CHARS,
            "packet_chunk_count": packet_chunk_count,
            "skill_uri": PRIMR_ZERO_SKILL_URI,
            "full_content_included": False,
        }
    )


def read_bundle_sources_by_job_resource(
    mcp_server: Any,
    uri: str,
    *,
    client_id: str | None = None,
) -> list[ReadResourceContents]:
    """Read paginated, body-free evidence source metadata rows for an owned job."""
    job_id, job, bundle_dir, error_response = _resolve_owned_bundle(
        mcp_server,
        base_uri=BUNDLE_SOURCES_BY_JOB_URI,
        uri=uri,
        client_id=client_id,
    )
    if error_response is not None or job is None or bundle_dir is None:
        return error_response or _json_contents({"error": "bundle_not_found", "job_id": job_id})

    query = _query(uri)
    offset, offset_err = _parse_non_negative_int(query, "offset", default=0, minimum=0)
    if offset_err is not None:
        return _json_contents(
            {
                "error": "invalid_pagination",
                "message": "offset must be a non-negative integer",
                "job_id": job_id,
            }
        )
    limit, limit_err = _parse_non_negative_int(
        query,
        "limit",
        default=DEFAULT_SOURCES_LIMIT,
        minimum=1,
        maximum=MAX_SOURCES_LIMIT,
    )
    if limit_err is not None:
        return _json_contents(
            {
                "error": "invalid_pagination",
                "message": f"limit must be a positive integer (max {MAX_SOURCES_LIMIT})",
                "job_id": job_id,
            }
        )

    index_path, file_error = _safe_bundle_file(bundle_dir, "source_index.json")
    if file_error is not None or index_path is None:
        return _json_contents(
            {
                "error": file_error or "source_index_not_found",
                "message": "Source index could not be loaded safely",
                "job_id": job_id,
                "full_content_included": False,
            }
        )

    try:
        index_data = _read_json_file(index_path)
    except (OSError, ValueError) as exc:
        return _json_contents(
            {
                "error": "invalid_bundle",
                "message": f"Invalid source index: {exc}",
                "job_id": job_id,
                "full_content_included": False,
            }
        )

    raw_sources = index_data.get("sources")
    if not isinstance(raw_sources, list):
        return _json_contents(
            {
                "error": "invalid_bundle",
                "message": "source_index.json sources must be a list",
                "job_id": job_id,
                "full_content_included": False,
            }
        )

    sanitized_rows = [
        {k: row[k] for k in _SAFE_SOURCE_METADATA_FIELDS if k in row}
        for row in raw_sources
        if isinstance(row, dict)
    ]
    total_sources = len(sanitized_rows)
    page_rows = sanitized_rows[offset : offset + limit]
    next_offset = offset + len(page_rows)
    has_more = next_offset < total_sources
    return _json_contents(
        {
            "schema_version": "1.0",
            "resource": BUNDLE_SOURCES_BY_JOB_URI,
            "job_id": job.job_id,
            "status": job.get_status().value,
            "company_name": index_data.get("company_name") or job.company_name,
            "total_sources": total_sources,
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "next_offset": next_offset if has_more else None,
            "sources": page_rows,
            "full_content_included": False,
        }
    )


def _packet_scope_denied_payload(mcp_server: Any, job_id: str) -> dict[str, object]:
    return {
        "error": "insufficient_scope",
        "message": "Bundle packet content requires the report scope.",
        "job_id": job_id,
        "required_scopes": [REPORT_SCOPE],
        "granted_scopes": list(caller_granted_scopes(mcp_server)),
        "full_content_included": False,
        "content_included": False,
    }


def read_bundle_packet_by_job_resource(
    mcp_server: Any,
    uri: str,
    *,
    client_id: str | None = None,
    can_read_report: bool | None = None,
) -> list[ReadResourceContents]:
    """Read an untrusted-fenced chunk of ``research_packet.md`` with report-scope gating."""
    job_id = _parse_job_id(uri, BUNDLE_PACKET_BY_JOB_URI)
    may_read_report = (
        can_read_report if can_read_report is not None else caller_can_read_report(mcp_server)
    )
    if not may_read_report:
        return _json_contents(_packet_scope_denied_payload(mcp_server, job_id))

    job_id, job, bundle_dir, error_response = _resolve_owned_bundle(
        mcp_server,
        base_uri=BUNDLE_PACKET_BY_JOB_URI,
        uri=uri,
        client_id=client_id,
    )
    if error_response is not None or job is None or bundle_dir is None:
        return error_response or _json_contents({"error": "bundle_not_found", "job_id": job_id})

    query = _query(uri)
    chunk, chunk_err = _parse_non_negative_int(query, "chunk", default=0, minimum=0)
    if chunk_err is not None:
        return _json_contents(
            {
                "error": "invalid_chunk",
                "message": "chunk must be a non-negative integer",
                "job_id": job_id,
                "content_included": False,
                "full_content_included": False,
            }
        )
    chunk_chars, chunk_chars_err = _parse_non_negative_int(
        query,
        "chunk_chars",
        default=DEFAULT_PACKET_CHUNK_CHARS,
        minimum=MIN_PACKET_CHUNK_CHARS,
        maximum=MAX_PACKET_CHUNK_CHARS,
    )
    if chunk_chars_err is not None:
        return _json_contents(
            {
                "error": "invalid_chunk_chars",
                "message": f"chunk_chars must be an integer >= {MIN_PACKET_CHUNK_CHARS}",
                "job_id": job_id,
                "content_included": False,
                "full_content_included": False,
            }
        )

    packet_path, file_error = _safe_bundle_file(bundle_dir, "research_packet.md")
    if file_error is not None or packet_path is None:
        return _json_contents(
            {
                "error": file_error or "packet_not_found",
                "message": "research_packet.md could not be loaded safely",
                "job_id": job_id,
                "content_included": False,
                "full_content_included": False,
            }
        )

    packet_text = packet_path.read_text(encoding="utf-8")
    total_chars = len(packet_text)
    total_chunks = math.ceil(total_chars / chunk_chars) if total_chars > 0 else 1
    if chunk >= total_chunks:
        return _json_contents(
            {
                "error": "invalid_chunk",
                "message": f"chunk {chunk} out of range (total_chunks={total_chunks})",
                "job_id": job_id,
                "total_chunks": total_chunks,
                "content_included": False,
                "full_content_included": False,
            }
        )

    start = chunk * chunk_chars
    chunk_text = packet_text[start : start + chunk_chars]
    fenced = fence_untrusted(f"PRIMR_BUNDLE_PACKET_CHUNK_{chunk}", chunk_text)
    has_more = (chunk + 1) < total_chunks

    return _json_contents(
        {
            "schema_version": "1.0",
            "resource": BUNDLE_PACKET_BY_JOB_URI,
            "job_id": job.job_id,
            "status": job.get_status().value,
            "chunk": chunk,
            "total_chunks": total_chunks,
            "has_more": has_more,
            "next_chunk": (chunk + 1) if has_more else None,
            "chunk_chars": chunk_chars,
            "total_chars": total_chars,
            "returned_chars": len(chunk_text),
            "untrusted_fenced": True,
            "content_included": True,
            "full_content_included": total_chunks == 1 and chunk == 0,
            "fenced_content": fenced,
        }
    )


def build_prep_next_actions(job: Any, *, source: str | None) -> dict[str, Any]:
    """Build next-action guidance for a completed keyless ``prep_company`` job."""
    job_id = str(job.job_id)
    uris = {
        "manifest": f"{BUNDLE_MANIFEST_BY_JOB_URI}/{job_id}",
        "sources": f"{BUNDLE_SOURCES_BY_JOB_URI}/{job_id}",
        "packet": f"{BUNDLE_PACKET_BY_JOB_URI}/{job_id}?chunk=0",
    }
    return {
        "job_source": source,
        "job_id": job_id,
        "status": "completed",
        "job_kind": "prep",
        "recommended_action": "read_prep_bundle",
        "message": (
            "Keyless evidence collection completed ($0.00 Primr model spend). "
            "Read the job-scoped bundle resources and follow the primr-zero skill "
            "to draft the report in the host."
        ),
        "follow_up": [
            f"Read {uris['manifest']}",
            f"Read {uris['sources']}",
            f"Read {uris['packet']} (iterate chunks until has_more is false)",
            f"Load {PRIMR_ZERO_SKILL_URI} via skills/get or resources/read for the drafting workflow",
        ],
        "bundle_resources": uris,
        "skill_uri": PRIMR_ZERO_SKILL_URI,
        "output_paths": job.output_paths,
    }
