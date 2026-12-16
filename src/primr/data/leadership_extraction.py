"""Deterministic extraction of first-party leadership records from local scrape files.

Reads only already-captured local files inside a completed run's working folder.
Never performs network requests or model calls. Extracted records feed
``primr.data.leadership_identity.resolve_leadership`` as first-party company
pages, while ambiguous or unsupported entries stay unresolved.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlsplit

from primr.data.first_party_url import belongs_to_website
from primr.data.leadership_identity import (
    AccessStatus,
    LeadershipSource,
    SourceKind,
)
from primr.utils.fs_safety import (
    path_contains_link_or_reparse_point,
    path_is_linked_or_nonregular_file,
)
from primr.utils.security import non_public_host_block_reason
from primr.utils.url_helpers import public_web_url

MAX_LEADERSHIP_FILES = 120
MAX_LEADERSHIP_FILE_BYTES = 2_000_000
MAX_EXTRACTED_SOURCES = 50

_LEADERSHIP_PATH_SEGMENTS = frozenset(
    {
        "leadership",
        "leaders",
        "executive",
        "executives",
        "team",
        "our-team",
        "management",
        "about",
        "about-us",
        "board",
        "board-of-directors",
        "founders",
        "people",
        "who-we-are",
    }
)

_JSONLD_SCRIPT_RE = re.compile(
    r"<script[^>]*type\s*=\s*['\"]application/ld\+json['\"][^>]*>(.*?)</script>",
    re.IGNORECASE | re.DOTALL,
)

_URL_RE = re.compile(r"https?://[^\s<>()\"'\]]+")
_INLINE_DELIM_RE = re.compile(r"^(?P<name>[^|\-,:]{3,60}?)\s*(?:\|| - |, |: )\s*(?P<role>.{2,90})$")

_TITLE_KEYWORDS_RE = re.compile(
    r"\b(?:"
    r"chief\s+[a-z][a-z\s&/-]{1,35}\s+officer"
    r"|ceo|cfo|cto|coo|cio|ciso|cmo|cpo|cro|cdo|chro"
    r"|co-?founder|founder"
    r"|president|chair(?:man|woman|person)?(?:\s+of\s+the\s+board)?"
    r"|managing\s+director|general\s+counsel"
    r"|executive\s+vice\s+president|senior\s+vice\s+president|vice\s+president"
    r"|evp|svp|vp(?:\s+of|\s+[a-z])"
    r"|head\s+of\s+[a-z]"
    r"|director\s+of\s+[a-z]"
    r"|board\s+member"
    r")\b",
    re.IGNORECASE,
)

_NON_PERSON_PHRASES = frozenset(
    {
        "about us",
        "board of directors",
        "company leadership",
        "contact us",
        "executive leadership",
        "executive team",
        "leadership team",
        "learn more",
        "management team",
        "meet our team",
        "meet the team",
        "our board",
        "our company",
        "our founders",
        "our leadership",
        "our team",
        "read bio",
        "read more",
        "senior leadership",
        "view bio",
        "who we are",
    }
)

_PERSON_PARTICLES = frozenset({"da", "de", "del", "della", "di", "du", "la", "le", "van", "von"})
_NAME_TOKEN_RE = re.compile(r"^(?:[A-Z][a-zA-Z'-]{1,24}|[A-Z]\.)$")


def extract_first_party_leadership_sources(
    working_folder: str | Path | None,
    *,
    company_name: str,
    website: str,
    max_files: int = MAX_LEADERSHIP_FILES,
) -> tuple[LeadershipSource, ...]:
    """Extract deterministic first-party leadership sources from a working folder."""
    if not working_folder or not company_name.strip() or not website.strip():
        return ()

    root = Path(working_folder)
    if not root.is_dir() or path_contains_link_or_reparse_point(root):
        return ()

    pages = _load_local_first_party_pages(root, website=website, max_files=max(1, max_files))
    if not pages:
        return ()

    results: list[LeadershipSource] = []
    seen: set[tuple[str, str, str]] = set()
    for page_url, body, retrieved_at in pages:
        candidates = _extract_jsonld_candidates(body)
        if _is_leadership_path(page_url):
            candidates.extend(_extract_text_candidates(body))
        for name, role, passage, profile_urls in candidates:
            key = (_norm(name), _norm(role), page_url)
            if key in seen:
                continue
            seen.add(key)
            results.append(
                LeadershipSource(
                    url=page_url,
                    source_kind=SourceKind.COMPANY_PAGE,
                    access=AccessStatus.RETRIEVED,
                    subject_name=name,
                    role=role,
                    company=company_name.strip(),
                    passage=passage[:240],
                    published_on=None,
                    retrieved_at=retrieved_at,
                    company_linked=True,
                    self_asserted=False,
                    profile_urls=profile_urls,
                )
            )
            if len(results) >= MAX_EXTRACTED_SOURCES:
                return tuple(results)
    return tuple(results)


def _load_local_first_party_pages(
    root: Path,
    *,
    website: str,
    max_files: int,
) -> list[tuple[str, str, str]]:
    pages: list[tuple[str, str, str]] = []
    seen_urls: set[str] = set()

    raw_dir = root / "_raw_scrapes"
    if raw_dir.is_dir() and not path_contains_link_or_reparse_point(raw_dir):
        candidates = sorted(
            path
            for path in raw_dir.iterdir()
            if path.is_file()
            and path.suffix.lower() == ".txt"
            and not path.name.startswith(("_", "ext_"))
        )[:max_files]
        for path in candidates:
            parsed = _read_raw_scrape_file(path, website=website)
            if parsed is None:
                continue
            page_url, body, retrieved_at = parsed
            if page_url not in seen_urls:
                seen_urls.add(page_url)
                pages.append((page_url, body, retrieved_at))

    scraped_file = root / "scraped_content.txt"
    if scraped_file.is_file() and not path_is_linked_or_nonregular_file(scraped_file):
        for page_url, body, retrieved_at in _read_scraped_content_file(
            scraped_file, website=website
        ):
            if page_url not in seen_urls:
                seen_urls.add(page_url)
                pages.append((page_url, body, retrieved_at))

    return pages


def _read_bounded_text(path: Path) -> tuple[str, str] | None:
    if path_is_linked_or_nonregular_file(path):
        return None
    try:
        stat_result = path.stat()
        if stat_result.st_size <= 0 or stat_result.st_size > MAX_LEADERSHIP_FILE_BYTES:
            return None
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    retrieved_at = (
        datetime.fromtimestamp(stat_result.st_mtime, tz=UTC).replace(microsecond=0).isoformat()
    )
    return text, retrieved_at


def _read_raw_scrape_file(path: Path, *, website: str) -> tuple[str, str, str] | None:
    loaded = _read_bounded_text(path)
    if loaded is None:
        return None
    text, retrieved_at = loaded
    raw_url = ""
    for line in text.splitlines()[:8]:
        if line.startswith("URL:"):
            raw_url = line.split(":", 1)[1].strip()
            break
    page_url = _validated_first_party_url(raw_url, website)
    if page_url is None:
        return None
    sep = "-" * 60
    body = text.split(sep, 1)[1].strip() if sep in text else text.strip()
    if not body:
        return None
    return page_url, body, retrieved_at


def _read_scraped_content_file(path: Path, *, website: str) -> list[tuple[str, str, str]]:
    loaded = _read_bounded_text(path)
    if loaded is None:
        return []
    text, retrieved_at = loaded
    sep = "=" * 60
    chunks = text.split(sep)
    pages: list[tuple[str, str, str]] = []
    index = 1
    while index + 1 < len(chunks):
        header = chunks[index].strip()
        body = chunks[index + 1].strip()
        index += 2
        if not header.startswith("URL:") or not body:
            continue
        raw_url = header.split(":", 1)[1].strip()
        page_url = _validated_first_party_url(raw_url, website)
        if page_url is not None:
            pages.append((page_url, body, retrieved_at))
    return pages


def _validated_first_party_url(raw_url: str, website: str) -> str | None:
    if not raw_url:
        return None
    clean = public_web_url(raw_url)
    if clean is None:
        return None
    if not belongs_to_website(clean, website):
        return None
    return clean


def _is_leadership_path(url: str) -> bool:
    try:
        path = urlparse(url).path.lower()
    except ValueError:
        return False
    segments = [seg for seg in path.split("/") if seg]
    return any(seg in _LEADERSHIP_PATH_SEGMENTS for seg in segments)


def _extract_jsonld_candidates(
    body: str,
) -> list[tuple[str, str, str, tuple[str, ...]]]:
    matches = _JSONLD_SCRIPT_RE.findall(body)
    if not matches:
        return []
    found: list[tuple[str, str, str, tuple[str, ...]]] = []
    for raw_block in matches[:20]:
        try:
            payload = json.loads(raw_block.strip())
        except (ValueError, TypeError):
            continue
        _collect_jsonld_nodes(payload, found)
    return found


def _collect_jsonld_nodes(
    node: Any,
    found: list[tuple[str, str, str, tuple[str, ...]]],
    *,
    default_role: str | None = None,
) -> None:
    if isinstance(node, list):
        for item in node[:50]:
            _collect_jsonld_nodes(item, found, default_role=default_role)
        return
    if not isinstance(node, dict):
        return

    graph = node.get("@graph")
    if isinstance(graph, list):
        _collect_jsonld_nodes(graph, found)

    node_types = _jsonld_types(node.get("@type"))
    if "person" in node_types or default_role is not None:
        raw_name = node.get("name")
        raw_title = node.get("jobTitle") or default_role
        if isinstance(raw_name, str) and isinstance(raw_title, str):
            name = _clean_line(raw_name)
            role = _clean_line(raw_title)
            if _is_valid_person_name(name) and _is_valid_role(role):
                profiles = _extract_same_as_urls(node.get("sameAs"))
                found.append((name, role, f"JSON-LD Person: {name}, {role}", profiles))

    if "organization" in node_types or "corporation" in node_types:
        for key, fallback in (
            ("founder", "Founder"),
            ("founders", "Founder"),
            ("employee", None),
            ("employees", None),
            ("member", None),
            ("members", None),
        ):
            child = node.get(key)
            if child is not None:
                _collect_jsonld_nodes(child, found, default_role=fallback)


def _jsonld_types(raw_type: Any) -> set[str]:
    if isinstance(raw_type, str):
        return {raw_type.strip().casefold()}
    if isinstance(raw_type, list):
        return {str(item).strip().casefold() for item in raw_type if isinstance(item, str)}
    return set()


def _extract_same_as_urls(raw: Any) -> tuple[str, ...]:
    values: list[str]
    if isinstance(raw, str):
        values = [raw]
    elif isinstance(raw, list):
        values = [item for item in raw if isinstance(item, str)]
    else:
        return ()
    urls: list[str] = []
    for item in values:
        cleaned = _public_profile_url(item)
        if cleaned and cleaned not in urls:
            urls.append(cleaned)
            if len(urls) >= 5:
                break
    return tuple(urls)


def _extract_text_candidates(
    body: str,
) -> list[tuple[str, str, str, tuple[str, ...]]]:
    lines = [_strip_markdown_prefix(line) for line in body.splitlines()]
    found: list[tuple[str, str, str, tuple[str, ...]]] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line:
            index += 1
            continue

        inline = _INLINE_DELIM_RE.match(line)
        if inline:
            name = _clean_line(inline.group("name"))
            role_raw = inline.group("role")
            profile_urls = _extract_profile_urls(role_raw)
            role = _clean_line(_URL_RE.sub("", role_raw))
            if _is_valid_person_name(name) and _is_valid_role(role):
                if index + 1 < len(lines) and not profile_urls:
                    profile_urls = _extract_profile_urls(lines[index + 1])
                found.append((name, role, line, profile_urls))
                index += 1
                continue

        if _is_valid_person_name(line):
            next_idx = index + 1
            if next_idx < len(lines) and not lines[next_idx]:
                next_idx += 1
            if next_idx < len(lines):
                role_line = lines[next_idx]
                profile_urls = _extract_profile_urls(role_line)
                role = _clean_line(_URL_RE.sub("", role_line))
                if _is_valid_role(role):
                    if next_idx + 1 < len(lines) and not profile_urls:
                        profile_urls = _extract_profile_urls(lines[next_idx + 1])
                    found.append((line, role, f"{line} - {role}", profile_urls))
                    index = next_idx + 1
                    continue

        index += 1
    return found


def _strip_markdown_prefix(line: str) -> str:
    text = line.strip()
    text = re.sub(r"^(?:#{1,6}\s+|[-*+]\s+)", "", text)
    text = text.replace("**", "").replace("__", "").strip()
    return " ".join(text.split())


def _clean_line(text: str) -> str:
    cleaned = " ".join(text.split()).strip(" -|,;:")
    return cleaned


def _extract_profile_urls(text: str) -> tuple[str, ...]:
    urls: list[str] = []
    for raw in _URL_RE.findall(text):
        cleaned = _public_profile_url(raw.rstrip(".,;)"))
        if cleaned and cleaned not in urls:
            urls.append(cleaned)
            if len(urls) >= 5:
                break
    return tuple(urls)


def _public_profile_url(raw: str) -> str | None:
    """Keep a canonical public http(s) URL and drop loopback or private hosts."""
    cleaned = public_web_url(raw)
    if not cleaned:
        return None
    host = urlsplit(cleaned).hostname or ""
    if non_public_host_block_reason(host) is not None:
        return None
    return cleaned


def _is_valid_person_name(value: str) -> bool:
    if not value or len(value) > 60:
        return False
    if any(char.isdigit() for char in value):
        return False
    if value.casefold() in _NON_PERSON_PHRASES:
        return False
    if _TITLE_KEYWORDS_RE.search(value):
        return False
    tokens = value.split()
    if not 2 <= len(tokens) <= 4:
        return False
    for idx, token in enumerate(tokens):
        if idx > 0 and idx < len(tokens) - 1 and token.lower() in _PERSON_PARTICLES:
            continue
        if not _NAME_TOKEN_RE.match(token):
            return False
    return True


def _is_valid_role(value: str) -> bool:
    if not value or len(value) > 85:
        return False
    if len(value.split()) > 10:
        return False
    if value.endswith((".", "!", "?")):
        return False
    return bool(_TITLE_KEYWORDS_RE.search(value))


def _norm(value: str) -> str:
    return " ".join(value.casefold().replace(".", " ").split())


__all__ = ["extract_first_party_leadership_sources"]
