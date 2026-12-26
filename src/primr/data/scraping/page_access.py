"""
Page-access classification for distinguishing real content from challenge shells.

This layer sits between transport success and content extraction. A page is only
considered a real success when we observe evidence of actual site content rather
than merely receiving HTML.
"""

from __future__ import annotations

from urllib.parse import urlparse

from .detection import detect_soft_block
from .html_analysis import HtmlAnalysis, analyze_html_v1
from .models import PageAccessAssessment, PageAccessState, RenderSnapshotComparison
from .page_snapshots import (
    CHALLENGE_SCRIPT_MARKERS,
    CHALLENGE_TEXT_MARKERS,
)

_PAGE_KIND_MARKERS: dict[str, tuple[str, ...]] = {
    "homepage": (),
    "about": ("about", "our story", "company", "who we are", "overview"),
    "history": ("history", "heritage", "our story", "founded", "since"),
    "leadership": ("leadership", "executive", "board", "management", "team"),
    "investors": ("investor", "annual report", "earnings", "sec filings", "shareholder"),
    "sustainability": ("sustainability", "esg", "responsibility", "climate", "impact"),
    "contact": ("contact", "email", "phone", "address", "hours", "location"),
    "news": ("news", "press release", "media", "announcement", "blog"),
    "products": ("products", "shop", "collection", "category", "featured"),
    "support": ("support", "help", "faq", "customer service"),
}


def infer_page_kind(url: str) -> str:
    path = (urlparse(url).path or "/").strip("/").lower()
    if not path:
        return "homepage"

    if any(token in path for token in ("history", "heritage")):
        return "history"
    if any(token in path for token in ("leadership", "executive", "board", "team", "management")):
        return "leadership"
    if any(token in path for token in ("investor", "financial", "earnings", "sec", "shareholder")):
        return "investors"
    if any(token in path for token in ("sustainability", "esg", "responsibility", "impact")):
        return "sustainability"
    if any(token in path for token in ("contact", "directory", "hours", "location")):
        return "contact"
    if any(token in path for token in ("news", "press", "media", "blog")):
        return "news"
    if any(token in path for token in ("product", "shop", "category", "collection")):
        return "products"
    if any(token in path for token in ("support", "help", "faq", "customer-service")):
        return "support"
    if any(token in path for token in ("about", "our-story", "company", "who-we-are")):
        return "about"
    return "generic"


def _build_page_access_evidence(
    *,
    blocked: bool,
    blocked_reason: str | None,
    matched_expected: list[str],
    matched_challenge: list[str],
    landmarks: list[str],
    link_count: int,
    button_count: int,
    render_snapshot: RenderSnapshotComparison | None,
    visible_len: int,
) -> list[str]:
    """Assemble human-readable classification evidence tokens."""
    evidence: list[str] = []
    if blocked and blocked_reason:
        evidence.append(f"soft_block_detector:{blocked_reason}")
    if matched_expected:
        evidence.append(f"expected_markers:{', '.join(matched_expected[:4])}")
    if matched_challenge:
        evidence.append(f"challenge_markers:{', '.join(matched_challenge[:4])}")
    if landmarks:
        evidence.append(f"landmarks:{', '.join(landmarks)}")
    if link_count or button_count:
        evidence.append(f"interaction_elements:{link_count} links, {button_count} buttons")
    if render_snapshot:
        evidence.extend(render_snapshot.evidence)
    evidence.append(f"visible_text_length:{visible_len}")
    return evidence


def _score_real_structure(
    *,
    landmarks: list[str],
    heading_count: int,
    paragraph_count: int,
    link_count: int,
    matched_expected: list[str],
    snapshot_positive: bool,
    visible_len: int,
) -> int:
    """Score structural signals indicating rendered real page content."""
    score = 0
    if "main" in landmarks or "article" in landmarks:
        score += 2
    if "json_ld" in landmarks:
        score += 1
    if heading_count >= 1:
        score += 1
    if paragraph_count >= 2:
        score += 1
    if link_count >= 8:
        score += 1
    if matched_expected:
        score += min(3, len(matched_expected))
    if snapshot_positive:
        score += 2
    if visible_len >= 900:
        score += 2
    elif visible_len >= 250:
        score += 1
    return score


def _score_shell_signals(
    *,
    blocked: bool,
    matched_challenge: list[str],
    visible_len: int,
    iframe_count: int,
    script_count: int,
    render_snapshot: RenderSnapshotComparison | None,
) -> int:
    """Score challenge/interstitial shell indicators."""
    score = 0
    if blocked:
        score += 3
    if matched_challenge:
        score += min(3, len(matched_challenge))
    if visible_len < 120:
        score += 2
    elif visible_len < 250:
        score += 1
    if iframe_count > 0 and visible_len < 250:
        score += 1
    if script_count >= 3 and visible_len < 250:
        score += 1
    if render_snapshot and render_snapshot.state == "stable_interstitial":
        score += 2
    return score


