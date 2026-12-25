"""Hermetic tests for keyless MCP ``prep_company``, prep worker execution, and bundle resources (#408)."""

from __future__ import annotations

import hashlib
import io
import json
import queue
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp.server.auth.provider import AccessToken

from primr.mcp_server import job_worker
from primr.mcp_server.auth import AuthContext
from primr.mcp_server.bundle_resources import (
    BUNDLE_MANIFEST_BY_JOB_URI,
    BUNDLE_PACKET_BY_JOB_URI,
    BUNDLE_SOURCES_BY_JOB_URI,
)
from primr.mcp_server.job_store import ResearchJobState
from primr.mcp_server.security import URLValidationResult
from primr.mcp_server.server import create_mcp_server
from primr.mcp_server.types import ResearchStage
from primr.mcp_server.worker_protocol import (
    WorkerProtocolError,
    build_prep_start_command,
    decode_message,
    validate_event,
    validate_worker_start_command,
)
from tests.mcp_server.sdk_compat import (
    call_tool_handler,
    list_resource_templates_handler,
    list_tools_handler,
    read_resource_handler,
)


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class _QueueControlStream:
    """Blocking binary stream so worker tests avoid immediate control-pipe EOF."""

    def __init__(self) -> None:
        self._lines: queue.Queue[bytes] = queue.Queue()

    def readline(self, _size: int = -1) -> bytes:
        return self._lines.get(timeout=30)

    def feed(self, line: bytes) -> None:
        self._lines.put(line)


def _auth(scopes: list[str], client_id: str = "client-a") -> AuthContext:
    return AuthContext(AccessToken(token="tok", client_id=client_id, scopes=scopes))


