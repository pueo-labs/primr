"""A2A handler for keyless ``prep_company`` evidence collection."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import TYPE_CHECKING, Any

from a2a.helpers import new_text_message as new_agent_text_message
from a2a.types import TaskState

from primr.a2a.input_parsing import parse_research_params, research_arguments_from_a2a_params
from primr.a2a.prelaunch import publish_working_status, start_worker_or_terminalize
from primr.a2a.status_events import status_update_event
from primr.a2a.types import A2ATaskMapping
from primr.mcp_server.job_store import JobInProgressError
from primr.mcp_server.prep_tool_handler import (
    build_prep_egress_disclosure,
    bundle_resource_uris,
    job_in_progress_payload,
    validate_prep_arguments,
)
from primr.mcp_server.types import ResearchStage

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from a2a.server.agent_execution import RequestContext
    from a2a.server.events import EventQueue

    from primr.a2a.lifecycle_events import A2ALifecycleEvents
    from primr.a2a.task_store import PrimrTaskStore
    from primr.mcp_server.server_context import MCPServerContext

logger = logging.getLogger(__name__)


async def handle_a2a_prep_company(
    text: str,
    context: RequestContext,
    event_queue: EventQueue,
    *,
    mcp_server: MCPServerContext,
    task_store: PrimrTaskStore,
    lifecycle_events: A2ALifecycleEvents,
    client_id: str,
    enqueue_opening_task: Callable[[EventQueue, str, str], Awaitable[None]],
    poll_interval: float = 5.0,
) -> dict[str, Any]:
    """Start supervised keyless evidence collection over A2A with SSE streaming."""
    params = parse_research_params(text)
    arguments = research_arguments_from_a2a_params(params)
    validated, error = validate_prep_arguments(mcp_server, arguments)
    if error is not None or validated is None:
        await event_queue.enqueue_event(new_agent_text_message(json.dumps(error)))
        return error or {"error": True, "error_type": "invalid_params"}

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
        payload = job_in_progress_payload(mcp_server, exc.active_job_id, client_id)
        await event_queue.enqueue_event(new_agent_text_message(json.dumps(payload)))
        return payload
    except Exception:
        logger.exception("A2A prep job_store.create failed for %s", company_name)
        await event_queue.enqueue_event(
            new_agent_text_message("Cannot start keyless prep (see server logs)")
        )
        return {"error": True, "error_type": "job_create_failed"}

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

    task_id = context.task_id or str(uuid.uuid4())
    context_id = context.context_id or task_id
    task_store.register_mapping(
        A2ATaskMapping(
            task_id=task_id,
            job_id=job.job_id,
            skill_id="prep_company",
        )
    )

    await enqueue_opening_task(event_queue, task_id, context_id)
    await publish_working_status(
        job_store=mcp_server.job_store,
        job=job,
        event_queue=event_queue,
        event=status_update_event(
            state=TaskState.TASK_STATE_WORKING,
            text=f"Keyless prep started: job {job.job_id}",
            task_id=task_id,
            context_id=context_id,
            final=False,
        ),
    )

    uris = bundle_resource_uris(job.job_id)
    if getattr(mcp_server, "_skip_background_tasks", False):
        return {
            "status": "started",
            "job_id": job.job_id,
            "job_kind": "prep",
            "incremental_api_cost_usd": 0.0,
            "egress_disclosure": egress,
            "bundle_resources": uris,
        }

    try:
        prep_task = await start_worker_or_terminalize(
            job_store=mcp_server.job_store,
            job=job,
            start_worker=lambda: mcp_server.job_supervisor.start_prep(
                job=job,
                company_url=company_url,
                max_pages=max_pages,
                include_recon=include_recon,
                include_hiring=include_hiring,
                destination=str(destination) if destination is not None else None,
            ),
        )
    except asyncio.CancelledError:
        raise
    except Exception:
        logger.exception("A2A prep worker failed to start for job %s", job.job_id)
        await lifecycle_events.enqueue_terminal_once(
            job_id=job.job_id,
            event_queue=event_queue,
            event=status_update_event(
                state=TaskState.TASK_STATE_FAILED,
                text="Keyless prep worker failed to start",
                task_id=task_id,
                context_id=context_id,
                final=True,
            ),
        )
        return {
            "error": True,
            "error_type": "worker_spawn_failed",
            "job_id": job.job_id,
        }

    async def _run_and_stream() -> None:
        try:
            while not prep_task.done():
                await asyncio.sleep(poll_interval)
                if prep_task.done():
                    break
                current_job = mcp_server.job_store.get(job.job_id)
                if current_job and not current_job.is_terminal():
                    progress = f"{current_job.current_stage.value}" + (
                        f" ({current_job.stage_progress_percent}%)"
                        if current_job.stage_progress_percent
                        else ""
                    )
                    await lifecycle_events.enqueue_progress_if_current(
                        job_id=job.job_id,
                        research_task=prep_task,
                        event_queue=event_queue,
                        event=status_update_event(
                            state=TaskState.TASK_STATE_WORKING,
                            text=progress,
                            task_id=task_id,
                            context_id=context_id,
                            final=False,
                        ),
                    )

            await prep_task
            final_job = mcp_server.job_store.get(job.job_id)
            if final_job and final_job.is_terminal():
                if final_job.current_stage == ResearchStage.COMPLETED:
                    audit = final_job.governance_audit or {}
                    bundle_status = str(audit.get("bundle_status") or "completed")
                    pages_collected = int(audit.get("pages_collected") or 0)
                    terminal_state = (
                        TaskState.TASK_STATE_INPUT_REQUIRED
                        if bundle_status == "partial" and pages_collected == 0
                        else TaskState.TASK_STATE_COMPLETED
                    )
                    completion_payload = {
                        "status": bundle_status,
                        "job_id": job.job_id,
                        "job_kind": "prep",
                        "incremental_api_cost_usd": 0.0,
                        "pages_collected": pages_collected,
                        "hiring_postings": int(audit.get("hiring_postings") or 0),
                        "recon_collected": bool(audit.get("recon_collected", False)),
                        "coverage_warnings": list(audit.get("coverage_warnings") or []),
                        "partial_reason": str(audit.get("partial_reason") or ""),
                        "next_step": str(audit.get("next_step") or ""),
                        "output_paths": list(final_job.output_paths or []),
                        "bundle_resources": uris,
                    }
                    await lifecycle_events.enqueue_terminal_once(
                        job_id=job.job_id,
                        event_queue=event_queue,
                        event=status_update_event(
                            state=terminal_state,
                            text=json.dumps(completion_payload),
                            task_id=task_id,
                            context_id=context_id,
                            final=True,
                        ),
                    )
                elif final_job.current_stage == ResearchStage.CANCELLED:
                    await lifecycle_events.enqueue_terminal_once(
                        job_id=job.job_id,
                        event_queue=event_queue,
                        event=status_update_event(
                            state=TaskState.TASK_STATE_CANCELED,
                            text="Keyless prep cancelled",
                            task_id=task_id,
                            context_id=context_id,
                            final=True,
                        ),
                    )
                else:
                    error_msg = final_job.error_message or "Unknown error"
                    await lifecycle_events.enqueue_terminal_once(
                        job_id=job.job_id,
                        event_queue=event_queue,
                        event=status_update_event(
                            state=TaskState.TASK_STATE_FAILED,
                            text=f"Keyless prep failed: {error_msg}",
                            task_id=task_id,
                            context_id=context_id,
                            final=True,
                        ),
                    )
        except Exception:
            logger.exception("Keyless prep pipeline error for job %s", job.job_id)
            await lifecycle_events.enqueue_terminal_once(
                job_id=job.job_id,
                event_queue=event_queue,
                event=status_update_event(
                    state=TaskState.TASK_STATE_FAILED,
                    text="Keyless prep pipeline error",
                    task_id=task_id,
                    context_id=context_id,
                    final=True,
                ),
            )

    task = asyncio.create_task(_run_and_stream())
    mcp_server._track_task(task)
    return {
        "status": "started",
        "job_id": job.job_id,
        "job_kind": "prep",
        "incremental_api_cost_usd": 0.0,
        "egress_disclosure": egress,
        "bundle_resources": uris,
    }
