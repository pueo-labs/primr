"""Per-run cost ceiling for the research pipeline (``--budget`` flag).

Activates the existing :class:`~primr.agentic.cost_guard.CostGuardHook` accounting
for standard (non-orchestrated) runs. The CLI sets a budget before
``perform_research`` starts. Supported execution paths sync actual session
spend into it at optional-stage checkpoints and skip those stages once the
ceiling is reached. Required provider tasks that expose no mid-flight spend
state remain pre-flight estimate-gated.

The budget is process-global because a primr process runs one research job at
a time (single-job model).
"""

from __future__ import annotations

import threading
from math import isfinite

from primr.agentic.cost_guard import CostGuardHook
from primr.utils.logging_config import get_logger

logger = get_logger("utils.run_budget")


class RunBudget:
    """A per-run cost ceiling backed by ``CostGuardHook`` accounting.

    The pipeline reports *absolute* session spend (recomputed from token
    counters at each checkpoint), so :meth:`sync_spend` replaces the spent
    total rather than incrementing it.
    """

    def __init__(self, max_cost_usd: float, *, baseline_spend_usd: float = 0.0) -> None:
        if not isfinite(max_cost_usd) or max_cost_usd <= 0:
            raise ValueError(f"Run budget must be a finite positive number, got {max_cost_usd}")
        if not isfinite(baseline_spend_usd) or baseline_spend_usd < 0:
            raise ValueError(
                f"Run budget baseline must be a finite non-negative number, got {baseline_spend_usd}"
            )
        self._baseline_spend_usd = float(baseline_spend_usd)
        self._hook = CostGuardHook(max_cost_usd=max_cost_usd)

    @property
    def max_cost(self) -> float:
        return self._hook.max_cost

    @property
    def spent(self) -> float:
        return self._hook.spent

    @property
    def remaining(self) -> float:
        return self._hook.remaining

    def sync_spend(self, total_spent_usd: float) -> None:
        """Set the absolute spend observed so far (idempotent per checkpoint).

        Atomic single write: checkpoints run concurrently from strategy vendor
        threads, and a reset-then-record pair could interleave to double the
        recorded spend and falsely skip stages that had headroom.
        """
        delta = max(0.0, float(total_spent_usd) - self._baseline_spend_usd)
        self._hook.set_spent(delta)

    def exceeded(self) -> bool:
        """True when spend has reached or passed the ceiling."""
        return self.remaining <= 0.0

    def would_exceed(self, estimated_next_cost_usd: float) -> bool:
        """True when spending ``estimated_next_cost_usd`` more would reach or pass the ceiling.

        Uses ``>=`` to stay consistent with ``exceeded()`` (``remaining <= 0``):
        landing exactly on the ceiling counts as exceeded for both.
        """
        return self.spent + max(0.0, estimated_next_cost_usd) >= self.max_cost

    def as_hook(self) -> CostGuardHook:
        """Return the CostGuardHook this budget accounts through.

        Orchestrated runs register this hook so PRE_TOOL_USE checks the same
        spent total that ``sync_spend`` checkpoints update. A second, unbound
        CostGuardHook would never see recorded spend.
        """
        return self._hook


_active_budget: RunBudget | None = None
_budget_lock = threading.Lock()


def set_run_budget(max_cost_usd: float, *, baseline_spend_usd: float = 0.0) -> RunBudget:
    """Activate a budget for the upcoming run. Returns the budget object."""
    global _active_budget
    budget = RunBudget(max_cost_usd, baseline_spend_usd=baseline_spend_usd)
    with _budget_lock:
        _active_budget = budget
    logger.info("Run budget set: $%.2f", max_cost_usd)
    return budget


def get_run_budget() -> RunBudget | None:
    """Return the active run budget, or None when no ``--budget`` was given."""
    with _budget_lock:
        return _active_budget


def clear_run_budget() -> None:
    """Deactivate the run budget (call in a finally block after the run)."""
    global _active_budget
    with _budget_lock:
        _active_budget = None


def prepare_company_run_budget(max_cost_usd: float | None = None) -> None:
    """Reset session usage and configure the optional per-company run budget."""
    from primr.ai.client import reset_run_usage_accounting

    clear_run_budget()
    reset_run_usage_accounting()
    if max_cost_usd is not None:
        set_run_budget(max_cost_usd)


