/**
 * TypeScript adapter for parsing primr://research/status resource.
 * 
 * This adapter transforms raw MCP resource responses into structured
 * summaries suitable for the Open Claw agent.
 * 
 * Requirements: FR-4.1, FR-4.2, FR-4.3
 */

// Type definitions matching Primr MCP types
interface ResearchStatus {
  status: "idle" | "in_progress" | "completed" | "failed" | "cancelled";
  job_id?: string | null;
  job_kind?: string | null;
  company_name?: string | null;
  company_url?: string | null;
  mode?: "prep" | "scrape" | "deep" | "full" | "premium" | null;
  progress?: number | null;
  stage_progress_percent?: number | null;
  percent?: number | null;
  current_stage?: string | null;
  started_at?: string | null;
  start_time?: string | null;
  completed_at?: string | null;
  completion_time?: string | null;
  error_message?: string | null;
  error_type?: string | null;
  error_code?: string | null;
  error_source?: string | null;
  possibly_stuck?: boolean;
  artifacts?: string[] | null;
  output_paths?: string[] | null;
}

const VALID_STATUSES = new Set([
  "idle",
  "in_progress",
  "completed",
  "failed",
  "cancelled",
]);

function isPrepJob(status: ResearchStatus): boolean {
  if (status.mode === "prep" || status.job_kind === "prep") {
    return true;
  }
  const paths = status.output_paths ?? status.artifacts ?? [];
  return paths.some(
    (entry) =>
      typeof entry === "string" &&
      /(?:^|[/\\])prep_manifest\.json$/i.test(entry.trim()),
  );
}

// Output contract per design document
interface StatusSummary {
  status: "success" | "error";
  summary: string;
  action_required?: string;
  details: ResearchStatus;
}

interface ErrorOutput {
  status: "error";
  message: string;
  code?: string;
  action_required?: string;
}

/**
 * Build a human-readable summary for each status type.
 */
function buildSummary(status: ResearchStatus): string {
  switch (status.status) {
    case "idle":
      return "No active research job. Ready to start new research.";
    
    case "in_progress": {
      const resolvedProgress =
        status.stage_progress_percent ?? status.percent ?? status.progress;
      const progress =
        resolvedProgress !== undefined && resolvedProgress !== null
          ? `${resolvedProgress}%`
          : "unknown";
      const stage = status.current_stage || "processing";
      const company = status.company_name || "unknown company";
      return `Researching ${company}: ${progress} complete (${stage})`;
    }
    
    case "completed": {
      const company = status.company_name || "unknown company";
      const artifacts = status.output_paths?.length ?? status.artifacts?.length ?? 0;
      return `Research complete for ${company}. ${artifacts} artifact(s) generated.`;
    }
    
    case "failed": {
      const company = status.company_name || "unknown company";
      const error = status.error_message || "Unknown error";
      return `Research failed for ${company}: ${error}`;
    }
    
    case "cancelled": {
      const jobId = typeof status.job_id === "string" ? status.job_id.trim() : "";
      const retainedCount = status.output_paths?.length ?? status.artifacts?.length ?? 0;
      const retainedNote =
        retainedCount > 0 ? ` ${retainedCount} retained artifact(s) reported.` : "";
      const resourceNote = jobId
        ? ` Check primr://output/usage_summary/by_job/${jobId} and primr://output/artifacts/by_job/${jobId}.`
        : " Check job usage and retained artifacts.";
      return status.started_at || status.start_time
        ? `Research cancelled after starting. Charges may have accrued.${retainedNote}${resourceNote}`
        : `Research cancelled. Start and billing are unconfirmed.${retainedNote}${resourceNote}`;
    }
    
    default:
      return `Unknown status: ${(status as ResearchStatus).status}`;
  }
}

/**
 * Detect if job is possibly stuck and suggest action.
 */
function detectPossiblyStuck(status: ResearchStatus): string | undefined {
  if (status.status === "in_progress" && status.possibly_stuck) {
    return "Job appears stuck. Check job usage before deciding whether to cancel.";
  }
  
  // Additional heuristic: in_progress for >60 minutes without progress update
  const startedAt = status.started_at || status.start_time;
  const progressVal =
    status.stage_progress_percent ?? status.percent ?? status.progress;
  if (status.status === "in_progress" && startedAt) {
    const startTime = new Date(startedAt).getTime();
    const now = Date.now();
    const elapsedMinutes = (now - startTime) / (1000 * 60);
    
    if (elapsedMinutes > 60 && (progressVal === undefined || progressVal === null || progressVal < 10)) {
      return "Job has been running for over 60 minutes with minimal progress. Consider checking logs or cancelling.";
    }
  }
  
  return undefined;
}

