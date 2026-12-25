"""Validation and execution handlers for keyless ``prep_company`` over MCP."""

from __future__ import annotations

import json
import logging
from typing import Any

from mcp.types import TextContent

from primr.mcp_server.artifact_auth import validate_artifact_destination
from primr.mcp_server.job_store import JobInProgressError
from primr.mcp_server.resource_auth import caller_can_manage_job
from primr.mcp_server.server_context import MCPServerContext
from primr.mcp_server.types import MCPErrorCode

logger = logging.getLogger(__name__)

DEFAULT_PREP_MAX_PAGES = 20
MIN_PREP_MAX_PAGES = 1
MAX_PREP_MAX_PAGES = 50


def bundle_resource_uris(job_id: str) -> dict[str, str]:
    """Return canonical job-scoped MCP resource URIs for a prep bundle."""
    return {
        "manifest": f"primr://bundle/manifest/by_job/{job_id}",
        "sources": f"primr://bundle/sources/by_job/{job_id}",
        "packet": f"primr://bundle/packet/by_job/{job_id}?chunk=0",
    }


def build_prep_egress_disclosure(
    *,
    company_url: str,
    max_pages: int,
    include_recon: bool,
    include_hiring: bool,
) -> dict[str, Any]:
    """Describe deterministic outbound network egress and zero spend for a prep run."""
    return {
        "target_url": company_url,
        "max_pages": max_pages,
        "dns_recon_enabled": include_recon,
        "hiring_signals_enabled": include_hiring,
        "model_calls_allowed": False,
        "incremental_api_cost_usd": 0.0,
    }


