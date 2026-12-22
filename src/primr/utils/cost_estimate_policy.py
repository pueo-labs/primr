"""Small presentation policies shared by Primr cost estimates.

Token and provider arithmetic remains in ``cost_estimator``. These helpers own
only additive duration and disclosure text, keeping the calculator focused and
making the same wording reusable across standard and fast estimate paths.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime

# Conservative token shape + grounding surcharge for one grounded lite vendor
# AI-news brief (active Pro model + one live Google Search grounding request).
LITE_VENDOR_REFRESH_OVERHEAD: dict[str, int | float] = {
    "input_tokens": 8_000,
    "output_tokens": 12_000,
    "grounding_cost_usd": 0.035,
    "duration_min": 1,
    "duration_max": 2,
}


def lite_vendor_refresh_unit_cost() -> float:
    """Return the conservative planning cost for one grounded-lite vendor refresh."""
    from primr.config.models import PrimrModels

    token_cost = PrimrModels.calculate_cost_conservative(
        PrimrModels.PRO_MODEL,
        int(LITE_VENDOR_REFRESH_OVERHEAD["input_tokens"]),
        int(LITE_VENDOR_REFRESH_OVERHEAD["output_tokens"]),
    )
    return round(token_cost + float(LITE_VENDOR_REFRESH_OVERHEAD["grounding_cost_usd"]), 6)


def deep_path_hiring_overhead(mode: str) -> tuple[int, int, list[str]]:
    """Return duration deltas and disclosure for deep-path hiring signals."""

    if mode not in ("deep-research", "complete"):
        return 0, 0, []
    return (
        1,
        2,
        [
            "Hiring signals via ATS / careers page (~$0.01 on the routed utility model, "
            "+1-2 min; skip with PRIMR_SKIP_HIRING_SIGNALS=1)"
        ],
    )


def strategy_type_notes(priced: Sequence[str], unavailable: Sequence[str]) -> list[str]:
    """Return disclosures for generated and runtime-skipped strategy types."""

    notes: list[str] = []
    if priced:
        notes.append(f"Strategy documents included: {', '.join(priced)}")
    if unavailable:
        notes.append(
            "Strategy type(s) not generated in this mode (the run will skip them): "
            + ", ".join(unavailable)
        )
    return notes


def vendor_refresh_duration_suffix(refresh_tasks: int) -> str:
    """Describe separately priced vendor-refresh work in a duration label."""

    return f" + {refresh_tasks} vendor research refresh task(s)" if refresh_tasks else ""


def vendor_refresh_notes(refresh_tasks: int, *, lite: bool = False) -> list[str]:
    """Return the estimate disclosure for explicit vendor-refresh work."""
    if not refresh_tasks:
        return []
    if lite:
        return [
            f"Includes {refresh_tasks} explicitly requested vendor research refresh task(s) "
            "(grounded lite)"
        ]
    return [f"Includes {refresh_tasks} explicitly requested vendor research refresh task(s)"]


def cache_write_estimate_notes(
    model_names: Sequence[str | None], today: date | None = None, *, dr_tasks: int = 0
) -> list[str]:
    """Disclose published write-price allowances without claiming exact billing."""
    from primr.config.models import PrimrModels

    effective = today or datetime.now(UTC).date()
    notes: list[str] = []
    if any(
        (config := PrimrModels.get_model_config(name)) is not None
        and config.write_ceiling(tier_applied=False, pricing_date=effective) is not None
        for name in model_names
        if name is not None
    ):
        notes.append(
            "Input estimates include published cache-write price ceilings; actual provider billing can be lower."
        )
    notes.extend(deep_research_cache_write_notes(dr_tasks, today=effective))
    return notes


def deep_research_cache_write_notes(dr_tasks: int, today: date | None = None) -> list[str]:
    """Disclose Gemini 4 cache-write billing uncertainty on Deep Research agent calls."""
    if dr_tasks <= 0:
        return []
    effective = today or datetime.now(UTC).date()
    if effective >= date(2027, 1, 12):
        return [
            "Deep Research agent calls cannot send cache_control; paid Gemini 4 "
            "cache-write billing (1.25x input) may apply unless exempt."
        ]
    return [
        "Starting 2027-01-12, paid Gemini 4 cache writes (1.25x input) may apply to "
        "Deep Research agent calls (which cannot send cache_control) unless exempt."
    ]


def scheduled_price_change_notes(
    model_names: Sequence[str | None], today: date | None = None
) -> list[str]:
    """Disclose published rate and cache-write changes effective after today."""
    from primr.config.models import PrimrModels

    effective = today or datetime.now(UTC).date()
    notes: list[str] = []
    for name in dict.fromkeys(name for name in model_names if name is not None):
        config = PrimrModels.get_model_config(name)
        if config is None:
            continue
        if (
            config.price_change_date is not None
            and config.price_change_date > effective
            and config.cost_per_1m_input_tokens_after is not None
            and config.cost_per_1m_output_tokens_after is not None
            and (
                config.cost_per_1m_input_tokens_after != config.cost_per_1m_input_tokens
                or config.cost_per_1m_output_tokens_after != config.cost_per_1m_output_tokens
            )
        ):
            notes.append(
                f"{config.display_name} rates change on {config.price_change_date.isoformat()} "
                f"to ${config.cost_per_1m_input_tokens_after:g}/"
                f"${config.cost_per_1m_output_tokens_after:g} per 1M tokens; "
                "this estimate uses today's rates, so re-estimate after that date."
            )
        if (
            config.write_ceiling_change_date is not None
            and config.write_ceiling_change_date > effective
            and config.cost_per_1m_input_tokens_write_ceiling_scheduled is not None
        ):
            notes.append(
                f"{config.display_name} cache writes start billing on "
                f"{config.write_ceiling_change_date.isoformat()} at up to "
                f"${config.cost_per_1m_input_tokens_write_ceiling_scheduled:g} per 1M input "
                "tokens unless opted out; re-estimate on or after that date."
            )
    return notes
