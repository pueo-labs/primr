"""
Agentic tool handler implementations for MCP server.

This module provides tools for the agentic architecture:
- query_roadmap - Query roadmap for version status, blockers, features
- get_hypotheses - Retrieve hypotheses for a company
- save_hypothesis - Save or update a hypothesis

Requirements: 7.4, 7.5, 7.6
"""

from __future__ import annotations

import json
import logging
import re
from typing import TYPE_CHECKING, Any

from mcp.types import TextContent, Tool, ToolAnnotations

from primr.mcp_server.server_context import MCPServerContext

if TYPE_CHECKING:
    from mcp.server import Server

logger = logging.getLogger(__name__)


def register_agentic_tools(server: Server, mcp_server: MCPServerContext) -> list[Tool]:
    """
    Register agentic architecture tools with the MCP server.

    Returns the list of tools for inclusion in list_tools().
    """
    return [
        Tool(
            name="query_roadmap",
            title="Query Primr Roadmap",
            description="Query the roadmap for version status, blockers, or features",
            annotations=ToolAnnotations(
                title="Query Primr Roadmap",
                read_only_hint=True,
                destructive_hint=False,
                idempotent_hint=True,
                open_world_hint=False,
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Natural language query (e.g., 'What's blocking v1.x?')",
                    },
                    "version": {
                        "type": "string",
                        "description": "Specific roadmap band (e.g., '1.x' or 'v2.0')",
                    },
                },
                "required": [],
            },
        ),
        Tool(
            name="get_hypotheses",
            title="Get Company Hypotheses",
            description="Retrieve hypotheses for a company from research memory",
            annotations=ToolAnnotations(
                title="Get Company Hypotheses",
                read_only_hint=True,
                destructive_hint=False,
                idempotent_hint=True,
                open_world_hint=False,
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "company": {
                        "type": "string",
                        "description": "Company name to retrieve hypotheses for",
                    },
                    "confidence": {
                        "type": "string",
                        "enum": ["untested", "validated", "invalidated", "confirmed"],
                        "description": "Filter by confidence level (optional)",
                    },
                    "topic": {
                        "type": "string",
                        "description": "Filter by topic (optional)",
                    },
                    "include_expired": {
                        "type": "boolean",
                        "default": False,
                        "description": "Include expired hypotheses",
                    },
                },
                "required": ["company"],
            },
        ),
        Tool(
            name="save_hypothesis",
            title="Save Company Hypothesis",
            description="Save or update a hypothesis in research memory",
            annotations=ToolAnnotations(
                title="Save Company Hypothesis",
                read_only_hint=False,
                destructive_hint=False,
                idempotent_hint=True,
                open_world_hint=False,
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "company": {
                        "type": "string",
                        "description": "Company name",
                    },
                    "hypothesis_id": {
                        "type": "string",
                        "description": "Unique hypothesis ID",
                    },
                    "claim": {
                        "type": "string",
                        "description": "The hypothesis claim (required for new hypotheses)",
                    },
                    "confidence": {
                        "type": "string",
                        "enum": ["untested", "validated", "invalidated", "confirmed"],
                        "description": "Confidence level",
                    },
                    "evidence": {
                        "type": "string",
                        "description": "Evidence supporting the confidence change",
                    },
                    "topic": {
                        "type": "string",
                        "description": "Topic category (e.g., 'technology', 'financials')",
                    },
                },
                "required": ["company", "hypothesis_id"],
            },
        ),
    ]


async def handle_agentic_tool(
    name: str,
    arguments: dict[str, Any],
    mcp_server: MCPServerContext,
) -> list[TextContent] | None:
    """
    Handle agentic tool calls.

    Returns None if the tool is not an agentic tool.
    """
    if name == "query_roadmap":
        return await _handle_query_roadmap(arguments)
    elif name == "get_hypotheses":
        return await _handle_get_hypotheses(arguments, mcp_server)
    elif name == "save_hypothesis":
        return await _handle_save_hypothesis(arguments, mcp_server)

    return None


