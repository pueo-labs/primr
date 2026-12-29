"""Typed, body-free search outcome models and aggregation helpers (#407).

This leaf module owns the pure data model for external web-search outcomes so
callers across the pipeline can distinguish healthy empties from rate limits,
timeouts, circuit-breaker trips, and backend errors without importing the full
search-provider runtime or logging raw query/result text.
"""

from __future__ import annotations

import threading
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

SearchStatus = Literal["ok", "empty", "rate_limited", "timeout", "circuit_open", "error"]

_DEGRADED_SEARCH_STATUSES: frozenset[str] = frozenset(
    {"rate_limited", "timeout", "circuit_open", "error"}
)

_DEGRADED_STATUS_ORDER: tuple[str, ...] = (
    "rate_limited",
    "timeout",
    "circuit_open",
    "error",
)


@dataclass(frozen=True)
class SearchOutcome:
    """Typed outcome for a single search query or connectivity probe."""

    status: SearchStatus
    results: list[dict[str, Any]]
    count: int
    engines: tuple[str, ...] = ()
    model_written_count: int = 0
    error: str | None = None

    @property
    def is_degraded(self) -> bool:
        return self.status in _DEGRADED_SEARCH_STATUSES


@dataclass
class SearchOutcomeSummary:
    """Thread-safe, body-free aggregate of typed search outcomes for one run."""

    counts_by_status: dict[str, int] = field(default_factory=dict)
    engines_used: list[str] = field(default_factory=list)
    total_queries: int = 0
    degraded_queries: int = 0
    model_written_hits: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def record(self, outcome: SearchOutcome) -> None:
        with self._lock:
            self.total_queries += 1
            self.counts_by_status[outcome.status] = self.counts_by_status.get(outcome.status, 0) + 1
            if outcome.is_degraded:
                self.degraded_queries += 1
            self.model_written_hits += outcome.model_written_count
            for eng in outcome.engines:
                if eng and eng not in self.engines_used:
                    self.engines_used.append(eng)

    def degraded_summary(self) -> str:
        with self._lock:
            parts = [
                f"{status}={count}"
                for status in _DEGRADED_STATUS_ORDER
                if (count := self.counts_by_status.get(status, 0)) > 0
            ]
        return ", ".join(parts)

    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            return {
                "total_queries": self.total_queries,
                "degraded_queries": self.degraded_queries,
                "counts_by_status": dict(self.counts_by_status),
                "engines_used": list(self.engines_used),
                "model_written_hits": self.model_written_hits,
            }

    @classmethod
    def merge_dicts(cls, *summaries: Any) -> dict[str, Any]:
        """Merge serialized outcome summaries into one body-free aggregate."""
        total_queries = 0
        degraded_queries = 0
        model_written_hits = 0
        counts_by_status: dict[str, int] = {}
        engines_used: list[str] = []

        for raw in summaries:
            if not isinstance(raw, Mapping):
                continue
            total_queries += int(raw.get("total_queries") or 0)
            degraded_queries += int(raw.get("degraded_queries") or 0)
            model_written_hits += int(raw.get("model_written_hits") or 0)
            raw_counts = raw.get("counts_by_status")
            if isinstance(raw_counts, Mapping):
                for status, count in raw_counts.items():
                    n = int(count or 0)
                    if n > 0:
                        counts_by_status[str(status)] = counts_by_status.get(str(status), 0) + n
            raw_engines = raw.get("engines_used")
            if isinstance(raw_engines, list | tuple):
                for eng in raw_engines:
                    eng_s = str(eng)
                    if eng_s and eng_s not in engines_used:
                        engines_used.append(eng_s)

        return {
            "total_queries": total_queries,
            "degraded_queries": degraded_queries,
            "counts_by_status": counts_by_status,
            "engines_used": engines_used,
            "model_written_hits": model_written_hits,
        }


def format_degraded_search_counts(summary: Any) -> str:
    """Format non-zero degraded status counts from a summary or serialized dict."""
    if isinstance(summary, SearchOutcomeSummary):
        return summary.degraded_summary()
    if not isinstance(summary, Mapping):
        return ""
    counts = summary.get("counts_by_status")
    if not isinstance(counts, Mapping):
        return ""
    parts = [
        f"{status}={int(count)}"
        for status in _DEGRADED_STATUS_ORDER
        if (count := int(counts.get(status) or 0)) > 0
    ]
    return ", ".join(parts)
