"""Single-pass bounded HTML analysis facade (ROADMAP #27).

Parses raw HTML/XML bytes once with BeautifulSoup and derives structural
metadata plus conservative, aggressive, and reader-mode text variants without
re-parsing or mutating the DOM.
"""

from __future__ import annotations

import re
import warnings
from collections.abc import Callable
from dataclasses import dataclass

from bs4 import BeautifulSoup, CData, FeatureNotFound, NavigableString, Tag, XMLParsedAsHTMLWarning

from .content import (
    BOILERPLATE_PATTERN,
    CONTENT_CLASSES,
    CONTENT_TAGS,
    NOISE_TAGS_AGGRESSIVE,
    NOISE_TAGS_ALWAYS,
    _is_nav_like_line,
    _looks_like_xml_document,
    _trim_leading_noise,
)
from .dom_metrics import link_density, subtree_metrics

MAX_HTML_INPUT_BYTES = 5_000_000

_NOISE_ALWAYS_SET = frozenset(NOISE_TAGS_ALWAYS)
_NOISE_AGGRESSIVE_SET = frozenset(NOISE_TAGS_ALWAYS + NOISE_TAGS_AGGRESSIVE)
_BLOCK_PARENT_TAGS = frozenset(
    {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "div", "section", "article"}
)
_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_CONTENT_RICH_TAGS = frozenset({"div", "section", "article", "main"})
_JSON_LD_RE = re.compile(r"application/ld\+json", re.IGNORECASE)
_STRING_TYPES = frozenset({NavigableString, CData})


@dataclass(frozen=True)
class HtmlAnalysis:
    """Versioned, immutable result of a single HTML/XML parse pass."""

    version: str = "1.0"
    decode_status: str = "ok"
    is_xml: bool = False
    input_bytes: int = 0
    truncated: bool = False
    title: str | None = None
    landmarks: tuple[str, ...] = ()
    link_count: int = 0
    button_count: int = 0
    heading_count: int = 0
    paragraph_count: int = 0
    script_count: int = 0
    iframe_count: int = 0
    main_text: str = ""
    aggressive_text: str = ""
    conservative_text: str = ""
    best_visible_text: str = ""
    html_lower: str = ""


def _score_visible_text(text: str) -> int:
    if not text:
        return 0
    sentences = len([s for s in text.split(".") if len(s.strip()) > 20])
    paragraphs = max(1, len([line for line in text.splitlines() if len(line.strip()) > 60]))
    return min(len(text), 20_000) + (sentences * 120) + (paragraphs * 80)


def _tag_attrs_text(tag: Tag) -> str:
    raw_classes = tag.get("class")
    if isinstance(raw_classes, str):
        classes = [raw_classes]
    elif isinstance(raw_classes, list):
        classes = [str(c) for c in raw_classes]
    else:
        classes = []
    element_id = str(tag.get("id") or "")
    return " ".join(classes) + " " + element_id


def _has_boilerplate_attr(tag: Tag) -> bool:
    if not hasattr(tag, "attrs") or tag.attrs is None:
        return False
    return bool(BOILERPLATE_PATTERN.search(_tag_attrs_text(tag)))


def _skip_conservative(tag: Tag) -> bool:
    return tag.name in _NOISE_ALWAYS_SET


def _skip_aggressive(tag: Tag) -> bool:
    return tag.name in _NOISE_AGGRESSIVE_SET or _has_boilerplate_attr(tag)


def _skip_main(tag: Tag) -> bool:
    return tag.name in _NOISE_ALWAYS_SET or _has_boilerplate_attr(tag)


