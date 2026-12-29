# Keyless Prep Tool over MCP and A2A

Status: Implemented for `#408` (hermetically verified on `main`; manual MCP-only host 23-section validation remains tracked under `#408`).

## Problem

The README and the [company analyst product contract](company-analyst-product-contract.md)
put **Primr Zero** first in the routing order: keyless deterministic evidence
collection in Primr, followed by synthesis in the user's existing agent host
plan at $0 in Primr model API spend.

That default works when the host has a shell to invoke `primr prep`. Hosts that
reach Primr only through MCP or A2A cannot start collection:

- MCP exposes estimates, job status, doctor, usage, roadmap, paid research,
  strategy, skill packs, QA, hypotheses, delegation, and job cleanup
  (`src/primr/mcp_server/tool_authz.py`). It exposes no `prep` or `recon` tool.
- A2A exposes `research_company`, `run_qa`, `cancel_task`, and read skills
  (`src/primr/a2a/skill_ids.py`).
- `doctor_status.py` (`src/primr/mcp_server/doctor_status.py:36-38`) currently
  tells MCP and A2A callers that "keyless prep and recon remain available" when
  no provider key is configured, even though neither transport exposes them.
- The documented MCP host paths (Copilot Studio, Copilot Cowork, OpenClaw)
  therefore walk directly from `estimate_run` to paid `research_company`.

The evidence contract already exists: `primr.host-evidence-bundle` v1.0
(`src/primr/core/evidence_bundle.py`), deterministic collection with zero model
calls and zero Primr API spend. This design adds a transport for that existing
contract rather than introducing a shell-shaped tool or a new runtime.

## Goals and Non-Goals

Goals:

- Expose deterministic keyless collection (`prep`) over MCP and A2A so MCP-only
  hosts can run Primr Zero without a local shell.
- Serve bounded, chunked bundle resources with body-free metadata kept separate
  from untrusted page bodies.
- Preserve existing approval tokens, spend governance, SSRF guards, and
  `LocalJobSupervisor` / `SingleJobStore` durability semantics.
- Align `doctor_status.py` messaging with the tools the transport actually
  exposes.

Non-goals:

- No generic command or shell-shaped `run_primr(command_string)` tool
  (ruled out by ROADMAP item 21).
- No remote hosted server changes in this design (gated separately on ROADMAP
  item 22).
- No change to paid `research_company`, approval tokens, or budget caps.
- No MCP Tasks extension (SEP-2663) migration while it remains open upstream;
  durable job handles remain on Primr's own job store.

## Proposed Surface

### 1. Tool: `prep_company` (MCP) and `prep_company` skill (A2A)

Name: `prep_company` (matches `research_company` naming; optionally alias or
pair with `recon_company` in a later slice).

Annotations: `ToolAnnotations(read_only_hint=False, destructive_hint=False,
idempotent_hint=False, open_world_hint=True)`, matching `research_company`
(`src/primr/mcp_server/tool_catalog.py:133-142`).

Inputs:

- `company_name` (string, required)
- `company_url` (string, required, validated through `validate_url_for_request`
  and `utils.security.is_safe_url` post-redirect)
- `max_pages` (integer, optional, bounded 1 to 50, default 20)
- `include_recon` (boolean, optional, default true)
- `include_hiring` (boolean, optional, default true)

Spend and approval:

- Zero Primr model API spend; `disable_model_calls()` stays enforced inside
  `collect_evidence_bundle`.
- No approval token required because no billable provider call occurs.
- Return payload carries an explicit egress disclosure: target URL, page cap,
  DNS reconnaissance enabled/disabled, hiring-signal hosts enabled/disabled,
  and `incremental_api_cost_usd: 0.0`.

### 2. Authorization (`src/primr/mcp_server/tool_authz.py`)

Zero spend does not mean zero side effects: `prep_company` performs outbound
network egress and writes a bundle directory under `OUTPUT_DIR`.

- **Conservative default:** place `prep_company` in `RESEARCH_TOOLS` requiring
  `RESEARCH_SCOPE` (`"research"`). Legacy `write` tokens continue to work
  under the existing compatibility rule in `scope_granted`.
- **Optional narrower scope (open decision):** introduce `COLLECT_SCOPE =
  "collect"` for hosts that should be allowed to trigger $0 deterministic
  collection without permission to launch paid `research_company` runs.
- In both options, read-only tokens (`READ_SCOPE`) cannot trigger egress or
  disk writes.

### 3. Worker Start Shape (`src/primr/mcp_server/job_worker.py`)

`run_worker` currently validates one start shape and invokes only
`runner.run_research(...)` (`src/primr/mcp_server/job_worker.py:274-302`).

Add a second validated start command (`kind: "prep"`) in
`worker_protocol.py` and dispatch it to `collect_evidence_bundle(...)`:

- Reuse `LocalJobSupervisor`, `SingleJobStore`, control-pipe cancellation, and
  Linux/Windows parent-death isolation unchanged.
- Record `job_kind: "prep"` in the job journal so `check_jobs` and
  `wait_for_status_change` report prep jobs accurately without implying paid
  model spend.
- Map `collect_evidence_bundle` status `"completed"` to job `COMPLETED` and
  `"partial"` to `COMPLETED` with coverage warnings surfaced in the job
  summary (or A2A `input-required` when zero qualifying pages are usable).
- **Single-job slot trade-off (open decision):** keeping `SingleJobStore`
  means a 5 to 15 minute prep job occupies the single active slot that a paid
  research job would otherwise use. That preserves Primr's single-job product
  boundary and avoids adding concurrency or a daemon.

### 4. Chunked Bundle Resources (new module)

