---

name: primr-qa

version: "1.1.0"

description: "Review Primr outputs and diagnose integration issues. Use when the user wants report quality assessment, output review, or system health checks."

metadata:

  openclaw:

    requires:

      bins:

        - primr-mcp

      env:

        - XAI_API_KEY

        - GEMINI_API_KEY

      os:

        - linux

        - darwin

        - win32

mcp_server: primr

tools:

  - run_qa

  - doctor

resources:

  - primr://output/artifacts/by_job/{job_id}

  - primr://output/qa_summary/by_job/{job_id}

  - primr://output/latest

  - primr://config

---



# Primr QA Skill



## Conceptual Framework



Use QA to judge research usefulness and trustworthiness, not just formatting. Use diagnostics when the failure is operational rather than editorial.



`doctor` and `primr://config` are read-only and keyless. `run_qa` may incur real API cost depending on the configured QA path; check `primr://output/qa_summary/by_job/{job_id}` first for attached QA metadata at $0, state that `run_qa` may incur API charges, and confirm user approval before running it. A configured key never grants permission.



This skill should stay close to MCP outputs. Avoid embedding fixed provider assumptions in the skill body.



## Operational Capabilities



### 1. Run quality assessment



Read `primr://output/artifacts/by_job/{job_id}` and `primr://output/qa_summary/by_job/{job_id}` first when a job ID is known, or `primr://output/latest` when no path is specified, then confirm approval before calling `run_qa` on the concrete report file.



```text

run_qa(report_path="output/exampleco/report.md")

```



### 2. Run diagnostics



Call `doctor` when the issue looks like environment, API, or runtime configuration rather than report quality.



### 3. Interpret results



Focus on factual gaps, weak evidence, and thin strategic interpretation before cosmetic issues.



## Error Handling



- `path_traversal_blocked` or policy refusal: stop. Do not retry with alternate paths or bypass workspace boundaries.

- `report_not_found`: confirm the exact path via `primr://output/artifacts/by_job/{job_id}` or `primr://output/latest`.

- QA failures: run `doctor` and confirm the report path.

- Low scores: identify the weakest sections and recommend one next action.

- Config issues: use `primr://config` and `doctor` to explain what is missing.