def validate_prep_arguments(
    mcp_server: Any,
    arguments: dict[str, Any],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Validate arguments shared by MCP ``prep_company`` and A2A ``prep_company``."""
    from primr.utils.validators import InputValidationError, validate_company_name

    raw_company_name = arguments.get("company_name")
    if not isinstance(raw_company_name, str) or not raw_company_name.strip():
        return None, {
            "error": True,
            "error_type": "invalid_company_name",
            "error_code": MCPErrorCode.INVALID_PARAMS,
            "message": "company_name must be a non-empty string",
        }
    try:
        company_name = validate_company_name(raw_company_name)
    except InputValidationError as exc:
        return None, {
            "error": True,
            "error_type": "invalid_company_name",
            "error_code": MCPErrorCode.INVALID_PARAMS,
            "message": exc.reason,
        }

    company_url = arguments.get("company_url")
    if not isinstance(company_url, str) or not company_url.strip():
        return None, {
            "error": True,
            "error_type": "invalid_url",
            "error_code": MCPErrorCode.INVALID_URL,
            "message": "company_url must be a non-empty URL",
        }

    max_pages = arguments.get("max_pages", DEFAULT_PREP_MAX_PAGES)
    if (
        isinstance(max_pages, bool)
        or not isinstance(max_pages, int)
        or not MIN_PREP_MAX_PAGES <= max_pages <= MAX_PREP_MAX_PAGES
    ):
        return None, {
            "error": True,
            "error_type": "invalid_max_pages",
            "error_code": MCPErrorCode.INVALID_PARAMS,
            "parameter": "max_pages",
            "message": f"max_pages must be an integer between {MIN_PREP_MAX_PAGES} and {MAX_PREP_MAX_PAGES}",
        }

    include_recon = arguments.get("include_recon", True)
    include_hiring = arguments.get("include_hiring", True)
    for field_name, field_value in (
        ("include_recon", include_recon),
        ("include_hiring", include_hiring),
    ):
        if not isinstance(field_value, bool):
            return None, {
                "error": True,
                "error_type": "invalid_parameter",
                "error_code": MCPErrorCode.INVALID_PARAMS,
                "parameter": field_name,
                "message": f"{field_name} must be a boolean",
            }

    destination = arguments.get("destination")
    if destination is not None:
        if not isinstance(destination, str) or not destination.strip():
            return None, {
                "error": True,
                "error_type": "invalid_destination",
                "error_code": MCPErrorCode.INVALID_PARAMS,
                "message": "destination must be a non-empty string when supplied",
            }
        dest_result = validate_artifact_destination(mcp_server, destination)
        if not dest_result.valid:
            return None, {
                "error": True,
                "error_type": dest_result.error_type,
                "error_code": MCPErrorCode.PATH_TRAVERSAL_BLOCKED,
                "message": f"Invalid destination: {dest_result.error_message}",
            }
        destination = str(dest_result.resolved_path)

    url_result = mcp_server.url_validator.validate(company_url)
    if not url_result.valid:
        error_code = {
            "invalid_url": MCPErrorCode.INVALID_URL,
            "ssrf_blocked": MCPErrorCode.SSRF_BLOCKED,
            "url_unreachable": MCPErrorCode.URL_UNREACHABLE,
        }.get(url_result.error_type, MCPErrorCode.INVALID_URL)
        return None, {
            "error": True,
            "error_type": url_result.error_type,
            "error_code": error_code,
            "message": url_result.error_message,
        }

    return {
        "company_name": company_name,
        "company_url": company_url,
        "max_pages": max_pages,
        "include_recon": include_recon,
        "include_hiring": include_hiring,
        "destination": destination,
    }, None


def job_in_progress_payload(
    mcp_server: MCPServerContext,
    active_job_id: str,
    client_id: str,
) -> dict[str, Any]:
    """Build a tenant-safe job_in_progress payload for an active single-job slot."""
    active = mcp_server.job_store.get(active_job_id)
    may_identify = active is not None and caller_can_manage_job(mcp_server, active, client_id)
    payload: dict[str, Any] = {
        "error": True,
        "error_type": "job_in_progress",
        "error_code": MCPErrorCode.JOB_IN_PROGRESS,
        "message": "A research job is already in progress",
    }
    if may_identify:
        payload["message"] = f"Job {active_job_id} already in progress"
        payload["active_job_id"] = active_job_id
    return payload


async def handle_prep_company(
    mcp_server: MCPServerContext,
    arguments: dict[str, Any],
    client_id: str,
) -> list[TextContent]:
    """Initiate supervised keyless evidence collection and return bundle resource URIs."""
    validated, error = validate_prep_arguments(mcp_server, arguments)
    if error is not None or validated is None:
        return [TextContent(type="text", text=json.dumps(error))]

    company_name = str(validated["company_name"])
    company_url = str(validated["company_url"])
    max_pages = int(validated["max_pages"])
    include_recon = bool(validated["include_recon"])
    include_hiring = bool(validated["include_hiring"])
    destination = validated["destination"]

    try:
        job = mcp_server.job_store.create(
            company_name=company_name,
            mode="prep",
            owner_client_id=client_id,
        )
    except JobInProgressError as exc:
        return [
            TextContent(
                type="text",
                text=json.dumps(job_in_progress_payload(mcp_server, exc.active_job_id, client_id)),
            )
        ]

    egress = build_prep_egress_disclosure(
        company_url=company_url,
        max_pages=max_pages,
        include_recon=include_recon,
        include_hiring=include_hiring,
    )
    job.actual_cost_usd = 0.0
    job.governance_audit = {
        "job_kind": "prep",
        "incremental_api_cost_usd": 0.0,
        "egress": egress,
    }
    mcp_server.job_store.update(job)

    if not getattr(mcp_server, "_skip_background_tasks", False):
        try:
            task = await mcp_server.job_supervisor.start_prep(
                job=job,
                company_url=company_url,
                max_pages=max_pages,
                include_recon=include_recon,
                include_hiring=include_hiring,
                destination=str(destination) if destination is not None else None,
            )
            mcp_server._track_task(task)
        except Exception:
            logger.exception("Failed to start keyless prep worker for job %s", job.job_id)
            return [
                TextContent(
                    type="text",
                    text=json.dumps(
                        {
                            "error": True,
                            "error_type": "worker_spawn_failed",
                            "message": "Keyless prep worker failed to start",
                            "job_id": job.job_id,
                        }
                    ),
                )
            ]

    logger.info("Created keyless prep job %s for %s", job.job_id, company_name)
    return [
        TextContent(
            type="text",
            text=json.dumps(
                {
                    "accepted": True,
                    "status": "started",
                    "job_id": job.job_id,
                    "job_kind": "prep",
                    "company_name": company_name,
                    "mode": "prep",
                    "incremental_api_cost_usd": 0.0,
                    "status_uri": "primr://research/status",
                    "egress_disclosure": egress,
                    "bundle_resources": bundle_resource_uris(job.job_id),
                }
            ),
        )
    ]