def _collect_dom_metadata(
    soup: BeautifulSoup,
) -> tuple[str | None, tuple[str, ...], int, int, int, int, int, int]:
    """Collect title, landmarks, and tag counts in one iterative pass."""
    title: str | None = None
    has_main = False
    has_article = False
    has_nav = False
    has_header = False
    has_footer = False
    has_json_ld = False
    link_count = 0
    button_count = 0
    heading_count = 0
    paragraph_count = 0
    script_count = 0
    iframe_count = 0

    stack: list[Tag] = [soup]
    while stack:
        node = stack.pop()
        if node is not soup:
            name = node.name
            if name == "title" and title is None:
                title = node.get_text(" ", strip=True)
            elif name == "main":
                has_main = True
            elif name == "article":
                has_article = True
            elif name == "nav":
                has_nav = True
            elif name == "header":
                has_header = True
            elif name == "footer":
                has_footer = True
            elif name == "a":
                link_count += 1
            elif name == "button":
                button_count += 1
            elif name == "p":
                paragraph_count += 1
            elif name == "iframe":
                iframe_count += 1
            elif name == "script":
                script_count += 1
                if not has_json_ld:
                    script_type = node.get("type")
                    type_str = (
                        " ".join(str(v) for v in script_type)
                        if isinstance(script_type, list)
                        else str(script_type or "")
                    )
                    if _JSON_LD_RE.search(type_str):
                        has_json_ld = True
            if name in _HEADING_TAGS:
                heading_count += 1

        for child in reversed(node.contents):
            if isinstance(child, Tag):
                stack.append(child)

    landmarks: list[str] = []
    if has_main:
        landmarks.append("main")
    if has_article:
        landmarks.append("article")
    if has_nav:
        landmarks.append("nav")
    if has_header:
        landmarks.append("header")
    if has_footer:
        landmarks.append("footer")
    if has_json_ld:
        landmarks.append("json_ld")

    return (
        title,
        tuple(landmarks),
        link_count,
        button_count,
        heading_count,
        paragraph_count,
        script_count,
        iframe_count,
    )


def _extract_clean_text_from_soup(
    soup: BeautifulSoup,
    skip_fn: Callable[[Tag], bool],
) -> str:
    """Reproduce ``extract_clean_text`` non-destructively from one parsed tree."""
    raw_pieces: list[str] = []
    stack: list[object] = [soup]
    while stack:
        node = stack.pop()
        if isinstance(node, Tag):
            if node is not soup and skip_fn(node):
                continue
            for child in reversed(node.contents):
                stack.append(child)
        elif type(node) in _STRING_TYPES:
            stripped = str(node).strip()
            if stripped:
                raw_pieces.append(stripped)

    lines: list[str] = []
    prev_line: str | None = None
    for line in "\n".join(raw_pieces).split("\n"):
        normalized = re.sub(r"\s+", " ", line).strip()
        if _is_nav_like_line(normalized):
            continue
        if normalized and normalized != prev_line:
            lines.append(normalized)
            prev_line = normalized

    lines = _trim_leading_noise(lines)
    return "\n".join(lines)


def _iter_unskipped_tags(root: Tag, skip_fn: Callable[[Tag], bool]) -> list[Tag]:
    """Return unskipped descendant Tags in document order."""
    ordered: list[Tag] = []
    stack: list[Tag] = [child for child in reversed(root.contents) if isinstance(child, Tag)]
    while stack:
        node = stack.pop()
        if skip_fn(node):
            continue
        ordered.append(node)
        for child in reversed(node.contents):
            if isinstance(child, Tag):
                stack.append(child)
    return ordered


def _select_main_container(soup: BeautifulSoup) -> Tag:
    """Select main content container matching ``extract_main_content``."""
    unskipped = _iter_unskipped_tags(soup, _skip_main)
    first_article: Tag | None = None
    first_body: Tag | None = None
    for tag in unskipped:
        if tag.name == "main":
            return tag
        if tag.name == "article" and first_article is None:
            first_article = tag
        elif tag.name == "body" and first_body is None:
            first_body = tag

    if first_article is not None:
        return first_article

    for wanted_tag in CONTENT_TAGS:
        for tag in unskipped:
            if tag.name != wanted_tag:
                continue
            attrs = _tag_attrs_text(tag).lower()
            if any(cc in attrs for cc in CONTENT_CLASSES):
                return tag

    metrics = subtree_metrics(soup, skip=_skip_main)
    best_element: Tag | None = None
    best_score = 0.0
    for tag in unskipped:
        if tag.name not in _CONTENT_RICH_TAGS:
            continue
        item = metrics[id(tag)]
        if item.text_length < 200:
            continue
        score = float(item.text_length + item.paragraphs * 100)
        if link_density(item) > 0.5:
            score *= 0.3
        if score > best_score:
            best_score = score
            best_element = tag

    if best_element is not None:
        return best_element
    if first_body is not None:
        return first_body
    return soup