async def _handle_query_roadmap(
    arguments: dict[str, Any],
) -> list[TextContent]:
    """
    Handle query_roadmap tool.

    Requirements: 7.4
    """
    from primr.agentic.roadmap_api import RoadmapAPI, VersionStatus

    query = arguments.get("query", "")
    version = arguments.get("version")

    try:
        api = RoadmapAPI()

        # If specific version requested
        if version:
            # Normalize version (remove 'v' prefix if present)
            version_num = version.lstrip("v")
            v = api.get_version(version_num)

            if v:
                features_info = [{"name": f.name, "status": f.status.value} for f in v.features]
                blockers = api.get_blockers(version_num)

                return [
                    TextContent(
                        type="text",
                        text=json.dumps(
                            {
                                "version": v.number,
                                "title": v.title,
                                "status": v.status.value,
                                "features": features_info,
                                "blockers": blockers,
                                "dependencies": v.dependencies,
                            }
                        ),
                    )
                ]
            else:
                return [
                    TextContent(
                        type="text",
                        text=json.dumps(
                            {
                                "error": True,
                                "error_type": "version_not_found",
                                "message": f"Version {version} not found in roadmap",
                            }
                        ),
                    )
                ]

        # Handle natural language queries
        query_lower = query.lower()

        # Blockers query
        if "blocking" in query_lower or "blocker" in query_lower:
            # Extract version from query
            match = re.search(r"v?(\d+(?:\.(?:\d+|x)){1,2})", query, re.IGNORECASE)
            if match:
                version_num = match.group(1).lower()
                blockers = api.get_blockers(version_num)
                return [
                    TextContent(
                        type="text",
                        text=json.dumps(
                            {
                                "version": version_num,
                                "blockers": blockers,
                            }
                        ),
                    )
                ]

        # Status query
        if "in progress" in query_lower or "current" in query_lower:
            versions = api.list_by_status(VersionStatus.IN_PROGRESS)
            return [
                TextContent(
                    type="text",
                    text=json.dumps(
                        {
                            "status": "in_progress",
                            "versions": [{"number": v.number, "title": v.title} for v in versions],
                        }
                    ),
                )
            ]

        if "planned" in query_lower or "upcoming" in query_lower:
            versions = api.list_by_status(VersionStatus.PLANNED)
            return [
                TextContent(
                    type="text",
                    text=json.dumps(
                        {
                            "status": "planned",
                            "versions": [{"number": v.number, "title": v.title} for v in versions],
                        }
                    ),
                )
            ]

        if "completed" in query_lower or "done" in query_lower:
            versions = api.list_by_status(VersionStatus.COMPLETED)
            return [
                TextContent(
                    type="text",
                    text=json.dumps(
                        {
                            "status": "completed",
                            "versions": [{"number": v.number, "title": v.title} for v in versions],
                        }
                    ),
                )
            ]

        # Default: return full roadmap summary
        return [
            TextContent(
                type="text",
                text=api.to_json(),
            )
        ]

    except FileNotFoundError:
        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {
                        "error": True,
                        "error_type": "roadmap_not_found",
                        "message": "ROADMAP.md not found",
                    }
                ),
            )
        ]
    except Exception:
        logger.exception("Roadmap query failed")
        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {
                        "error": True,
                        "error_type": "roadmap_query_failed",
                        "message": "Roadmap query failed (see server logs)",
                    }
                ),
            )
        ]


def _scoped_memory_path(mcp_server: MCPServerContext) -> Any:
    """Return a tenant-isolated memory directory for non-stdio HTTP callers."""
    import hashlib
    from pathlib import Path

    from primr.mcp_server.resource_auth import caller_client_id, caller_is_local_stdio
    from primr.utils.user_cache import get_user_data_subdir

    base_path = getattr(mcp_server, "_memory_path", None)
    if caller_is_local_stdio(mcp_server):
        return Path(base_path) if base_path is not None else None

    client_id = caller_client_id(mcp_server)
    tenant_key = hashlib.sha256(client_id.encode("utf-8")).hexdigest()[:16]
    root = Path(base_path) if base_path is not None else get_user_data_subdir("research_memory")
    return root / "tenants" / tenant_key


async def _handle_get_hypotheses(
    arguments: dict[str, Any],
    mcp_server: MCPServerContext,
) -> list[TextContent]:
    """
    Handle get_hypotheses tool.

    Requirements: 7.5
    """
    from primr.agentic.memory import ResearchMemory
    from primr.agentic.models import ConfidenceLevel

    company = arguments.get("company")
    confidence_str = arguments.get("confidence")
    topic = arguments.get("topic")
    include_expired = arguments.get("include_expired", False)

    if not isinstance(company, str) or not company.strip() or len(company) > 200:
        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {
                        "error": True,
                        "error_type": "invalid_company",
                        "message": "company must be a non-empty string (<= 200 chars)",
                    }
                ),
            )
        ]

    try:
        memory = ResearchMemory(storage_path=_scoped_memory_path(mcp_server))

        # Convert confidence string to enum if provided
        confidence = None
        if confidence_str:
            try:
                confidence = ConfidenceLevel(confidence_str)
            except ValueError:
                return [
                    TextContent(
                        type="text",
                        text=json.dumps(
                            {
                                "error": True,
                                "error_type": "invalid_confidence",
                                "message": f"Invalid confidence level: {confidence_str}",
                            }
                        ),
                    )
                ]

        # Get hypotheses
        hypotheses = memory.get_hypotheses(
            company,
            confidence=confidence,
            topic=topic,
            include_expired=include_expired,
        )

        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {
                        "company": company,
                        "count": len(hypotheses),
                        "hypotheses": [h.to_dict() for h in hypotheses],
                    }
                ),
            )
        ]

    except Exception:
        logger.exception("Get hypotheses failed")
        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {
                        "error": True,
                        "error_type": "get_hypotheses_failed",
                        "message": "Failed to retrieve hypotheses (see server logs)",
                    }
                ),
            )
        ]


