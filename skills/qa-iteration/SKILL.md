---
name: qa-iteration
description: "Assess and improve Primr output quality. Use when the user asks to review, grade, refine, or troubleshoot a report or strategy document."
metadata:
  version: "1.1.0"
  mcp-server: primr
  tools: "run_qa estimate_strategy generate_strategy"
  resources: "primr://output/qa_summary/by_job/{job_id} primr://output/latest primr://strategies/available"
---



# QA Iteration



## Purpose



Use this skill after research or strategy generation to evaluate output quality and identify the next corrective action.



## Workflow



1. Read `primr://output/qa_summary/by_job/{job_id}` first when a job ID is known, or `primr://output/latest` when the user does not specify a path.

2. Note that `run_qa` may incur real API cost depending on the configured QA path; obtain explicit user approval before running `run_qa` on the concrete report path.

3. Summarize the weakest sections first.

4. If the user wants a different deliverable rather than a rewrite, read `primr://strategies/available`, call `estimate_strategy`, get explicit user approval, and pass both `max_estimated_cost_usd` and `approval_token` to `generate_strategy`. A configured key or estimate never grants permission.



## Operating Rules



- Treat QA as a decision aid, not a final verdict.

- Prioritize factual gaps, missing citations, and thin strategic interpretation.

- Do not recommend regeneration until you can explain what is weak.

- Keep the follow-up action specific: rerun research, generate a strategy, or revise the report.



## Example



```text

run_qa(report_path="output/exampleco/report.md")

```