def _extract_main_content_from_soup(soup: BeautifulSoup) -> str:
    """Reproduce ``extract_main_content`` non-destructively from one parsed tree."""
    container = _select_main_container(soup)
    lines: list[str] = []
    stack: list[object] = list(reversed(container.contents))
    while stack:
        node = stack.pop()
        if isinstance(node, Tag):
            if _skip_main(node):
                continue
            for child in reversed(node.contents):
                stack.append(child)
        elif isinstance(node, NavigableString) and type(node) in _STRING_TYPES:
            text = str(node).strip()
            if text and text not in {"\n", "\t"}:
                parent = node.parent
                if parent is not None and parent.name in _BLOCK_PARENT_TAGS:
                    lines.append(text)
                elif lines and not lines[-1].endswith(" "):
                    lines[-1] = lines[-1] + " " + text
                else:
                    lines.append(text)

    cleaned: list[str] = []
    prev_line: str | None = None
    for line in lines:
        normalized = re.sub(r"\s+", " ", line).strip()
        if _is_nav_like_line(normalized):
            continue
        if normalized and normalized != prev_line and len(normalized) > 2:
            cleaned.append(normalized)
            prev_line = normalized

    cleaned = _trim_leading_noise(cleaned)
    return "\n".join(cleaned)


def analyze_html_v1(
    raw_html: bytes | None,
    *,
    base_url: str = "",
    max_input_bytes: int = MAX_HTML_INPUT_BYTES,
) -> HtmlAnalysis:
    """Parse raw HTML/XML once under a size and DOM-complexity budget."""
    _ = base_url  # Reserved on the v1 contract for link/origin consumers.
    if not raw_html:
        return HtmlAnalysis(decode_status="empty", input_bytes=0)

    limit = max(1, max_input_bytes)
    truncated = len(raw_html) > limit
    bounded = raw_html[:limit]
    input_bytes = len(bounded)

    try:
        html = bounded.decode("utf-8", errors="ignore")
    except (UnicodeDecodeError, AttributeError):
        return HtmlAnalysis(
            decode_status="decode_error",
            input_bytes=input_bytes,
            truncated=truncated,
        )

    html_lower = html.lower()
    sample = html[:2000]
    control_chars = sum(1 for c in sample if ord(c) < 32 and c not in "\n\r\t")
    if sample and control_chars / len(sample) > 0.05:
        return HtmlAnalysis(
            decode_status="binary_rejected",
            input_bytes=input_bytes,
            truncated=truncated,
            html_lower=html_lower,
        )

    is_xml = _looks_like_xml_document(html)
    parser = "xml" if is_xml else "html.parser"
    try:
        soup = BeautifulSoup(html, parser)
    except FeatureNotFound:
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", category=XMLParsedAsHTMLWarning)
            soup = BeautifulSoup(html, "html.parser")
    except (ValueError, TypeError):
        return HtmlAnalysis(
            decode_status="parse_error",
            is_xml=is_xml,
            input_bytes=input_bytes,
            truncated=truncated,
            html_lower=html_lower,
        )

    try:
        subtree_metrics(soup)
    except (ValueError, TypeError):
        return HtmlAnalysis(
            decode_status="structure_budget_exceeded",
            is_xml=is_xml,
            input_bytes=input_bytes,
            truncated=truncated,
            html_lower=html_lower,
        )

    (
        title,
        landmarks,
        link_count,
        button_count,
        heading_count,
        paragraph_count,
        script_count,
        iframe_count,
    ) = _collect_dom_metadata(soup)

    main_text = _extract_main_content_from_soup(soup)
    aggressive_text = _extract_clean_text_from_soup(soup, _skip_aggressive)
    conservative_text = _extract_clean_text_from_soup(soup, _skip_conservative)
    best_visible_text = max(
        (main_text, aggressive_text, conservative_text),
        key=_score_visible_text,
    ).strip()

    return HtmlAnalysis(
        decode_status="ok",
        is_xml=is_xml,
        input_bytes=input_bytes,
        truncated=truncated,
        title=title,
        landmarks=landmarks,
        link_count=link_count,
        button_count=button_count,
        heading_count=heading_count,
        paragraph_count=paragraph_count,
        script_count=script_count,
        iframe_count=iframe_count,
        main_text=main_text,
        aggressive_text=aggressive_text,
        conservative_text=conservative_text,
        best_visible_text=best_visible_text,
        html_lower=html_lower,
    )


def analyze_if_html(
    raw_content: bytes | None,
    *,
    url: str = "",
    content_type: str | None = None,
) -> HtmlAnalysis | None:
    """Run ``analyze_html_v1`` once when non-PDF content bytes are present."""
    if not raw_content or raw_content[:4] == b"%PDF":
        return None
    if content_type and "pdf" in content_type.lower():
        return None
    return analyze_html_v1(raw_content, base_url=url)


__all__ = [
    "MAX_HTML_INPUT_BYTES",
    "HtmlAnalysis",
    "analyze_html_v1",
    "analyze_if_html",
]