/**
 * Get suggested action for failed status.
 */
function getFailureAction(status: ResearchStatus): string | undefined {
  if (status.status !== "failed") return undefined;
  
  const error = [status.error_type, status.error_code, status.error_message]
    .filter(Boolean)
    .join(" ")
    .toLowerCase();
  
  if (/ssrf|blocked|invalid[_ ]url|denied|refus|policy|forbidden|insufficient_scope/.test(error)) {
    return "Stop. Respect the policy refusal. Do not retry or switch routes.";
  }

  if (
    /cost_cap_required|cost_cap_exceeded|approval_token_required|invalid_approval_token|invalid_cost_cap|budget_exceeded|run_budget_exceeded/.test(
      error,
    )
  ) {
    return "Stop. Re-estimate and obtain explicit user approval within the budget ceiling before any new run.";
  }
  
  if (error.includes("api") || error.includes("rate limit")) {
    return "Check diagnostics and usage. Confirm approval and remaining budget before any retry.";
  }
  
  if (error.includes("timeout")) {
    return "Request timed out. Check the job state and usage before considering further work.";
  }
  
  return "Stop and review the error and job usage.";
}

/**
 * Main entry point: parse status and return structured summary.
 */
function processStatus(input: string): void {
  try {
    const parsed = JSON.parse(input);

    // Validate parsed input is a non-null object (not array, number, string, etc.)
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
      throw new Error("Input must be a JSON object, got " + (Array.isArray(parsed) ? "array" : typeof parsed));
    }

    if (typeof parsed.status !== "string" || !VALID_STATUSES.has(parsed.status)) {
      const errorOutput: ErrorOutput = {
        status: "error",
        message: `Invalid or missing status field: ${JSON.stringify(parsed.status)}`,
        code: "INVALID_STATUS",
        action_required: "Check that primr://research/status returns a supported job status.",
      };
      console.error(JSON.stringify(errorOutput, null, 2));
      process.exit(1);
    }

    const status: ResearchStatus = parsed;

    const summary = buildSummary(status);
    const stuckAction = detectPossiblyStuck(status);
    const failureAction = getFailureAction(status);
    
    const output: StatusSummary = {
      status: "success",
      summary,
      details: status,
    };
    
    // Add action_required if applicable
    if (stuckAction) {
      output.action_required = stuckAction;
    } else if (failureAction) {
      output.action_required = failureAction;
    } else if (status.status === "completed") {
      const jobId = typeof status.job_id === "string" ? status.job_id.trim() : "";
      if (isPrepJob(status)) {
        output.action_required = jobId
          ? `Read primr://bundle/manifest/by_job/${jobId}, primr://bundle/sources/by_job/${jobId}, primr://bundle/packet/by_job/${jobId}?chunk=0, and skill://primr-zero/SKILL.md for this prep job.`
          : "Read primr://bundle/manifest/by_job/{job_id} and skill://primr-zero/SKILL.md for this prep job. Confirm the ID first if missing.";
      } else {
        output.action_required = jobId
          ? `Use primr://output/artifacts/by_job/${jobId} and primr://output/usage_summary/by_job/${jobId} for this job only.`
          : "Use primr://output/artifacts/by_job/{job_id} for this job only. Confirm the ID first if missing.";
      }
    }
    
    // Output to stdout (valid JSON only)
    console.log(JSON.stringify(output, null, 2));
    
  } catch (error) {
    const errorOutput: ErrorOutput = {
      status: "error",
      message: error instanceof Error ? error.message : "Unknown error parsing status",
      code: "PARSE_ERROR",
      action_required: "Check that primr://research/status returns valid JSON.",
    };
    
    // Error output to stderr
    console.error(JSON.stringify(errorOutput, null, 2));
    process.exit(1);
  }
}

// Read from stdin or command line argument
const input = process.argv[2] || "";

if (!input && process.stdin.isTTY === false) {
  // Read from stdin
  let data = "";
  process.stdin.setEncoding("utf8");
  process.stdin.on("data", (chunk) => { data += chunk; });
  process.stdin.on("end", () => { processStatus(data); });
} else if (input) {
  processStatus(input);
} else {
  const errorOutput: ErrorOutput = {
    status: "error",
    message: "No input provided. Pass JSON as argument or pipe to stdin.",
    code: "NO_INPUT",
  };
  console.error(JSON.stringify(errorOutput, null, 2));
  process.exit(1);
}