def observed_session_usage() -> dict[str, float | int]:
    """Current actual LLM spend, token totals, and call count for this process.

    Aggregates per-model xAI/cross-provider session usage plus both Gemini
    accounting seams (legacy AIClient and direct provider ledger).
    """
    from primr.ai.grok_client import get_grok_session_usage_by_model
    from primr.config.models import PrimrModels

    usage_by_model = get_grok_session_usage_by_model()
    grok_cost = 0.0
    total_input = 0
    total_output = 0
    total_calls = 0
    for model_name, tokens in usage_by_model.items():
        cost_model = (
            model_name if PrimrModels.get_model_config(model_name) else PrimrModels.GROK_MODEL
        )
        grok_cost += PrimrModels.calculate_recorded_cost(cost_model, tokens)[0]
        total_input += int(tokens.get("input_tokens", 0) or 0)
        total_output += int(tokens.get("output_tokens", 0) or 0)
        total_calls += int(tokens.get("call_count", tokens.get("calls", 0)) or 0)

    from primr.ai.client import get_client

    try:
        client_usage = get_client().get_usage_summary()
        flash_cost = float(client_usage.get("total_cost", 0.0) or 0.0)
        total_input += int(client_usage.get("total_input_tokens", 0) or 0)
        total_output += int(client_usage.get("total_output_tokens", 0) or 0)
        total_calls += int(client_usage.get("call_count", client_usage.get("api_calls", 0)) or 0)
    except Exception:
        flash_cost = 0.0

    # Direct Gemini SDK calls record through the provider seam rather than the
    # legacy AIClient. Accordion section writes and a few compatibility paths
    # use this route, so omitting it turns their runtime budget into a paper
    # ceiling even though their response usage was recorded correctly.
    from primr.ai.gemini_usage import get_usage_by_model

    provider_cost = 0.0
    for model_name, direct_tokens in get_usage_by_model().items():
        cost_model = (
            model_name if PrimrModels.get_model_config(model_name) else PrimrModels.FLASH_MODEL
        )
        provider_cost += PrimrModels.calculate_recorded_cost(cost_model, direct_tokens)[0]
        total_input += int(direct_tokens.get("input_tokens", 0) or 0)
        total_output += int(direct_tokens.get("output_tokens", 0) or 0)
        total_calls += int(direct_tokens.get("call_count", 0) or 0)

    # Provider instances also accumulate per-call usage, but every chat path
    # already mirrors that call into one of the ledgers above. Summing the
    # instance counters as well priced each call twice, once at the exact
    # billed cost and again at the registry ceiling, so runs reported about
    # double their real spend and budget checkpoints tripped early.
    return {
        "total_cost": grok_cost + flash_cost + provider_cost,
        "total_input_tokens": total_input,
        "total_output_tokens": total_output,
        "call_count": total_calls,
    }


def observed_session_spend() -> float:
    """Current actual LLM spend for this process, in USD."""
    return float(observed_session_usage()["total_cost"])


def skip_stage_if_over_budget(spent_usd: float, stage_label: str) -> bool:
    """Sync absolute spend into the active budget and report whether to skip.

    Shared checkpoint for optional, expensive fast-mode stages. Returns True
    (and emits the warn + structured log) when a budget is active and the
    ceiling is reached, so the caller can skip the stage rather than overrun
    ``--budget``.
    """
    budget = get_run_budget()
    if budget is None:
        return False
    budget.sync_spend(spent_usd)
    if not budget.exceeded():
        return False

    from primr.utils.console import console
    from primr.utils.observability import log_structured

    console.warn(
        f"Run budget ${budget.max_cost:.2f} reached "
        f"(~${spent_usd:.2f} spent); skipping {stage_label}"
    )
    log_structured(
        "warning",
        f"Run budget reached; {stage_label} skipped",
        budget_usd=budget.max_cost,
        spent_usd=round(spent_usd, 4),
    )
    return True


def skip_stage_if_cost_would_exceed(
    spent_usd: float,
    estimated_next_cost_usd: float,
    stage_label: str,
) -> bool:
    """Skip a discrete paid task when the active budget cannot cover it."""

    budget = get_run_budget()
    if budget is None:
        return False
    budget.sync_spend(spent_usd)
    if not budget.would_exceed(estimated_next_cost_usd):
        return False

    from primr.utils.console import console
    from primr.utils.observability import log_structured

    console.warn(
        f"Run budget ${budget.max_cost:.2f} cannot cover {stage_label} "
        f"(~${spent_usd:.2f} spent, ~${estimated_next_cost_usd:.2f} next); skipping"
    )
    log_structured(
        "warning",
        f"Run budget cannot cover {stage_label}; task skipped",
        budget_usd=budget.max_cost,
        spent_usd=round(spent_usd, 4),
        estimated_next_cost_usd=round(max(0.0, estimated_next_cost_usd), 4),
    )
    return True
