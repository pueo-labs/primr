"""
Shared polling execution helpers for Deep Research interactions.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
import typing
from collections.abc import Awaitable, Callable
from typing import Any

TERMINAL_STATUSES = {
    "completed",
    "failed",
    "error",
    "cancelled",
    "canceled",
    "expired",
    "incomplete",
    "budget_exceeded",
    "requires_action",
    "requires_continuation",
    "idle",
}


def extract_interaction_error(interaction: Any) -> str:
    """Extract failure detail from google-genai Interaction ``errors`` or ``error``."""
    errors = getattr(interaction, "errors", None)
    if errors:
        if isinstance(errors, (list, tuple)):
            parts = [str(item) for item in errors if item is not None]
            if parts:
                return "; ".join(parts)
        return str(errors)
    error = getattr(interaction, "error", None)
    if error:
        return str(error)
    status = getattr(interaction, "status", None)
    return f"status={status}" if status else "Unknown error"


NO_AUTOMATIC_RETRY_MESSAGE = (
    "Research stopped without an automatic retry. Check pending jobs before starting another run."
)


class AcceptedInteractionError(RuntimeError):
    """Polling failed after the provider accepted a background interaction."""

    def __init__(self, interaction_id: str, cause: Exception) -> None:
        super().__init__(
            f"Interaction {interaction_id} was accepted but its current state is uncertain: {cause}"
        )
        self.interaction_id = interaction_id


def report_no_retry_failure(
    error: Exception,
    *,
    logger: logging.Logger,
    on_progress: Callable[[Any], None] | None,
    build_progress: Callable[[str], Any],
) -> None:
    """Expose a terminal failure without creating a duplicate provider job."""
    logger.error(
        "Resilient Deep Research failed; refusing to start a second interaction: %s",
        error,
    )
    if on_progress:
        on_progress(build_progress(NO_AUTOMATIC_RETRY_MESSAGE))


async def run_resilient_without_duplicate(
    research: Callable[..., Awaitable[Any]],
    *,
    logger: logging.Logger,
    notify_progress: Callable[[Any], None] | None,
    build_progress: Callable[[str], Any],
    **research_arguments: Any,
) -> Any:
    """Run one provider interaction and fail closed if its state is uncertain."""
    try:
        logger.info("Using resilient streaming mode for Deep Research")
        return await research(**research_arguments)
    except Exception as error:
        report_no_retry_failure(
            error,
            logger=logger,
            on_progress=notify_progress,
            build_progress=build_progress,
        )
        raise


def is_transient_poll_error(error: Exception | str) -> bool:
    """Classify transient polling errors that should be retried."""
    error_str = str(error).lower()
    return any(
        pattern in error_str
        for pattern in (
            "429",
            "500",
            "502",
            "503",
            "504",
            "internal server error",
            "bad gateway",
            "service unavailable",
            "gateway timeout",
            "connection",
            "timeout",
        )
    )


async def poll_interaction_until_terminal(
    *,
    get_interaction: typing.Callable[[str], Any],
    interaction_id: str,
    timeout_seconds: float,
    max_poll_errors: int,
    poll_interval_for_elapsed: typing.Callable[[float], float],
    on_poll: typing.Callable[[Any, float], None] | None = None,
    on_transient_retry: typing.Callable[[int, int, float, Exception], None] | None = None,
    build_timeout_error: typing.Callable[[float], Exception],
    build_poll_error: typing.Callable[[Exception], Exception],
) -> tuple[Any, float]:
    """
    Poll an interaction until a terminal status is reached.

    Returns:
        Tuple of (terminal_interaction, elapsed_seconds).
    """
    start_time = time.time()
    consecutive_poll_errors = 0

    while True:
        elapsed = time.time() - start_time
        if elapsed > timeout_seconds:
            raise build_timeout_error(elapsed)

        try:
            interaction = get_interaction(interaction_id)
            consecutive_poll_errors = 0
        except Exception as e:
            if is_transient_poll_error(e) and consecutive_poll_errors < max_poll_errors:
                consecutive_poll_errors += 1
                wait_time = 10 * consecutive_poll_errors
                if on_transient_retry:
                    on_transient_retry(consecutive_poll_errors, max_poll_errors, wait_time, e)
                await asyncio.sleep(wait_time)
                continue
            raise build_poll_error(e) from e

        if on_poll is not None:
            on_poll(interaction, elapsed)

        status = str(getattr(interaction, "status", "")).lower()
        if status in TERMINAL_STATUSES:
            return interaction, elapsed

        await asyncio.sleep(poll_interval_for_elapsed(elapsed))


def validate_polling_preflight(
    query: str,
    api_key: str | None,
    context_files: list[str] | None,
    priority_urls: list[str] | None,
) -> list[str]:
    """Validate polling-mode deep research inputs before calling provider APIs."""
    errors: list[str] = []
    if not query or not query.strip():
        errors.append("Research query cannot be empty")
    if not api_key:
        errors.append("No API key configured")

    for file_path in context_files or []:
        if not os.path.exists(file_path):
            errors.append(f"Context file not found: {file_path}")
        elif not os.path.isfile(file_path):
            errors.append(f"Context path is not a file: {file_path}")
        elif os.path.getsize(file_path) == 0:
            errors.append(f"Context file is empty: {file_path}")
        else:
            try:
                with open(file_path, "rb") as test_file:
                    test_file.read(1)
            except Exception as e:
                errors.append(f"Cannot read context file {file_path}: {e}")

    for url in priority_urls or []:
        if not url.startswith(("http://", "https://")):
            errors.append(f"Invalid URL format: {url}")
    return errors


def append_priority_urls(prompt: str, priority_urls: list[str] | None) -> str:
    """Append up to five priority URLs to a Deep Research prompt."""
    if not priority_urls:
        return prompt
    url_context = "\n\nPriority Sources (analyze these first):\n"
    url_context += "".join(f"- {url}\n" for url in priority_urls[:5])
    return prompt + url_context


def format_polling_progress_update(
    elapsed: float,
    phase: str,
    last_phase: str | None,
    last_progress_time: float,
) -> tuple[str | None, str | None, float]:
    """Return ``(message, updated_last_phase, updated_last_progress_time)``."""
    phase_changed = last_phase != phase
    time_for_update = (elapsed - last_progress_time) >= 60
    if not (phase_changed or time_for_update):
        return None, last_phase, last_progress_time

    mins = int(elapsed // 60)
    secs = int(elapsed % 60)
    time_str = f"{mins}m {secs}s" if mins > 0 else f"{secs}s"
    message = f"{phase} ({time_str})" if phase_changed else f"  {phase}..."
    return message, phase, elapsed


def compute_report_completion_metrics(
    final_words: int,
    target_pages: int,
    successful_sections: int,
    total_sections: int,
    required_sections: int,
) -> tuple[int, bool, bool, str | None]:
    """Compute final page count, target attainment, success flag, and error message."""
    final_pages = max(1, round(final_words / 500)) if final_words else 0
    target_words = target_pages * 500
    target_floor_words = max(1, round(target_words * 0.8))
    target_attained = final_words >= target_floor_words
    success = successful_sections >= required_sections
    error = None if success else f"only {successful_sections}/{total_sections} sections completed"
    return final_pages, target_attained, success, error


def compute_partial_report_metrics(partial_content: str, target_pages: int) -> tuple[int, bool]:
    """Compute approximate page count and attainment for a partial report."""
    partial_words = len(partial_content.split())
    partial_pages = max(1, round(partial_words / 500)) if partial_words else 0
    target_attained = partial_words >= max(1, round(target_pages * 500 * 0.8))
    return partial_pages, target_attained
