---

name: primr-research

version: "1.1.0"

description: "Run and monitor company research through Primr MCP. Use when the user wants a new research run, asks for status, or needs mode selection help before starting."

metadata:

  openclaw:

    requires:

      bins:

        - primr-mcp

      os:

        - linux

        - darwin

        - win32

mcp_server: primr

tools:

  - prep_company

  - estimate_run

  - research_company

  - check_jobs

  - cancel_job

  - wait_for_status_change

  - show_usage

resources:

  - primr://agent/governance

  - primr://research/modes

  - primr://research/status

  - primr://research/next-actions

  - primr://bundle/manifest/by_job/{job_id}

  - primr://bundle/sources/by_job/{job_id}

  - primr://bundle/packet/by_job/{job_id}

  - primr://output/latest

  - primr://output/artifacts

  - primr://output/artifacts/by_job/{job_id}

  - primr://output/qa_summary/by_job/{job_id}

  - primr://output/usage_summary/by_job/{job_id}

  - primr://output/source_summary/by_job/{job_id}

  - primr://output/trace_summary/by_job/{job_id}

  - primr://output/verification_summary/by_job/{job_id}

  - primr://output/calibration_summary/by_job/{job_id}

---



# Primr Research Skill



## Conceptual Framework



Default to Primr Zero for a bare research request. Use the keyless evidence workflow and host allowance described by the primr-zero skill. If unavailable, stop and explain the missing capability. Do not silently switch to provider-backed research.

The following MCP workflow is for explicitly requested provider runs. Before starting, confirm the provider, destination, data, and maximum spend. A configured key or estimate never grants permission. If the requested limit cannot be enforced, stop. Cancellation does not undo provider usage or delete existing artifacts. Report unknown usage as unknown and check the job-specific usage and artifact resources.



Use MCP resources to discover current behavior instead of assuming fixed costs, providers, or defaults from the skill text. `full` is the standard end-to-end workflow, `premium` is the higher-depth option, and `scrape` and `deep` are narrower research modes.



Research runs are async jobs. Start the run, then monitor status until terminal. Standard runs often take 35-50 minutes; premium multi-vendor runs can take 75-120 minutes.



## Operational Capabilities



### 0. Default keyless Primr Zero path (bare requests)



For a bare company-and-URL request without explicit paid intent, call keyless `prep_company` ($0.00 Primr model API spend, no approval token required), monitor via `primr://research/status`, `primr://research/next-actions`, or `check_jobs`, and inspect the completed evidence bundle through `primr://bundle/manifest/by_job/{job_id}`, `primr://bundle/sources/by_job/{job_id}`, `primr://bundle/packet/by_job/{job_id}?chunk=0`, and `skill://primr-zero/SKILL.md`. Never substitute billable `research_company`.



```text

prep_company(company_name="ExampleCo", company_url="https://example.com")

```



### 1. Select a mode (explicit paid runs)



- Read `primr://agent/governance` and `primr://research/modes` before advising on mode selection.

- Use `scrape` for first-party reconnaissance.

- Use `deep` only for an approved external-source scope. Never switch modes after a refusal.

- Use `full` for the default strategic analysis workflow.

- Use `premium` when the user explicitly wants maximum depth.



### 2. Estimate before execution



Always call `estimate_run` before `research_company`, then state that the run incurs real API cost and wait for explicit user approval. Call `show_usage` when cumulative spend or remaining budget context is needed.



```text

estimate_run(company_url="https://example.com", mode="full")

```



### 3. Start and monitor the job



After user approval, call `research_company` and pass both the approved `max_estimated_cost_usd` and the `approval_token` returned by `estimate_run`. Stop if either is unavailable or rejected, then monitor with `wait_for_status_change`, `check_jobs`, `primr://research/next-actions`, or `primr://research/status`. Do not assume the client session will stay attached for the entire run.



```text

research_company(company_name="ExampleCo", company_url="https://example.com", mode="full", max_estimated_cost_usd=1.33, approval_token="<token>")

```



### 3a. Cancellation



- Before start (approval denied or worker never started): no provider work starts; confirm `termination_method` in the `cancel_job` response.

- While running: `cancel_job(job_id=...)` returns `status: "cancelled"` only after the supervised worker exits (`worker_exit_confirmed: true`). Remote provider work may remain unknown when the provider has no cancellation API, so never claim zero charges after launch. Partial artifacts are preserved; check `primr://output/usage_summary/by_job/{job_id}` and `primr://output/artifacts/by_job/{job_id}`.

- If `cancel_job` returns `job_already_terminal` or `cancellation_failed`, report that state directly instead of assuming cancellation succeeded.



### 4. Retrieve results



When the run completes, read `primr://output/artifacts/by_job/{job_id}` first
to inventory artifacts without report body content. Read
`primr://output/qa_summary/by_job/{job_id}` when QA artifacts are attached.
Read `primr://output/usage_summary/by_job/{job_id}` when cost, timing,
approval, or artifact-count metadata is needed.
Read `primr://output/source_summary/by_job/{job_id}` when citation/source
appendix metadata is needed.
Read `primr://output/trace_summary/by_job/{job_id}` when scrape trace health
metadata is needed.
Read `primr://output/verification_summary/by_job/{job_id}` when claim
verification trust score, claim counts, status counts, first-party downgrade
counts, or source-reference counts are needed without raw claims, source URLs,
search queries, explanations, or report body content.
Read `primr://output/calibration_summary/by_job/{job_id}` when
label-calibration counts, inference source-copy counts, evidence-review count
buckets, judge provenance, or judge-agreement metadata is needed without raw
claims, source URLs, evidence reviews, rationales, or report body content.
MCP resource reads are audit-logged with hashed URI/result values and
normalized resource kind, without raw URI query values or resource bodies.
A2A skill calls are audit-logged with hashed message/result payloads, hashed
caller ids, granted scopes, duration, outcome, and job id when present, without
raw message text, task ids, URLs, report paths, raw results, or caller ids.
Read `primr://output/latest` only when the next step needs a report preview.



## Error Handling



- `job_in_progress`: report the existing run and monitor it instead of starting another.

- `cost_cap_required`, `cost_cap_exceeded`, `approval_token_required`, or `invalid_approval_token`: stop, re-run `estimate_run`, and obtain explicit user approval for the updated ceiling; never bypass spend controls.

- `invalid_url` or `ssrf_blocked`: stop. Do not retry, switch modes or use another provider to reach a refused destination.

- `rate_limit_exceeded`: wait for the retry window.

- `api_error`: surface the provider error clearly and recommend diagnostics or user-approved retry.

