"""Bounded evaluation contract for community-curated strategic research leads.

Separates discovery provenance (discussion threads, recommendation excerpts,
and popularity signals) from evidentiary support (retrieved original sources).
This module performs no network requests and no model calls; it supports the
offline synthetic evaluation for issue #287 without altering default runs.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from enum import Enum
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from primr.utils.content_sanitizer import fence_untrusted
from primr.utils.security import non_public_host_block_reason

DEFAULT_MAX_AGE_DAYS = 365
DEFAULT_MAX_SOURCES = 5
_TRACKING_PARAMS = frozenset({"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "source"})
_GENERIC_ONLY_MARKERS = (
    "general industry advice",
    "generic advice",
    "popular thread",
    "trending post",
    "viral post",
)


class OriginalAccessStatus(Enum):
    """Retrieval outcome for the original source behind a community lead."""

    RETRIEVED = "retrieved"
    NOT_FOUND = "not_found"
    BLOCKED = "blocked"
    TIMED_OUT = "timed_out"
    TRANSCRIPT_UNAVAILABLE = "transcript_unavailable"
    UNFETCHED = "unfetched"


class EvidenceClass(Enum):
    """Evidentiary boundary separating company facts from commentary."""

    DIRECT_COMPANY_EVIDENCE = "direct_company_evidence"
    ATTRIBUTED_PRACTITIONER_OPINION = "attributed_practitioner_opinion"
    HYPOTHESIS_BACKGROUND = "hypothesis_background"


class LeadRejectionReason(Enum):
    """Why a community lead stayed out of the captured source set."""

    UNSAFE_URL = "unsafe_url"
    UNAVAILABLE_ORIGINAL = "unavailable_original"
    STALE_MATERIAL = "stale_material"
    COMPANY_COLLISION = "company_collision"
    POPULAR_IRRELEVANT = "popular_irrelevant"
    EMPTY_EVIDENCE = "empty_evidence"
    BUDGET_CAP_REACHED = "budget_cap_reached"


_EVIDENCE_CLASS_LABELS = {
    EvidenceClass.DIRECT_COMPANY_EVIDENCE: "Direct company evidence",
    EvidenceClass.ATTRIBUTED_PRACTITIONER_OPINION: (
        "Attributed practitioner opinion (not primary company fact)"
    ),
    EvidenceClass.HYPOTHESIS_BACKGROUND: (
        "Hypothesis background (analytical context, not primary company fact)"
    ),
}


@dataclass(frozen=True)
class CommunityLead:
    """One community-recommended lead paired with its original retrieval state."""

    original_url: str
    discussion_url: str
    company: str
    target_entity: str
    evidence_class: EvidenceClass
    original_access: OriginalAccessStatus
    relevance_rationale: str
    evidence_text: str
    recommendation_excerpt: str = ""
    original_date: str | None = None
    discussion_date: str | None = None
    upvotes: int = 0
    is_video: bool = False
    transcript_available: bool = False
    stance_note: str = ""
    target_domain: str | None = None


@dataclass(frozen=True)
class DiscoveryProvenance:
    """Discovery metadata kept strictly separate from evidentiary corroboration."""

    discussion_url: str
    discussion_date: str | None
    recommendation_excerpt: str
    upvotes: int


@dataclass(frozen=True)
class CapturedCommunitySource:
    """One retrieved underlying original source with preserved provenance."""

    original_url: str
    original_date: str | None
    evidence_class: EvidenceClass
    relevance_rationale: str
    evidence_text: str
    stance_note: str
    provenance: tuple[DiscoveryProvenance, ...]
    underlying_source_count: int = 1


@dataclass(frozen=True)
class RejectedCommunityLead:
    """A lead excluded from captured sources with an explicit reason."""

    original_url: str
    discussion_url: str
    reason: LeadRejectionReason
    detail: str
    remains_lead_only: bool = False


@dataclass(frozen=True)
class CommunityCurationResult:
    """Deterministic curation outcome for one equal-budget community sample."""

    company: str
    captured: tuple[CapturedCommunitySource, ...]
    rejected: tuple[RejectedCommunityLead, ...]
    deduplicated_recommendation_count: int
    disagreement_detected: bool


def canonicalize_public_url(raw_url: str) -> str | None:
    """Return a canonical public HTTP(S) URL or None when unsafe/malformed."""

    cleaned = "".join(raw_url.split())
    if not cleaned:
        return None
    try:
        parsed = urlparse(cleaned)
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https") or not parsed.hostname:
        return None
    if parsed.username or parsed.password:
        return None
    hostname = parsed.hostname.lower().rstrip(".")
    if non_public_host_block_reason(hostname) is not None:
        return None
    try:
        port = parsed.port
    except ValueError:
        return None
    default_port = 443 if scheme == "https" else 80
    netloc = hostname if (port is None or port == default_port) else f"{hostname}:{port}"
    path = parsed.path or "/"
    if path != "/":
        path = path.rstrip("/")
    kept_query = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=False)
        if not key.lower().startswith("utm_") and key.lower() not in _TRACKING_PARAMS
    ]
    kept_query.sort()
    query = urlencode(kept_query)
    return urlunparse((scheme, netloc, path, "", query, ""))[:500]


def curate_community_leads(
    company: str,
    leads: Sequence[CommunityLead],
    *,
    company_domain: str | None = None,
    reference_date: str | None = None,
    max_age_days: int = DEFAULT_MAX_AGE_DAYS,
    max_sources: int = DEFAULT_MAX_SOURCES,
) -> CommunityCurationResult:
    """Filter, deduplicate, and provenance-tag community-recommended leads.

    Multiple recommendations pointing to the same canonical original collapse
    into one underlying source so popularity or repetition never acts as
    independent corroboration.
    """

    ref_date = _parse_iso_date(reference_date)
    limit = max(0, max_sources)
    captured_by_url: dict[str, CapturedCommunitySource] = {}
    order: list[str] = []
    rejected: list[RejectedCommunityLead] = []
    dedup_count = 0

    for lead in leads:
        canonical_original = canonicalize_public_url(lead.original_url)
        canonical_discussion = canonicalize_public_url(lead.discussion_url)
        if canonical_original is None or canonical_discussion is None:
            rejected.append(
                RejectedCommunityLead(
                    original_url=_one_line(lead.original_url, limit=200),
                    discussion_url=_one_line(lead.discussion_url, limit=200),
                    reason=LeadRejectionReason.UNSAFE_URL,
                    detail="Original and discussion URLs must be valid public HTTP(S) URLs.",
                )
            )
            continue

        if not _matches_company(
            company,
            lead.company,
            lead.target_entity,
            company_domain,
            lead.target_domain,
        ):
            rejected.append(
                RejectedCommunityLead(
                    original_url=canonical_original,
                    discussion_url=canonical_discussion,
                    reason=LeadRejectionReason.COMPANY_COLLISION,
                    detail="Lead describes a different entity or domain than the target company.",
                )
            )
            continue

        unavailable_detail = _unavailable_reason(lead)
        if unavailable_detail is not None:
            rejected.append(
                RejectedCommunityLead(
                    original_url=canonical_original,
                    discussion_url=canonical_discussion,
                    reason=LeadRejectionReason.UNAVAILABLE_ORIGINAL,
                    detail=unavailable_detail,
                    remains_lead_only=True,
                )
            )
            continue

        if _is_stale(lead.original_date, ref_date, max_age_days):
            rejected.append(
                RejectedCommunityLead(
                    original_url=canonical_original,
                    discussion_url=canonical_discussion,
                    reason=LeadRejectionReason.STALE_MATERIAL,
                    detail=f"Original publication date {lead.original_date} exceeds {max_age_days}-day window.",
                )
            )
            continue

        rationale = _one_line(lead.relevance_rationale, limit=300)
        if _is_popular_irrelevant(rationale, company):
            rejected.append(
                RejectedCommunityLead(
                    original_url=canonical_original,
                    discussion_url=canonical_discussion,
                    reason=LeadRejectionReason.POPULAR_IRRELEVANT,
                    detail="Popularity alone does not establish company-specific analytical relevance.",
                )
            )
            continue

        evidence_text = lead.evidence_text.strip()
        if not evidence_text:
            rejected.append(
                RejectedCommunityLead(
                    original_url=canonical_original,
                    discussion_url=canonical_discussion,
                    reason=LeadRejectionReason.EMPTY_EVIDENCE,
                    detail="Retrieved original contained no inspectable evidence text.",
                    remains_lead_only=True,
                )
            )
            continue

        provenance_item = DiscoveryProvenance(
            discussion_url=canonical_discussion,
            discussion_date=_normalize_date_str(lead.discussion_date),
            recommendation_excerpt=_one_line(lead.recommendation_excerpt, limit=240),
            upvotes=max(0, int(lead.upvotes)),
        )

        existing = captured_by_url.get(canonical_original)
        if existing is not None:
            dedup_count += 1
            known_discussions = {item.discussion_url for item in existing.provenance}
            merged_provenance = (
                existing.provenance
                if canonical_discussion in known_discussions
                else (*existing.provenance, provenance_item)
            )
            merged_stance = existing.stance_note
            candidate_stance = _one_line(lead.stance_note, limit=200)
            if candidate_stance and candidate_stance not in existing.stance_note:
                merged_stance = (
                    f"{existing.stance_note}; {candidate_stance}"
                    if existing.stance_note
                    else candidate_stance
                )
            captured_by_url[canonical_original] = CapturedCommunitySource(
                original_url=existing.original_url,
                original_date=existing.original_date or _normalize_date_str(lead.original_date),
                evidence_class=existing.evidence_class,
                relevance_rationale=existing.relevance_rationale,
                evidence_text=existing.evidence_text,
                stance_note=merged_stance,
                provenance=merged_provenance,
                underlying_source_count=1,
            )
            continue

        if len(order) >= limit:
            rejected.append(
                RejectedCommunityLead(
                    original_url=canonical_original,
                    discussion_url=canonical_discussion,
                    reason=LeadRejectionReason.BUDGET_CAP_REACHED,
                    detail=f"Source cap of {limit} already reached.",
                )
            )
            continue

        order.append(canonical_original)
        captured_by_url[canonical_original] = CapturedCommunitySource(
            original_url=canonical_original,
            original_date=_normalize_date_str(lead.original_date),
            evidence_class=lead.evidence_class,
            relevance_rationale=rationale,
            evidence_text=evidence_text,
            stance_note=_one_line(lead.stance_note, limit=200),
            provenance=(provenance_item,),
            underlying_source_count=1,
        )

    captured = tuple(captured_by_url[url] for url in order)
    distinct_stances = {_norm(item.stance_note) for item in captured if _norm(item.stance_note)}
    return CommunityCurationResult(
        company=_one_line(company, limit=200) or "Company",
        captured=captured,
        rejected=tuple(rejected),
        deduplicated_recommendation_count=dedup_count,
        disagreement_detected=len(distinct_stances) >= 2,
    )


def _render_community_source_lines(
    item: CapturedCommunitySource,
    cite_num: int,
    *,
    as_page_block: bool,
) -> list[str]:
    """Render one captured community source as markdown section or corpus page block."""
    label = _EVIDENCE_CLASS_LABELS[item.evidence_class]
    date_display = item.original_date or "undated"
    if as_page_block:
        lines = [
            f"[Page: Community-Curated [cite: {cite_num}] | {label} | {item.original_url}]",
            f"- Evidence class: {label}",
        ]
    else:
        lines = [f"### Source [cite: {cite_num}] - {label}"]
    lines.extend(
        [
            f"- Original URL: {item.original_url}",
            f"- Original date: {date_display}",
            f"- Underlying source count: {item.underlying_source_count}",
            f"- Analytical rationale: {item.relevance_rationale}",
        ]
    )
    if item.stance_note:
        lines.append(f"- Recorded stance: {item.stance_note}")
    lines.append("- Discovery provenance (not corroboration):")
    for prov in item.provenance:
        prov_date = prov.discussion_date or "undated"
        lines.append(f"  - Discussion: {prov.discussion_url} (date: {prov_date})")
        if prov.recommendation_excerpt:
            fenced_excerpt = fence_untrusted(
                "COMMUNITY_EXCERPT",
                prov.recommendation_excerpt,
            )
            lines.append(fenced_excerpt)
    lines.append(fence_untrusted("COMMUNITY_ORIGINAL_SOURCE", item.evidence_text))
    return lines


def assemble_community_context(
    result: CommunityCurationResult,
    *,
    citation_start: int = 1,
) -> tuple[str, dict[int, str]]:
    """Assemble prompt context with separated provenance and resolvable citations.

    Returns ``(context_markdown, citation_map)`` where every ``[cite: N]``
    resolves to the supporting original URL in ``citation_map`` and community
    discussion links remain explicitly marked as discovery provenance only.
    """

    citation_map: dict[int, str] = {}
    if not result.captured:
        return "", citation_map

    lines = [
        f"## Community-Curated External Context ({result.company})",
        "",
        "Discovery provenance is separate from evidentiary support. Upvotes and",
        "repeated recommendations are not corroboration, and community discussion",
        "does not become primary company evidence.",
        "",
    ]
    if result.disagreement_detected:
        lines.extend(
            [
                "Substantive disagreement is present across captured sources; preserve",
                "both viewpoints and their supporting citations rather than smoothing them.",
                "",
            ]
        )

    for offset, item in enumerate(result.captured):
        cite_num = citation_start + offset
        citation_map[cite_num] = item.original_url
        lines.extend(_render_community_source_lines(item, cite_num, as_page_block=False))
        lines.append("")

    return "\n".join(lines).rstrip() + "\n", citation_map


def format_community_corpus_blocks(
    result: CommunityCurationResult,
    *,
    citation_start: int = 1,
) -> tuple[str, dict[int, str]]:
    """Render captured community leads as ``[Page: ...]`` corpus blocks for curation.

    Each block preserves provenance separation, fenced evidence, and resolved
    original-source citation identity so BM25 corpus selection cannot collapse
    community threads into primary company facts.
    """
    citation_map: dict[int, str] = {}
    if not result.captured:
        return "", citation_map

    blocks: list[str] = []
    for offset, item in enumerate(result.captured):
        cite_num = citation_start + offset
        citation_map[cite_num] = item.original_url
        blocks.append("\n".join(_render_community_source_lines(item, cite_num, as_page_block=True)))
    return "\n\n".join(blocks), citation_map


def _unavailable_reason(lead: CommunityLead) -> str | None:
    if lead.is_video and not lead.transcript_available:
        return "Video lead lacks a permitted inspectable transcript; remains a lead only."
    if lead.original_access is not OriginalAccessStatus.RETRIEVED:
        return (
            f"Original source was not retrieved ({lead.original_access.value}); "
            "remains a lead rather than a captured source."
        )
    return None


def _matches_company(
    target_company: str,
    lead_company: str,
    target_entity: str,
    company_domain: str | None,
    lead_domain: str | None,
) -> bool:
    expected = _norm(target_company)
    if not expected:
        return False
    if _norm(lead_company) != expected or _norm(target_entity) != expected:
        return False
    if company_domain and lead_domain:
        expected_host = _norm_domain(company_domain)
        actual_host = _norm_domain(lead_domain)
        if expected_host and actual_host and expected_host != actual_host:
            return False
    return True


def _is_stale(original_date: str | None, ref_date: date | None, max_age_days: int) -> bool:
    if ref_date is None or max_age_days <= 0:
        return False
    parsed = _parse_iso_date(original_date)
    if parsed is None:
        return False
    return (ref_date - parsed).days > max_age_days


def _is_popular_irrelevant(rationale: str, company: str) -> bool:
    lowered = rationale.casefold()
    if not lowered or len(lowered) < 12:
        return True
    if any(marker in lowered for marker in _GENERIC_ONLY_MARKERS):
        company_token = _norm(company)
        if not company_token or company_token not in _norm(rationale):
            return True
    return False


def _parse_iso_date(value: str | None) -> date | None:
    if not value:
        return None
    text = value.strip()
    if len(text) != 10:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _normalize_date_str(value: str | None) -> str | None:
    parsed = _parse_iso_date(value)
    return parsed.isoformat() if parsed is not None else None


def _norm(value: str) -> str:
    return " ".join(value.casefold().replace(".", " ").split())


def _norm_domain(value: str) -> str:
    cleaned = value.strip().lower()
    if "://" in cleaned:
        cleaned = urlparse(cleaned).hostname or ""
    cleaned = cleaned.rstrip(".")
    if cleaned.startswith("www."):
        cleaned = cleaned[4:]
    return cleaned


def _one_line(value: str, *, limit: int) -> str:
    text = " ".join(value.split())
    if len(text) > limit:
        text = text[: limit - 3].rstrip() + "..."
    return text.strip()