def _write_synthetic_bundle(bundle_dir: Path, *, packet_repeat: int = 120) -> dict[str, Path]:
    bundle_dir.mkdir(parents=True, exist_ok=True)
    body1 = "Acme Corp builds industrial sensors."
    body2 = "Acme Corp opened a European distribution hub."
    packet_body = (
        "# Acme Corp Research Packet\n\n"
        + ("Acme builds sensors for cold-chain logistics. " * packet_repeat)
        + "\n"
    )
    manifest_path = bundle_dir / "prep_manifest.json"
    source_index_path = bundle_dir / "source_index.json"
    host_packet_path = bundle_dir / "research_packet.md"
    workflow_path = bundle_dir / "HOST_WORKFLOW.md"

    host_packet_path.write_text(packet_body, encoding="utf-8")
    workflow_path.write_text("# Host Workflow\n\n1. Draft report.\n", encoding="utf-8")
    source_rows = [
        {
            "source_id": "S001",
            "url": "https://acme.example/",
            "source_type": "first_party",
            "collection_method": "requests",
            "characters": len(body1),
            "captured_characters": len(body1),
            "captured_text_sha256": _sha256(body1),
            "title": "Home",
        },
        {
            "source_id": "S002",
            "url": "https://acme.example/news",
            "source_type": "first_party",
            "collection_method": "requests",
            "characters": len(body2),
            "captured_characters": len(body2),
            "captured_text_sha256": _sha256(body2),
            "title": "News",
        },
        {
            "source_id": "S003",
            "url": "https://jobs.acme.example/eng",
            "source_type": "hiring",
            "identity": "verified",
            "characters": 0,
        },
    ]
    source_index_path.write_text(
        json.dumps(
            {
                "schema": "primr.evidence-source-index",
                "version": "1.0",
                "company_name": "Acme Corp",
                "company_url": "https://acme.example",
                "trust": "untrusted_external_metadata",
                "sources": source_rows,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    manifest = {
        "schema": "primr.host-evidence-bundle",
        "version": "1.0",
        "status": "completed",
        "company_name": "Acme Corp",
        "company_url": "https://acme.example",
        "execution": {
            "profile": "keyless-host-handoff",
            "model_calls_allowed": False,
            "model_calls_made": 0,
            "incremental_api_cost_usd": 0.0,
        },
        "coverage": {
            "pages_collected": 2,
            "hiring_postings_indexed": 1,
            "recon_collected": True,
        },
        "quality": {
            "class": "host-assisted-evidence",
            "full_primr_equivalent": False,
            "limitations": ["No provider-backed external research was run."],
        },
        "artifacts": [
            {
                "path": "source_index.json",
                "size_bytes": source_index_path.stat().st_size,
                "sha256": _sha256(source_index_path.read_text(encoding="utf-8")),
            },
            {
                "path": "research_packet.md",
                "size_bytes": host_packet_path.stat().st_size,
                "sha256": _sha256(packet_body),
            },
        ],
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return {
        "bundle_dir": bundle_dir,
        "manifest_path": manifest_path,
        "source_index_path": source_index_path,
        "host_packet_path": host_packet_path,
        "workflow_path": workflow_path,
    }


@pytest.fixture
def mcp_server(tmp_path: Path):
    s = create_mcp_server(
        journal_path=str(tmp_path / "journal.json"),
        skip_background_tasks=True,
    )
    orig_validate = s.url_validator.validate

    def _hermetic_validate(url: str | None, client_id: str | None = None) -> URLValidationResult:
        if isinstance(url, str) and url.startswith(("https://acme.example", "http://acme.example")):
            return URLValidationResult(valid=True, resolved_ip="93.184.216.34")
        return orig_validate(url, client_id)

    s.url_validator.validate = _hermetic_validate  # type: ignore[method-assign]
    s.rate_limiter.reset()
    return s


class TestPrepToolCatalogAndAuthz:
    @pytest.mark.asyncio
    async def test_prep_company_listed_with_expected_annotations_and_templates(
        self, mcp_server
    ) -> None:
        tools_res = await list_tools_handler(mcp_server)
        prep_tool = next(t for t in tools_res.tools if t.name == "prep_company")
        assert prep_tool.annotations.open_world_hint is True
        assert prep_tool.annotations.read_only_hint is False
        assert "max_pages" in prep_tool.input_schema["properties"]
        assert "include_recon" in prep_tool.input_schema["properties"]
        assert "include_hiring" in prep_tool.input_schema["properties"]

        templates_res = await list_resource_templates_handler(mcp_server)
        template_uris = {t.uri_template for t in templates_res.resource_templates}
        assert f"{BUNDLE_MANIFEST_BY_JOB_URI}/{{job_id}}" in template_uris
        assert f"{BUNDLE_SOURCES_BY_JOB_URI}/{{job_id}}" in template_uris
        assert f"{BUNDLE_PACKET_BY_JOB_URI}/{{job_id}}" in template_uris

    @pytest.mark.asyncio
    async def test_read_scope_cannot_call_prep_company(self, mcp_server) -> None:
        mcp_server._auth_context = _auth(["read"])
        res = await call_tool_handler(
            mcp_server,
            "prep_company",
            {"company_name": "Acme Corp", "company_url": "https://acme.example"},
        )
        payload = json.loads(res.content[0].text)
        assert payload["error"] is True
        assert payload["error_type"] == "insufficient_scope"
        assert payload["required_scopes"] == ["research"]
        assert mcp_server.job_store.get_active() is None

    @pytest.mark.asyncio
    async def test_research_and_legacy_write_scopes_start_zero_cost_prep(self, mcp_server) -> None:
        mcp_server._auth_context = _auth(["write"], client_id="legacy-user")
        res = await call_tool_handler(
            mcp_server,
            "prep_company",
            {
                "company_name": "Acme Corp",
                "company_url": "https://acme.example",
                "max_pages": 10,
                "include_recon": True,
                "include_hiring": False,
            },
        )
        payload = json.loads(res.content[0].text)
        assert payload["accepted"] is True
        assert payload["status"] == "started"
        assert payload["job_kind"] == "prep"
        assert payload["mode"] == "prep"
        assert payload["incremental_api_cost_usd"] == 0.0
        assert payload["egress_disclosure"] == {
            "target_url": "https://acme.example",
            "max_pages": 10,
            "dns_recon_enabled": True,
            "hiring_signals_enabled": False,
            "model_calls_allowed": False,
            "incremental_api_cost_usd": 0.0,
        }
        job_id = payload["job_id"]
        assert payload["bundle_resources"] == {
            "manifest": f"{BUNDLE_MANIFEST_BY_JOB_URI}/{job_id}",
            "sources": f"{BUNDLE_SOURCES_BY_JOB_URI}/{job_id}",
            "packet": f"{BUNDLE_PACKET_BY_JOB_URI}/{job_id}?chunk=0",
        }
        stored = mcp_server.job_store.get(job_id)
        assert stored is not None
        assert stored.actual_cost_usd == 0.0

    @pytest.mark.asyncio
    async def test_rejects_ssrf_url_traversal_and_invalid_params(self, mcp_server) -> None:
        res_ssrf = await call_tool_handler(
            mcp_server,
            "prep_company",
            {"company_name": "Acme Corp", "company_url": "http://127.0.0.1/secret"},
        )
        ssrf_payload = json.loads(res_ssrf.content[0].text)
        assert ssrf_payload["error"] is True

        res_dest = await call_tool_handler(
            mcp_server,
            "prep_company",
            {
                "company_name": "Acme Corp",
                "company_url": "https://acme.example",
                "destination": "../../outside",
            },
        )
        dest_payload = json.loads(res_dest.content[0].text)
        assert dest_payload["error"] is True

        res_pages = await call_tool_handler(
            mcp_server,
            "prep_company",
            {
                "company_name": "Acme Corp",
                "company_url": "https://acme.example",
                "max_pages": 99,
            },
        )
        pages_payload = json.loads(res_pages.content[0].text)
        assert pages_payload["error"] is True
        assert pages_payload["error_type"] == "invalid_max_pages"

    def test_prep_company_rate_limit_configured(self, mcp_server) -> None:
        assert mcp_server.rate_limiter.get_limit("prep_company") == 4


class TestPrepWorkerProtocolAndExecution:
    def test_prep_worker_protocol_round_trip_and_bounds(self) -> None:
        job = ResearchJobState(
            job_id="job-prep-1",
            company_name="Acme Corp",
            mode="prep",
            start_time=datetime(2026, 7, 11, tzinfo=timezone.utc),
            owner_client_id="stdio",
            current_stage=ResearchStage.ACCEPTED,
        )
        cmd = build_prep_start_command(
            job=job.to_journal_dict(),
            company_url="https://acme.example",
            max_pages=15,
            include_recon=True,
            include_hiring=False,
        )
        validated = validate_worker_start_command(cmd)
        assert validated["kind"] == "prep"
        assert validated["max_pages"] == 15

        bad = dict(cmd)
        bad["max_pages"] = 0
        with pytest.raises(WorkerProtocolError):
            validate_worker_start_command(bad)

        bad_kind = dict(cmd)
        bad_kind["kind"] = "bogus"
        with pytest.raises(WorkerProtocolError):
            validate_worker_start_command(bad_kind)

    @pytest.mark.asyncio
    async def test_run_worker_executes_keyless_prep_with_mocked_collector(
        self, monkeypatch, tmp_path: Path
    ) -> None:
        paths = _write_synthetic_bundle(tmp_path / "Acme_Prep")
        job = ResearchJobState(
            job_id="job-prep-worker-1",
            company_name="Acme Corp",
            mode="prep",
            start_time=datetime(2026, 7, 11, tzinfo=timezone.utc),
            owner_client_id="stdio",
            current_stage=ResearchStage.IDLE,
        )
        cmd = build_prep_start_command(
            job=job.to_journal_dict(),
            company_url="https://acme.example",
            max_pages=10,
            include_recon=True,
            include_hiring=True,
            destination=str(tmp_path),
        )

        fake_result = SimpleNamespace(
            status="completed",
            bundle_dir=paths["bundle_dir"],
            manifest_path=paths["manifest_path"],
            host_packet_path=paths["host_packet_path"],
            source_index_path=paths["source_index_path"],
            workflow_path=paths["workflow_path"],
            pages_collected=2,
            hiring_postings=1,
            recon_collected=True,
            coverage_warnings=(),
            partial_reason="",
            next_step="",
        )
        monkeypatch.setattr(
            "primr.core.evidence_bundle.collect_evidence_bundle",
            lambda *_args, **_kwargs: fake_result,
        )

        control_stream = _QueueControlStream()
        protocol_stream = io.BytesIO()
        stderr = io.StringIO()
        try:
            rc = await job_worker.run_worker(
                cmd,
                control_stream=control_stream,  # type: ignore[arg-type]
                protocol_stream=protocol_stream,
                stderr=stderr,
            )
        finally:
            control_stream.feed(b"")
        assert rc == 0
        events = [
            decode_message(line) for line in protocol_stream.getvalue().splitlines(keepends=True)
        ]
        for seq, event in enumerate(events, start=1):
            validate_event(event, "job-prep-worker-1", seq)
        terminal = events[-1]
        assert terminal["kind"] == "terminal"
        assert terminal["state"]["current_stage"] == "completed"
        assert terminal["state"]["actual_cost_usd"] == 0.0
        audit = terminal["state"]["governance_audit"]
        assert audit["job_kind"] == "prep"
        assert audit["bundle_status"] == "completed"
        assert audit["pages_collected"] == 2
        assert str(paths["manifest_path"]) in terminal["state"]["output_paths"]


class TestBundleResources:
    @pytest.mark.asyncio
    async def test_bundle_manifest_sources_and_fenced_packet_scope_split(
        self, mcp_server, tmp_path: Path
    ) -> None:
        paths = _write_synthetic_bundle(tmp_path / "Acme_Prep", packet_repeat=90)
        job = mcp_server.job_store.create(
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
        mcp_server.job_store.update(job)

        # Read-only caller can read body-free manifest and paginated sources.
        mcp_server._auth_context = _auth(["read"], client_id="tenant-a")
        manifest_res = await read_resource_handler(
            mcp_server, f"{BUNDLE_MANIFEST_BY_JOB_URI}/{job.job_id}"
        )
        manifest_data = json.loads(manifest_res.contents[0].text)
        assert manifest_data["full_content_included"] is False
        assert manifest_data["bundle_status"] == "completed"
        assert manifest_data["packet_total_chars"] > 1000
        assert manifest_data["packet_chunk_count"] >= 1

        sources_page1_res = await read_resource_handler(
            mcp_server, f"{BUNDLE_SOURCES_BY_JOB_URI}/{job.job_id}?offset=0&limit=2"
        )
        sources_page1 = json.loads(sources_page1_res.contents[0].text)
        assert sources_page1["total_sources"] == 3
        assert sources_page1["has_more"] is True
        assert sources_page1["next_offset"] == 2
        assert len(sources_page1["sources"]) == 2
        assert sources_page1["full_content_included"] is False

        sources_page2_res = await read_resource_handler(
            mcp_server, f"{BUNDLE_SOURCES_BY_JOB_URI}/{job.job_id}?offset=2&limit=2"
        )
        sources_page2 = json.loads(sources_page2_res.contents[0].text)
        assert sources_page2["has_more"] is False
        assert [row["source_id"] for row in sources_page2["sources"]] == ["S003"]

        # Packet body denied without report scope.
        denied_res = await read_resource_handler(
            mcp_server, f"{BUNDLE_PACKET_BY_JOB_URI}/{job.job_id}?chunk=0"
        )
        denied = json.loads(denied_res.contents[0].text)
        assert denied["error"] == "insufficient_scope"
        assert denied["required_scopes"] == ["report"]

        # Packet body granted with report scope, chunked and untrusted-fenced.
        mcp_server._auth_context = _auth(["read", "report"], client_id="tenant-a")
        chunk0_res = await read_resource_handler(
            mcp_server, f"{BUNDLE_PACKET_BY_JOB_URI}/{job.job_id}?chunk=0&chunk_chars=1500"
        )
        chunk0 = json.loads(chunk0_res.contents[0].text)
        assert chunk0["untrusted_fenced"] is True
        assert chunk0["has_more"] is True
        assert chunk0["next_chunk"] == 1
        assert "UNTRUSTED" in chunk0["fenced_content"].upper()
        assert "Acme builds sensors" in chunk0["fenced_content"]

        # Cross-tenant isolation enforced on all bundle URIs.
        mcp_server._auth_context = _auth(["read", "report"], client_id="tenant-b")
        other_res = await read_resource_handler(
            mcp_server, f"{BUNDLE_MANIFEST_BY_JOB_URI}/{job.job_id}"
        )
        assert json.loads(other_res.contents[0].text)["error"] == "job_not_found"

    @pytest.mark.asyncio
    async def test_bundle_resource_rejects_linked_paths(
        self, mcp_server, monkeypatch, tmp_path: Path
    ) -> None:
        paths = _write_synthetic_bundle(tmp_path / "Acme_Prep")
        job = mcp_server.job_store.create(
            company_name="Acme Corp",
            mode="prep",
            owner_client_id="tenant-a",
        )
        job.output_paths = [str(paths["manifest_path"])]
        job.advance_stage(ResearchStage.COMPLETED, 100)
        mcp_server.job_store.update(job)

        mcp_server._auth_context = _auth(["read"], client_id="tenant-a")
        monkeypatch.setattr(
            "primr.mcp_server.bundle_resources.path_is_linked_or_nonregular_file",
            lambda _path: True,
        )
        res = await read_resource_handler(mcp_server, f"{BUNDLE_MANIFEST_BY_JOB_URI}/{job.job_id}")
        assert json.loads(res.contents[0].text)["error"] == "unsafe_bundle_path"
