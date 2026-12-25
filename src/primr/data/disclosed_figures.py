"""Keyless SEC XBRL companyfacts collector for disclosed financial anchors (#406).

Keeps ``fallback_sources.py`` at its line ceiling and enforces three guardrails:
1. Domain-anchored identity first (Wikidata ``P856`` -> ``P5531`` CIK), falling
   back only to an exact normalized match in SEC's ticker index (never
   substring matching, which previously attached private-company false
   positives).
2. Explicit contact policy: when ``PRIMR_SEC_CONTACT`` is unset, record
   ``status="not_queried"`` rather than sending a placeholder contact header.
3. All outbound calls route through ``primr.data.safe_http.safe_http_get`` with
   bounded bodies and fair-access pacing (well under SEC's 10 req/s ceiling).
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal
from urllib.parse import urlparse

from primr.data.safe_http import safe_http_get
from primr.data.wikipedia_identity import (
    VerifiedCompanyIdentity,
    find_verified_company_identity,
)
from primr.utils.content_sanitizer import sanitize_for_llm
from primr.utils.logging_config import get_logger

logger = get_logger("data.disclosed_figures")

EDGAR_TICKER_INDEX = "https://www.sec.gov/files/company_tickers.json"
EDGAR_COMPANYFACTS_BASE = "https://data.sec.gov/api/xbrl/companyfacts"
MAX_COMPANYFACTS_BYTES = 20_000_000
MAX_TICKER_INDEX_BYTES = 8_000_000
MAX_DISCLOSED_ROWS = 36
MAX_ANNUAL_PERIODS_PER_METRIC = 3
MIN_ANNUAL_DURATION_DAYS = 330
SEC_MIN_INTERVAL_SECONDS = 0.12

ANNUAL_FORMS: frozenset[str] = frozenset({"10-K", "10-K/A", "20-F", "20-F/A"})

DisclosedStatus = Literal["captured", "not_applicable", "not_queried", "empty", "error"]
MatchBasis = Literal["wikidata_p856_p5531", "edgar_exact_name", "none"]
HttpGetFn = Callable[..., tuple[int | None, bytes | None, str | None]]

_rate_lock = threading.Lock()
_last_sec_request_at: list[float] = [0.0]

_CORPORATE_SUFFIXES = (
    " incorporated",
    " corporation",
    " company",
    " holdings",
    " inc",
    " corp",
    " co",
    " ltd",
    " llc",
    " plc",
    " sa",
    " nv",
    " ag",
)


@dataclass(frozen=True)
class MetricSpec:
    label: str
    concepts: tuple[tuple[str, str], ...]
    units: tuple[str, ...]
    require_annual_duration: bool = False


METRIC_SPECS: tuple[MetricSpec, ...] = (
    MetricSpec(
        label="Revenue",
        concepts=(
            ("us-gaap", "RevenueFromContractWithCustomerExcludingAssessedTax"),
            ("us-gaap", "Revenues"),
            ("us-gaap", "SalesRevenueNet"),
            ("us-gaap", "SalesRevenueGoodsNet"),
        ),
        units=("USD",),
        require_annual_duration=True,
    ),
    MetricSpec(
        label="Gross Profit",
        concepts=(("us-gaap", "GrossProfit"),),
        units=("USD",),
        require_annual_duration=True,
    ),
    MetricSpec(
        label="Operating Income",
        concepts=(("us-gaap", "OperatingIncomeLoss"),),
        units=("USD",),
        require_annual_duration=True,
    ),
    MetricSpec(
        label="Net Income",
        concepts=(("us-gaap", "NetIncomeLoss"), ("us-gaap", "ProfitLoss")),
        units=("USD",),
        require_annual_duration=True,
    ),
    MetricSpec(
        label="R&D Expense",
        concepts=(("us-gaap", "ResearchAndDevelopmentExpense"),),
        units=("USD",),
        require_annual_duration=True,
    ),
    MetricSpec(
        label="Cash and Equivalents",
        concepts=(
            ("us-gaap", "CashAndCashEquivalentsAtCarryingValue"),
            ("us-gaap", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents"),
        ),
        units=("USD",),
    ),
    MetricSpec(
        label="Long-Term Debt",
        concepts=(
            ("us-gaap", "LongTermDebt"),
            ("us-gaap", "LongTermDebtNoncurrent"),
            ("us-gaap", "LongTermDebtAndCapitalLeaseObligations"),
        ),
        units=("USD",),
    ),
    MetricSpec(
        label="Total Assets",
        concepts=(("us-gaap", "Assets"),),
        units=("USD",),
    ),
    MetricSpec(
        label="Stockholders Equity",
        concepts=(
            ("us-gaap", "StockholdersEquity"),
            ("us-gaap", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"),
        ),
        units=("USD",),
    ),
    MetricSpec(
        label="Operating Cash Flow",
        concepts=(("us-gaap", "NetCashProvidedByUsedInOperatingActivities"),),
        units=("USD",),
        require_annual_duration=True,
    ),
    MetricSpec(
        label="Capital Expenditures",
        concepts=(("us-gaap", "PaymentsToAcquirePropertyPlantAndEquipment"),),
        units=("USD",),
        require_annual_duration=True,
    ),
    MetricSpec(
        label="Shares Outstanding",
        concepts=(
            ("dei", "EntityCommonStockSharesOutstanding"),
            ("us-gaap", "CommonStockSharesOutstanding"),
        ),
        units=("shares",),
    ),
)


@dataclass(frozen=True)
class DisclosedFigure:
    """One reported XBRL figure tied to its period, form, filing date, and accession."""

    metric: str
    value: int | float
    unit: str
    period: str
    form: str
    filed: str
    accession: str
    concept: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "metric": self.metric,
            "value": self.value,
            "unit": self.unit,
            "period": self.period,
            "form": self.form,
            "filed": self.filed,
            "accession": self.accession,
            "concept": self.concept,
        }


@dataclass(frozen=True)
class DerivedRatio:
    """One deterministic financial ratio derived from matched reported XBRL rows."""

    name: str
    value_display: str
    period: str
    basis: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "value_display": self.value_display,
            "period": self.period,
            "basis": self.basis,
        }


@dataclass(frozen=True)
class DisclosedFiguresResult:
    """Result returned by the keyless SEC XBRL collector."""

    status: DisclosedStatus
    reason: str = ""
    match_basis: MatchBasis = "none"
    cik: str | None = None
    entity_name: str | None = None
    ticker: str | None = None
    lei: str | None = None
    source_url: str | None = None
    figures: tuple[DisclosedFigure, ...] = ()

    def summary_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reason": self.reason,
            "match_basis": self.match_basis,
            "cik": self.cik,
            "entity_name": self.entity_name,
            "ticker": self.ticker,
            "lei": self.lei,
            "source_url": self.source_url,
            "figure_count": len(self.figures),
        }

    def to_dict(self) -> dict[str, Any]:
        payload = self.summary_dict()
        payload["schema"] = "primr.disclosed-figures"
        payload["version"] = "1.0"
        payload["figures"] = [figure.to_dict() for figure in self.figures]
        payload["derived_ratios"] = [
            ratio.to_dict() for ratio in compute_derived_ratios(self.figures)
        ]
        return payload


def _clean_text(value: str, *, max_chars: int = 160) -> str:
    sanitized, _ = sanitize_for_llm(value)
    return " ".join(sanitized.replace("|", "/").split())[:max_chars]


def _get_sec_contact() -> str | None:
    raw = os.environ.get("PRIMR_SEC_CONTACT", "").strip()
    if not raw or "\r" in raw or "\n" in raw:
        return None
    return raw


def _sec_headers(contact: str, for_url: str) -> dict[str, str]:
    headers = {
        "User-Agent": f"primr research tool ({contact})",
        "Accept": "application/json",
        "Accept-Encoding": "gzip, deflate",
    }
    host = urlparse(for_url).netloc
    if host:
        headers["Host"] = host
    return headers


def _pace_sec_request() -> None:
    with _rate_lock:
        now = time.monotonic()
        wait = SEC_MIN_INTERVAL_SECONDS - (now - _last_sec_request_at[0])
        if wait > 0:
            time.sleep(wait)
        _last_sec_request_at[0] = time.monotonic()


def _normalize_company_name(name: str) -> str:
    lowered = re.sub(r"[.,]", "", name.lower().strip())
    for suffix in _CORPORATE_SUFFIXES:
        if lowered.endswith(suffix):
            lowered = lowered[: -len(suffix)].strip()
    return " ".join(lowered.split())


def _default_http_get(
    url: str,
    *,
    timeout: float = 20.0,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    max_body_bytes: int = MAX_TICKER_INDEX_BYTES,
) -> tuple[int | None, bytes | None, str | None]:
    return safe_http_get(
        url,
        timeout=timeout,
        headers=headers,
        params=params,
        max_body_bytes=max_body_bytes,
        log_prefix="sec-xbrl",
    )


def _match_exact_edgar_cik(
    company_name: str,
    *,
    contact: str,
    http_get: HttpGetFn,
    timeout: float,
) -> tuple[str, str, str] | None:
    target = _normalize_company_name(company_name)
    if not target:
        return None
    _pace_sec_request()
    status, body, _ = http_get(
        EDGAR_TICKER_INDEX,
        timeout=timeout,
        headers=_sec_headers(contact, EDGAR_TICKER_INDEX),
        max_body_bytes=MAX_TICKER_INDEX_BYTES,
    )
    if status != 200 or not body:
        return None
    try:
        raw = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    for entry in raw.values():
        if not isinstance(entry, dict):
            continue
        title = str(entry.get("title") or "").strip()
        if not title:
            continue
        if _normalize_company_name(title) == target:
            cik_raw = str(entry.get("cik_str") or "").strip()
            if re.fullmatch(r"\d{1,10}", cik_raw):
                return cik_raw.zfill(10), str(entry.get("ticker") or "").strip(), title
    return None


def _is_annual_duration(start_raw: Any, end_raw: str) -> bool:
    if not isinstance(start_raw, str):
        return False
    try:
        start_dt = date.fromisoformat(start_raw)
        end_dt = date.fromisoformat(end_raw)
    except ValueError:
        return False
    return (end_dt - start_dt).days >= MIN_ANNUAL_DURATION_DAYS


def _extract_concept_entries(
    facts: dict[str, Any],
    taxonomy: str,
    concept: str,
    units: tuple[str, ...],
    *,
    require_annual_duration: bool,
) -> list[DisclosedFigure]:
    tax_bucket = facts.get(taxonomy)
    if not isinstance(tax_bucket, dict):
        return []
    concept_node = tax_bucket.get(concept)
    if not isinstance(concept_node, dict):
        return []
    unit_map = concept_node.get("units")
    if not isinstance(unit_map, dict):
        return []

    by_period: dict[str, DisclosedFigure] = {}
    for unit_name in units:
        rows = unit_map.get(unit_name)
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            form = str(row.get("form") or "").strip().upper()
            if form not in ANNUAL_FORMS:
                continue
            end_raw = str(row.get("end") or "").strip()
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", end_raw):
                continue
            if require_annual_duration and not _is_annual_duration(row.get("start"), end_raw):
                continue
            value = row.get("val")
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                continue
            filed = _clean_text(str(row.get("filed") or ""), max_chars=20)
            accession = _clean_text(str(row.get("accn") or ""), max_chars=40)
            candidate = DisclosedFigure(
                metric="",
                value=value,
                unit=unit_name,
                period=end_raw,
                form=form,
                filed=filed,
                accession=accession,
                concept=f"{taxonomy}:{concept}",
            )
            existing = by_period.get(end_raw)
            if existing is None or (candidate.filed, candidate.accession) > (
                existing.filed,
                existing.accession,
            ):
                by_period[end_raw] = candidate
        if by_period:
            break

    return sorted(by_period.values(), key=lambda fig: fig.period, reverse=True)


def extract_disclosed_figures(payload: dict[str, Any]) -> tuple[DisclosedFigure, ...]:
    """Extract bounded latest annual figures across standard XBRL concepts."""
    facts = payload.get("facts")
    if not isinstance(facts, dict):
        return ()

    collected: list[DisclosedFigure] = []
    for spec in METRIC_SPECS:
        best_rows: list[DisclosedFigure] = []
        best_key: tuple[str, int] | None = None
        for idx, (taxonomy, concept) in enumerate(spec.concepts):
            rows = _extract_concept_entries(
                facts,
                taxonomy,
                concept,
                spec.units,
                require_annual_duration=spec.require_annual_duration,
            )
            if not rows:
                continue
            key = (rows[0].period, -idx)
            if best_key is None or key > best_key:
                best_key = key
                best_rows = rows
        for fig in best_rows[:MAX_ANNUAL_PERIODS_PER_METRIC]:
            if len(collected) >= MAX_DISCLOSED_ROWS:
                return tuple(collected)
            collected.append(
                DisclosedFigure(
                    metric=spec.label,
                    value=fig.value,
                    unit=fig.unit,
                    period=fig.period,
                    form=fig.form,
                    filed=fig.filed,
                    accession=fig.accession,
                    concept=fig.concept,
                )
            )
    return tuple(collected)


def format_figure_value(value: int | float, unit: str) -> str:
    """Format an exact reported value without lossy rounding."""
    if isinstance(value, float) and value.is_integer():
        formatted_num = f"{int(value):,}"
    elif isinstance(value, int):
        formatted_num = f"{value:,}"
    else:
        formatted_num = f"{value:,.2f}"
    if unit == "USD":
        return f"-${formatted_num[1:]}" if formatted_num.startswith("-") else f"${formatted_num}"
    return formatted_num


def compute_derived_ratios(figures: tuple[DisclosedFigure, ...]) -> tuple[DerivedRatio, ...]:
    """Compute exact ratios deterministically from matched annual USD XBRL figures."""
    by_metric: dict[str, dict[str, float]] = {}
    for fig in figures:
        if fig.unit != "USD" or not math.isfinite(fig.value):
            continue
        by_metric.setdefault(fig.metric, {})[fig.period] = float(fig.value)

    ratios: list[DerivedRatio] = []
    rev_map = by_metric.get("Revenue", {})
    rev_periods = sorted(rev_map, reverse=True)
    if len(rev_periods) >= 2:
        latest_p, prior_p = rev_periods[0], rev_periods[1]
        prior_rev = rev_map[prior_p]
        if prior_rev > 0:
            yoy = ((rev_map[latest_p] - prior_rev) / prior_rev) * 100.0
            ratios.append(
                DerivedRatio(
                    name="Revenue YoY Growth",
                    value_display=f"{yoy:+.1f}%",
                    period=f"{prior_p} -> {latest_p}",
                    basis=f"Revenue {latest_p} vs {prior_p}",
                )
            )

    for ratio_name, numerator_metric in (
        ("Gross Margin", "Gross Profit"),
        ("Operating Margin", "Operating Income"),
        ("Net Margin", "Net Income"),
        ("R&D Intensity", "R&D Expense"),
    ):
        num_map = by_metric.get(numerator_metric, {})
        shared = sorted(set(rev_map) & set(num_map), reverse=True)
        if shared:
            period = shared[0]
            rev = rev_map[period]
            if rev > 0:
                pct = (num_map[period] / rev) * 100.0
                ratios.append(
                    DerivedRatio(
                        name=ratio_name,
                        value_display=f"{pct:.1f}%",
                        period=period,
                        basis=f"{numerator_metric} / Revenue ({period})",
                    )
                )

    cash_map = by_metric.get("Cash and Equivalents", {})
    debt_map = by_metric.get("Long-Term Debt", {})
    shared_balance = sorted(set(cash_map) & set(debt_map), reverse=True)
    if shared_balance:
        period = shared_balance[0]
        net_cash = cash_map[period] - debt_map[period]
        kind = "net cash" if net_cash >= 0 else "net debt"
        ratios.append(
            DerivedRatio(
                name="Net Cash / (Net Debt)",
                value_display=f"{format_figure_value(net_cash, 'USD')} ({kind})",
                period=period,
                basis=f"Cash - Long-Term Debt ({period})",
            )
        )

    return tuple(ratios)


def render_disclosed_figures_block(result: DisclosedFiguresResult) -> str:
    """Render a compact Markdown block for prompt and prep-packet inclusion."""
    if not result.figures:
        return ""
    entity_label = _clean_text(result.entity_name or "Unknown entity")
    header_parts = [f"CIK: {result.cik}" if result.cik else "CIK: unknown"]
    if result.ticker:
        header_parts.append(f"Ticker: {_clean_text(result.ticker, max_chars=20)}")
    if result.lei:
        header_parts.append(f"LEI: {_clean_text(result.lei, max_chars=32)}")
    header_parts.append(f"Match: {result.match_basis}")
    lines = [
        "=== DISCLOSED FIGURES (SEC XBRL) ===",
        f"Entity: {entity_label} ({', '.join(header_parts)})",
        f"Source: {result.source_url or ''}",
        "",
        "| Metric | Value | Unit | Period | Form | Filed | Accession | Concept |",
        "|--------|-------|------|--------|------|-------|-----------|---------|",
    ]
    for fig in result.figures:
        lines.append(
            "| "
            + " | ".join(
                [
                    fig.metric,
                    format_figure_value(fig.value, fig.unit),
                    fig.unit,
                    fig.period,
                    fig.form,
                    fig.filed,
                    fig.accession,
                    fig.concept,
                ]
            )
            + " |"
        )
    derived = compute_derived_ratios(result.figures)
    if derived:
        lines.extend(
            [
                "",
                "Derived ratios (computed deterministically from reported XBRL rows above):",
            ]
        )
        for ratio in derived:
            lines.append(f"- {ratio.name}: {ratio.value_display} ({ratio.basis})")
    return "\n".join(lines)


def collect_disclosed_figures(
    company_name: str | None,
    website: str | None,
    *,
    verified_identity: VerifiedCompanyIdentity | None = None,
    http_get: HttpGetFn | None = None,
    timeout: float = 20.0,
) -> DisclosedFiguresResult:
    """Collect bounded annual SEC XBRL figures when domain or exact CIK resolves."""
    name = (company_name or "").strip()
    if not name:
        return DisclosedFiguresResult(status="not_applicable", reason="company name missing")

    contact = _get_sec_contact()
    if contact is None:
        return DisclosedFiguresResult(
            status="not_queried",
            reason="PRIMR_SEC_CONTACT not set",
        )

    fetcher = http_get or _default_http_get
    cik: str | None = None
    ticker: str | None = None
    lei: str | None = None
    entity_name: str | None = None
    match_basis: MatchBasis = "none"

    if verified_identity is not None:
        if verified_identity.cik:
            cik = verified_identity.cik
            ticker = verified_identity.ticker
            lei = verified_identity.lei
            entity_name = verified_identity.title
            match_basis = "wikidata_p856_p5531"
    elif website:
        identity = find_verified_company_identity(
            name,
            website,
            http_get=fetcher,
            timeout=timeout,
        )
        if identity is not None and identity.cik:
            cik = identity.cik
            ticker = identity.ticker
            lei = identity.lei
            entity_name = identity.title
            match_basis = "wikidata_p856_p5531"

    if cik is None:
        exact = _match_exact_edgar_cik(name, contact=contact, http_get=fetcher, timeout=timeout)
        if exact is not None:
            cik, ticker, entity_name = exact
            match_basis = "edgar_exact_name"

    if cik is None:
        return DisclosedFiguresResult(
            status="not_applicable",
            reason="no domain-anchored or exact SEC filer match",
            match_basis="none",
        )

    source_url = f"{EDGAR_COMPANYFACTS_BASE}/CIK{cik}.json"
    _pace_sec_request()
    status, body, _ = fetcher(
        source_url,
        timeout=timeout,
        headers=_sec_headers(contact, source_url),
        max_body_bytes=MAX_COMPANYFACTS_BYTES,
    )
    if status != 200 or not body:
        logger.info("SEC companyfacts unavailable for CIK %s (status=%s)", cik, status)
        return DisclosedFiguresResult(
            status="error",
            reason=f"companyfacts HTTP {status}",
            match_basis=match_basis,
            cik=cik,
            entity_name=entity_name,
            ticker=ticker,
            lei=lei,
            source_url=source_url,
        )

    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return DisclosedFiguresResult(
            status="error",
            reason="invalid companyfacts JSON",
            match_basis=match_basis,
            cik=cik,
            entity_name=entity_name,
            ticker=ticker,
            lei=lei,
            source_url=source_url,
        )
    if not isinstance(payload, dict):
        return DisclosedFiguresResult(
            status="error",
            reason="unexpected companyfacts payload shape",
            match_basis=match_basis,
            cik=cik,
            entity_name=entity_name,
            ticker=ticker,
            lei=lei,
            source_url=source_url,
        )

    if not entity_name and isinstance(payload.get("entityName"), str):
        entity_name = payload["entityName"].strip()
    figures = extract_disclosed_figures(payload)
    if not figures:
        return DisclosedFiguresResult(
            status="empty",
            reason="no matching annual standard-taxonomy facts",
            match_basis=match_basis,
            cik=cik,
            entity_name=entity_name,
            ticker=ticker,
            lei=lei,
            source_url=source_url,
        )

    return DisclosedFiguresResult(
        status="captured",
        match_basis=match_basis,
        cik=cik,
        entity_name=entity_name,
        ticker=ticker,
        lei=lei,
        source_url=source_url,
        figures=figures,
    )


__all__ = [
    "EDGAR_COMPANYFACTS_BASE",
    "EDGAR_TICKER_INDEX",
    "MAX_COMPANYFACTS_BYTES",
    "MAX_DISCLOSED_ROWS",
    "METRIC_SPECS",
    "DerivedRatio",
    "DisclosedFigure",
    "DisclosedFiguresResult",
    "collect_disclosed_figures",
    "compute_derived_ratios",
    "extract_disclosed_figures",
    "format_figure_value",
    "render_disclosed_figures_block",
]
