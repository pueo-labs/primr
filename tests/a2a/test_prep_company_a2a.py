"""Hermetic tests for A2A ``prep_company`` and bundle resource reads (#408)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

a2a = pytest.importorskip("a2a")

from a2a.types import TaskState

from primr.a2a.executor import PrimrAgentExecutor
from primr.a2a.task_store import PrimrTaskStore
from primr.mcp_server.security import URLValidationResult
from primr.mcp_server.server import create_mcp_server
from primr.mcp_server.types import ResearchStage
from tests.mcp_server.test_prep_company import _auth, _write_synthetic_bundle


def _allow_acme_example(mcp) -> None:
    orig_validate = mcp.url_validator.validate

    def _hermetic_validate(url: str | None, client_id: str | None = None) -> URLValidationResult:
        if isinstance(url, str) and url.startswith(("https://acme.example", "http://acme.example")):
            return URLValidationResult(valid=True, resolved_ip="93.184.216.34")
        return orig_validate(url, client_id)

    mcp.url_validator.validate = _hermetic_validate  # type: ignore[method-assign]


class _FakeEventQueue:
    def __init__(self) -> None:
        self.events: list = []

    async def enqueue_event(self, event) -> None:
        self.events.append(event)


def _request_context(
    skill_id: str,
    text: str,
    *,
    task_id: str = "task-prep-1",
    context_id: str = "ctx-prep-1",
) -> MagicMock:
    ctx = MagicMock()
    ctx.task_id = task_id
    ctx.context_id = context_id
    msg = MagicMock()
    msg.metadata = {"skillId": skill_id}
    msg.parts = [{"kind": "text", "text": text}]
    ctx.message = msg
    return ctx


def _extract_event_text(event) -> str:
    if hasattr(event, "status") and event.status and event.status.message:
        part = event.status.message.parts[0]
        return getattr(getattr(part, "root", part), "text", "")
    if hasattr(event, "parts") and event.parts:
        part = event.parts[0]
        return getattr(getattr(part, "root", part), "text", "")
    return ""


class TestA2APrepAndBundleParity:
    @pytest.mark.asyncio
    async def test_a2a_prep_company_skip_background_tasks_starts_zero_cost_job(
        self, tmp_path
    ) -> None:
        mcp = create_mcp_server(
            journal_path=str(tmp_path / "journal.json"),
            skip_background_tasks=True,
        )
        _allow_acme_example(mcp)
        mcp._auth_context = _auth(["research"], client_id="a2a-client")
        task_store = PrimrTaskStore(mcp.job_store)
        executor = PrimrAgentExecutor(mcp, task_store)
        queue = _FakeEventQueue()

        ctx = _request_context(
            "prep_company",
            json.dumps(
                {
                    "name": "Acme Corp",
                    "url": "https://acme.example",
                    "max_pages": 12,
                }
            ),
        )
        await executor.execute(ctx, queue)

        active = mcp.job_store.get_active()
        assert active is not None
        assert active.mode == "prep"
        assert active.actual_cost_usd == 0.0
        assert any(
            getattr(getattr(ev, "status", None), "state", None) == TaskState.TASK_STATE_WORKING
            for ev in queue.events
        )

    @pytest.mark.asyncio
    async def test_a2a_prep_company_streams_completed_and_zero_page_input_required(
        self, tmp_path, monkeypatch
    ) -> None:
        paths = _write_synthetic_bundle(tmp_path / "Acme_Prep")

        for bundle_status, pages_collected, expected_state in (
            ("completed", 2, TaskState.TASK_STATE_COMPLETED),
            ("partial", 0, TaskState.TASK_STATE_INPUT_REQUIRED),
        ):
            mcp = create_mcp_server(
                journal_path=str(tmp_path / f"journal_{bundle_status}.json"),
                skip_background_tasks=False,
            )
            _allow_acme_example(mcp)
            mcp._auth_context = _auth(["research"], client_id="a2a-client")

            async def _fake_start_prep(
                *,
                job,
                company_url,
                max_pages=20,
                include_recon=True,
                include_hiring=True,
                destination=None,
                _mcp=mcp,
                _bundle_status=bundle_status,
                _pages=pages_collected,
            ):
                async def _finish() -> None:
                    job.output_paths = [
                        str(paths["manifest_path"]),
                        str(paths["host_packet_path"]),
                        str(paths["source_index_path"]),
                        str(paths["workflow_path"]),
                    ]
                    job.actual_cost_usd = 0.0
                    job.governance_audit = {
                        "job_kind": "prep",
                        "incremental_api_cost_usd": 0.0,
                        "bundle_status": _bundle_status,
                        "pages_collected": _pages,
                        "hiring_postings": 1,
                        "recon_collected": True,
                        "coverage_warnings": (
                            ["Origin blocked requests"] if _bundle_status == "partial" else []
                        ),
                    }
                    job.advance_stage(ResearchStage.COMPLETED, 100)
                    _mcp.job_store.update(job)

                return asyncio.create_task(_finish())

            monkeypatch.setattr(mcp.job_supervisor, "start_prep", _fake_start_prep)

            task_store = PrimrTaskStore(mcp.job_store)
            executor = PrimrAgentExecutor(mcp, task_store)
            queue = _FakeEventQueue()
            ctx = _request_context(
                "prep_company",
                json.dumps({"name": "Acme Corp", "url": "https://acme.example"}),
                task_id=f"task-{bundle_status}",
            )
            await executor.execute(ctx, queue)
            for bg_task in list(mcp._background_tasks):
                await bg_task

            terminal_events = [
                ev
                for ev in queue.events
                if getattr(getattr(ev, "status", None), "state", None) == expected_state
            ]
            assert len(terminal_events) == 1
            terminal_payload = json.loads(_extract_event_text(terminal_events[0]))
            assert terminal_payload["incremental_api_cost_usd"] == 0.0
            assert "manifest" in terminal_payload["bundle_resources"]

    @pytest.mark.asyncio
    async def test_a2a_bundle_resource_reads_respect_scopes_and_pagination(self, tmp_path) -> None:
        paths = _write_synthetic_bundle(tmp_path / "Acme_Prep", packet_repeat=90)
        mcp = create_mcp_server(
            journal_path=str(tmp_path / "journal.json"),
            skip_background_tasks=True,
        )
        job = mcp.job_store.create(
            company_name="Acme Corp",
            mode="prep",
            owner_client_id="tenant-a",
        )
        job.output_paths = [
            str(paths["manifest_path"]),
            str(paths["host_packet_path"]),
            str(paths["source_index_path"]),
            str(paths["workflow_path"]),
        ]
        job.advance_stage(ResearchStage.COMPLETED, 100)
        mcp.job_store.update(job)

        task_store = PrimrTaskStore(mcp.job_store)
        executor = PrimrAgentExecutor(mcp, task_store)

        mcp._auth_context = _auth(["read"], client_id="tenant-a")
        q_manifest = _FakeEventQueue()
        await executor.execute(
            _request_context("read_bundle_manifest_by_job", json.dumps({"job_id": job.job_id})),
            q_manifest,
        )
        manifest_payload = json.loads(_extract_event_text(q_manifest.events[-1]))
        assert manifest_payload["bundle_status"] == "completed"
        assert manifest_payload["full_content_included"] is False

        q_sources = _FakeEventQueue()
        await executor.execute(
            _request_context(
                "read_bundle_sources_by_job",
                json.dumps({"job_id": job.job_id, "offset": 1, "limit": 1}),
            ),
            q_sources,
        )
        sources_payload = json.loads(_extract_event_text(q_sources.events[-1]))
        assert sources_payload["total_sources"] == 3
        assert [row["source_id"] for row in sources_payload["sources"]] == ["S002"]

        q_denied = _FakeEventQueue()
        await executor.execute(
            _request_context("read_bundle_packet_by_job", json.dumps({"job_id": job.job_id})),
            q_denied,
        )
        assert "insufficient_scope" in _extract_event_text(q_denied.events[-1])

        mcp._auth_context = _auth(["read", "report"], client_id="tenant-a")
        q_packet = _FakeEventQueue()
        await executor.execute(
            _request_context(
                "read_bundle_packet_by_job",
                json.dumps({"job_id": job.job_id, "chunk": 0, "chunk_chars": 1500}),
            ),
            q_packet,
        )
        packet_payload = json.loads(_extract_event_text(q_packet.events[-1]))
        assert packet_payload["untrusted_fenced"] is True
        assert packet_payload["has_more"] is True
        assert "UNTRUSTED" in packet_payload["fenced_content"].upper()