`MAX_HOST_PACKET_CHARS` is `300_000` (`src/primr/core/evidence_bundle.py:31`),
which exceeds typical single-response limits on MCP hosts. Serve bundles via
bounded URI templates in a **new module** (for example
`src/primr/mcp_server/bundle_resources.py`) rather than growing
`src/primr/mcp_server/resources.py` (currently 931 lines, near the 1000-line
unpinned cap in `tests/test_architecture.py`).

Proposed URIs and scope split:

| URI | Content | Scope | Untrusted body? |
|-----|---------|-------|-----------------|
| `primr://bundle/manifest/by_job/{job_id}` | `prep_manifest.json` summary, status, coverage classes, chunk count, artifact hashes | `read` | No (metadata only) |
| `primr://bundle/sources/by_job/{job_id}` | Paginated `source_index.json` rows (source IDs, URLs, types, hashes) | `read` | No (metadata only) |
| `primr://bundle/packet/by_job/{job_id}?chunk={n}` | Fixed-size chunk of `research_packet.md` (default 24,000 chars per chunk), fenced with `fence_untrusted` | `report` | Yes |

Body-free metadata stays on `read` scope (matching existing compact summary
resources), while packet chunks carrying scraped page text stay on `report`
scope (matching `read_report_by_job` in `src/primr/a2a/skill_ids.py:26`).

### 5. A2A Parity

Mirror the MCP surface in `src/primr/a2a/skill_ids.py`:

- Add `prep_company` to `A2A_RESEARCH_SKILLS` (or `A2A_COLLECT_SKILLS` if a
  narrower scope is adopted).
- Add `read_bundle_manifest_by_job` and `read_bundle_sources_by_job` to
  `A2A_COMPACT_RESOURCE_READ_SKILLS`.
- Add `read_bundle_packet_by_job` to `A2A_REPORT_RESOURCE_READ_SKILLS`.
- Terminal and interrupted A2A 1.0 states map cleanly: `completed` (usable
  bundle), `failed` (collection error), `canceled` (user cancel), and
  `input-required` (partial bundle with unusable first-party coverage).

### 6. Doctor Alignment and Docs

Implemented on `main`:

- `src/primr/mcp_server/doctor_status.py` reports that keyless
  `prep_company` over MCP/A2A and CLI `primr prep` / `primr recon` remain
  available when no provider key is set.
- Updated `docs/ZERO_COST.md`, `docs/COPILOT_STUDIO_GUIDE.md`,
  `docs/COPILOT_COWORK_GUIDE.md`, `docs/OPENCLAW.md`, and
  `clients/primr-operator.md` to present the `$0` `prep_company` route before
  paid `research_company`.

### 7. Skill Serving via SEP-2640 (Implemented on `mcp` 2.4.1)

With `mcp` 2.4.1 locked in `uv.lock`, `src/primr/mcp_server/skills_extension.py`
registers the provisional SEP-2640 Skills extension (`io.modelcontextprotocol/skills`,
`directoryRead: true`) on `PrimrMCPServer` to serve the packaged `primr-zero`
skill (`skill://primr-zero/SKILL.md` and `skill://primr-zero/references/...`)
under the same `READ_SCOPE` and `read_resource` rate-limit policy as other MCP
resources:

- MCP-only hosts can obtain both the `primr-zero` writing workflow (`skills/list`,
  `skills/get`, `resources/directory/read`, and `skill://primr-zero/...` reads)
  and the chunked evidence bundle (`primr://bundle/...`) from one server.
- `primr://bundle/manifest/by_job/{job_id}`, `primr://research/next-actions`
  (for completed `prep` jobs), `primr://agent/governance` (`prep_flow`),
  `primr_zero_workflow` prompt, and MCP server `instructions` all point hosts to
  `prep_company`, chunked bundle resources, and `skill://primr-zero/SKILL.md`.

## Validation Plan (before and during build)

Zero Primr API spend is required:

1. **Pre-build gate (check 2 from `#408`):** run `primr prep` locally for a
   real target, attach the bundle to one target MCP-only host manually, follow
   `HOST_WORKFLOW.md`, and confirm whether the host can produce a complete
   23-section report comparable to a shell-host Zero report. If hosts cannot
   complete or hold the report even with chunking, keep the attach-a-bundle
   documentation route and stop here.
2. **Hermetic transport tests:** stand up a local fixture site at
   `acme.example` (mocked transport, zero live network calls) and verify
   `prep_company` starts a supervised worker, rejects internal/private URLs,
   enforces scopes, records zero model calls, and serves chunked manifest,
   source index, and fenced packet resources cleanly.
3. **A2A parity test:** verify skill registration, scope mapping, and state
   transitions match MCP.

## Resolved Design Decisions

1. **Scope:** `prep_company` uses `RESEARCH_SCOPE` (conservative default in
   `RESEARCH_TOOLS` and `A2A_RESEARCH_SKILLS`; legacy `write` remains supported).
   Bundle manifest and source index metadata resources stay on `READ_SCOPE`,
   while chunked `research_packet.md` reads require `REPORT_SCOPE` and are
   fenced with `fence_untrusted`.
2. **Single-job slot:** `prep_company` reuses `LocalJobSupervisor` and
   `SingleJobStore` (`mode="prep"`) so active collection respects the
   single-job product boundary with no added concurrency or daemon.
3. **Partial bundles:** when zero qualifying pages are collected
   (`bundle_status == "partial"` and `pages_collected == 0`), A2A settles as
   `input-required` (`TASK_STATE_INPUT_REQUIRED`) with coverage warnings and
   bundle URIs; usable bundles settle as `completed`.
4. **Remaining manual gate:** check 2 above (manual 23-section bundle test in a
   target MCP-only host) stays tracked under `#408`.