def classify_page_access(
    raw_content: bytes,
    *,
    url: str,
    http_status: int | None = None,
    content_type: str | None = None,
    final_url: str | None = None,
    expected_markers: list[str] | None = None,
    render_snapshot: RenderSnapshotComparison | None = None,
    analysis: HtmlAnalysis | None = None,
) -> PageAccessAssessment:
    """
    Classify whether fetched content is likely a real page or a challenge shell.
    """
    page_kind = infer_page_kind(final_url or url)

    if not raw_content:
        return PageAccessAssessment(
            state=PageAccessState.UNKNOWN,
            reason="No response body",
            confidence=1.0,
            page_kind=page_kind,
            evidence=["empty_response"],
        )

    blocked, blocked_reason = detect_soft_block(
        raw_content,
        http_status=http_status,
        content_type=content_type,
        final_url=final_url,
        host=urlparse(url).netloc,
    )
    snapshot_positive = bool(
        render_snapshot and render_snapshot.state in {"cleared_challenge", "stable_real_page"}
    )
    page_analysis = analysis or analyze_html_v1(raw_content, base_url=final_url or url)
    html_lower = page_analysis.html_lower
    title = page_analysis.title
    title_lower = (title or "").lower()
    visible_text = page_analysis.best_visible_text
    visible_lower = visible_text.lower()
    snapshot_visible_len = render_snapshot.final_text_length if render_snapshot else 0
    visible_len = max(len(visible_text), snapshot_visible_len)

    expected = [m.lower() for m in (expected_markers or [])]
    expected.extend(_PAGE_KIND_MARKERS.get(page_kind, ()))
    expected = [m for m in expected if m]

    matched_expected = sorted(
        {marker for marker in expected if marker in visible_lower or marker in title_lower}
    )
    matched_challenge = sorted(
        {
            marker
            for marker in CHALLENGE_TEXT_MARKERS
            if marker in visible_lower or marker in title_lower or marker in html_lower
        }
    )
    matched_challenge.extend(
        marker
        for marker in CHALLENGE_SCRIPT_MARKERS
        if marker in html_lower and marker not in matched_challenge
    )

    landmarks = list(page_analysis.landmarks)
    link_count = page_analysis.link_count
    button_count = page_analysis.button_count

    evidence = _build_page_access_evidence(
        blocked=blocked,
        blocked_reason=blocked_reason,
        matched_expected=matched_expected,
        matched_challenge=matched_challenge,
        landmarks=landmarks,
        link_count=link_count,
        button_count=button_count,
        render_snapshot=render_snapshot,
        visible_len=visible_len,
    )
    real_structure_score = _score_real_structure(
        landmarks=landmarks,
        heading_count=page_analysis.heading_count,
        paragraph_count=page_analysis.paragraph_count,
        link_count=link_count,
        matched_expected=matched_expected,
        snapshot_positive=snapshot_positive,
        visible_len=visible_len,
    )
    shell_score = _score_shell_signals(
        blocked=blocked,
        matched_challenge=matched_challenge,
        visible_len=visible_len,
        iframe_count=page_analysis.iframe_count,
        script_count=page_analysis.script_count,
        render_snapshot=render_snapshot,
    )

    if blocked or shell_score >= 3:
        return PageAccessAssessment(
            state=PageAccessState.SOFT_BLOCK,
            reason=blocked_reason or "Challenge/interstitial shell detected",
            confidence=min(1.0, 0.55 + 0.1 * shell_score),
            page_kind=page_kind,
            title=title,
            visible_text_length=visible_len,
            matched_expected_markers=matched_expected,
            matched_challenge_markers=matched_challenge,
            landmarks=landmarks,
            evidence=evidence,
        )

    if real_structure_score >= 4 and shell_score <= 1:
        return PageAccessAssessment(
            state=PageAccessState.SUCCESS,
            reason="Observed real page markers",
            confidence=min(1.0, 0.45 + 0.08 * real_structure_score),
            page_kind=page_kind,
            title=title,
            visible_text_length=visible_len,
            matched_expected_markers=matched_expected,
            matched_challenge_markers=matched_challenge,
            landmarks=landmarks,
            evidence=evidence,
        )

    if (
        real_structure_score >= 3
        and visible_len >= 80
        and not matched_challenge
        and ("main" in landmarks or "article" in landmarks or "json_ld" in landmarks)
    ):
        return PageAccessAssessment(
            state=PageAccessState.SUCCESS,
            reason="Observed structured page content",
            confidence=0.68,
            page_kind=page_kind,
            title=title,
            visible_text_length=visible_len,
            matched_expected_markers=matched_expected,
            matched_challenge_markers=matched_challenge,
            landmarks=landmarks,
            evidence=evidence,
        )

    if (
        page_kind
        in {
            "about",
            "history",
            "leadership",
            "investors",
            "sustainability",
            "contact",
            "news",
            "support",
        }
        and matched_expected
        and visible_len >= 120
    ):
        return PageAccessAssessment(
            state=PageAccessState.SUCCESS,
            reason=f"Matched {page_kind} page markers",
            confidence=0.72,
            page_kind=page_kind,
            title=title,
            visible_text_length=visible_len,
            matched_expected_markers=matched_expected,
            matched_challenge_markers=matched_challenge,
            landmarks=landmarks,
            evidence=evidence,
        )

    if visible_len < 120 and not matched_expected:
        return PageAccessAssessment(
            state=PageAccessState.THIN_CONTENT,
            reason="Page loaded but real content markers are too sparse",
            confidence=0.7,
            page_kind=page_kind,
            title=title,
            visible_text_length=visible_len,
            matched_expected_markers=matched_expected,
            matched_challenge_markers=matched_challenge,
            landmarks=landmarks,
            evidence=evidence,
        )

    return PageAccessAssessment(
        state=PageAccessState.UNKNOWN,
        reason="Content signals are inconclusive",
        confidence=0.45,
        page_kind=page_kind,
        title=title,
        visible_text_length=visible_len,
        matched_expected_markers=matched_expected,
        matched_challenge_markers=matched_challenge,
        landmarks=landmarks,
        evidence=evidence,
    )