async def _handle_save_hypothesis(
    arguments: dict[str, Any],
    mcp_server: MCPServerContext,
) -> list[TextContent]:
    """
    Handle save_hypothesis tool.

    Requirements: 7.6
    """
    from primr.agentic.memory import ResearchMemory
    from primr.agentic.models import ConfidenceLevel, Hypothesis

    company = arguments.get("company")
    hypothesis_id = arguments.get("hypothesis_id")
    claim = arguments.get("claim")
    confidence_str = arguments.get("confidence", "untested")
    evidence = arguments.get("evidence")
    topic = arguments.get("topic", "")

    if (
        not isinstance(company, str)
        or not company.strip()
        or len(company) > 200
        or not isinstance(hypothesis_id, str)
        or not hypothesis_id.strip()
        or len(hypothesis_id) > 128
        or (claim is not None and (not isinstance(claim, str) or len(claim) > 4000))
        or (evidence is not None and (not isinstance(evidence, str) or len(evidence) > 4000))
        or (topic is not None and (not isinstance(topic, str) or len(topic) > 200))
    ):
        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {
                        "error": True,
                        "error_type": "invalid_input",
                        "message": "Invalid or oversized hypothesis input fields",
                    }
                ),
            )
        ]

    try:
        memory = ResearchMemory(storage_path=_scoped_memory_path(mcp_server))

        # Convert confidence string to enum
        try:
            confidence = ConfidenceLevel(confidence_str)
        except ValueError:
            return [
                TextContent(
                    type="text",
                    text=json.dumps(
                        {
                            "error": True,
                            "error_type": "invalid_confidence",
                            "message": f"Invalid confidence level: {confidence_str}",
                        }
                    ),
                )
            ]

        # Check if hypothesis exists
        existing = memory.get_hypotheses(company, include_expired=True)
        existing_ids = {h.id for h in existing}

        if hypothesis_id in existing_ids:
            # Update existing hypothesis
            if evidence:
                result = memory.update_hypothesis(
                    company,
                    hypothesis_id,
                    confidence,
                    evidence,
                )
                if result:
                    return [
                        TextContent(
                            type="text",
                            text=json.dumps(
                                {
                                    "success": True,
                                    "action": "updated",
                                    "hypothesis_id": hypothesis_id,
                                    "confidence": confidence.value,
                                }
                            ),
                        )
                    ]
                return [
                    TextContent(
                        type="text",
                        text=json.dumps(
                            {
                                "error": True,
                                "error_type": "hypothesis_update_failed",
                                "message": "Hypothesis was not found when applying the update",
                            }
                        ),
                    )
                ]
            else:
                return [
                    TextContent(
                        type="text",
                        text=json.dumps(
                            {
                                "error": True,
                                "error_type": "evidence_required",
                                "message": "Evidence is required when updating hypothesis confidence",
                            }
                        ),
                    )
                ]
        else:
            # Create new hypothesis
            if not claim:
                return [
                    TextContent(
                        type="text",
                        text=json.dumps(
                            {
                                "error": True,
                                "error_type": "claim_required",
                                "message": "Claim is required for new hypotheses",
                            }
                        ),
                    )
                ]

            new_hypothesis = Hypothesis(
                id=hypothesis_id,
                claim=claim,
                confidence=confidence,
                evidence=[evidence] if evidence else [],
                topic=topic,
            )

            memory.save_hypotheses(company, [new_hypothesis])

            return [
                TextContent(
                    type="text",
                    text=json.dumps(
                        {
                            "success": True,
                            "action": "created",
                            "hypothesis_id": hypothesis_id,
                            "confidence": confidence.value,
                        }
                    ),
                )
            ]

    except Exception:
        logger.exception("Save hypothesis failed")
        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {
                        "error": True,
                        "error_type": "save_hypothesis_failed",
                        "message": "Failed to save hypothesis (see server logs)",
                    }
                ),
            )
        ]
