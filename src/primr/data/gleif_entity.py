"""Keyless CC0 GLEIF corporate structure collector gated on verified LEIs.

Resolves corporate legal identity, jurisdiction, headquarters, legal form, and
direct/ultimate parent relationships strictly from a domain-anchored ISO 17442
LEI (Wikidata ``P856`` -> ``P1278``). Never performs fuzzy company-name search
against GLEIF, and routes all HTTP requests through ``safe_http_get``.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlparse

from primr.data.safe_http import safe_http_get
from primr.data.wikipedia_identity import (
    VerifiedCompanyIdentity,
    find_verified_company_identity,
)
from primr.utils.content_sanitizer import sanitize_for_llm
from primr.utils.logging_config import get_logger

logger = get_logger("data.gleif_entity")

GLEIF_API_BASE = "https://api.gleif.org/api/v1/lei-records"
MAX_GLEIF_BYTES = 1_000_000
GLEIF_MIN_INTERVAL_SECONDS = 0.05
_LEI_RE = re.compile(r"^[A-Z0-9]{18}\d{2}$")

CorporateStatus = Literal["captured", "not_applicable", "empty", "error"]
HttpGetFn = Callable[..., tuple[int | None, bytes | None, str | None]]

_rate_lock = threading.Lock()
_last_gleif_request_at: list[float] = [0.0]


@dataclass(frozen=True)
class CorporateStructureResult:
    """Verified legal-entity and parent ownership record from GLEIF CC0 API."""

    status: CorporateStatus
    reason: str = ""
    lei: str | None = None
    legal_name: str | None = None
    entity_status: str | None = None
    jurisdiction: str | None = None
    headquarters: str | None = None
    legal_form: str | None = None
    direct_parent_name: str | None = None
    direct_parent_lei: str | None = None
    ultimate_parent_name: str | None = None
    ultimate_parent_lei: str | None = None
    source_url: str | None = None

    def summary_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reason": self.reason,
            "lei": self.lei,
            "legal_name": self.legal_name,
            "entity_status": self.entity_status,
            "jurisdiction": self.jurisdiction,
            "headquarters": self.headquarters,
            "legal_form": self.legal_form,
            "direct_parent_name": self.direct_parent_name,
            "direct_parent_lei": self.direct_parent_lei,
            "ultimate_parent_name": self.ultimate_parent_name,
            "ultimate_parent_lei": self.ultimate_parent_lei,
            "source_url": self.source_url,
        }

    def to_dict(self) -> dict[str, Any]:
        payload = self.summary_dict()
        payload["schema"] = "primr.corporate-structure"
        payload["version"] = "1.0"
        return payload


def _clean_text(value: str, *, max_chars: int = 180) -> str:
    sanitized, _ = sanitize_for_llm(value)
    return " ".join(sanitized.replace("|", "/").split())[:max_chars]


def _gleif_headers(for_url: str) -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.api+json, application/json",
        "Accept-Encoding": "gzip, deflate",
    }
    host = urlparse(for_url).netloc
    if host:
        headers["Host"] = host
    return headers


def _pace_gleif_request() -> None:
    with _rate_lock:
        now = time.monotonic()
        wait = GLEIF_MIN_INTERVAL_SECONDS - (now - _last_gleif_request_at[0])
        if wait > 0:
            time.sleep(wait)
        _last_gleif_request_at[0] = time.monotonic()


def _default_http_get(
    url: str,
    *,
    timeout: float = 15.0,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    max_body_bytes: int = MAX_GLEIF_BYTES,
) -> tuple[int | None, bytes | None, str | None]:
    return safe_http_get(
        url,
        timeout=timeout,
        headers=headers,
        params=params,
        max_body_bytes=max_body_bytes,
        log_prefix="gleif",
    )


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _extract_legal_name(entity_node: dict[str, Any]) -> str | None:
    legal_name_node = _mapping(entity_node.get("legalName"))
    raw = str(legal_name_node.get("name") or "").strip()
    cleaned = _clean_text(raw) if raw else ""
    return cleaned or None


def _extract_headquarters(entity_node: dict[str, Any]) -> str | None:
    hq = _mapping(entity_node.get("headquartersAddress"))
    if not hq:
        hq = _mapping(entity_node.get("legalAddress"))
    parts: list[str] = []
    for key in ("city", "region", "country"):
        raw = str(hq.get(key) or "").strip()
        if raw:
            cleaned = _clean_text(raw, max_chars=80)
            if cleaned:
                parts.append(cleaned)
    return ", ".join(parts) if parts else None


def _extract_legal_form(entity_node: dict[str, Any]) -> str | None:
    legal_form = _mapping(entity_node.get("legalForm"))
    for key in ("other", "id"):
        raw = str(legal_form.get(key) or "").strip()
        if raw:
            cleaned = _clean_text(raw, max_chars=60)
            if cleaned:
                return cleaned
    return None


def _fetch_parent_info(
    lei: str,
    relation: Literal["direct-parent", "ultimate-parent"],
    *,
    http_get: HttpGetFn,
    timeout: float,
) -> tuple[str | None, str | None]:
    url = f"{GLEIF_API_BASE}/{lei}/{relation}"
    _pace_gleif_request()
    status, body, _ = http_get(
        url,
        timeout=timeout,
        headers=_gleif_headers(url),
        max_body_bytes=MAX_GLEIF_BYTES,
    )
    if status != 200 or not body:
        return None, None
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return None, None
    data = _mapping(_mapping(payload).get("data"))
    if not data:
        return None, None
    raw_lei = str(data.get("id") or "").strip().upper()
    parent_lei = raw_lei if _LEI_RE.fullmatch(raw_lei) else None
    attrs = _mapping(data.get("attributes"))
    entity = _mapping(attrs.get("entity"))
    parent_name = _extract_legal_name(entity)
    return parent_name, parent_lei


def collect_corporate_structure(
    company_name: str | None,
    website: str | None,
    *,
    verified_identity: VerifiedCompanyIdentity | None = None,
    http_get: HttpGetFn | None = None,
    timeout: float = 15.0,
) -> CorporateStructureResult:
    """Collect corporate structure and parent links strictly from a verified LEI."""
    fetcher = http_get or _default_http_get
    identity = verified_identity
    if identity is None:
        name = (company_name or "").strip()
        site = (website or "").strip()
        if not name or not site:
            return CorporateStructureResult(
                status="not_applicable",
                reason="company identity missing",
            )
        identity = find_verified_company_identity(
            name,
            site,
            http_get=fetcher,
            timeout=timeout,
        )

    if identity is None or not identity.lei:
        return CorporateStructureResult(
            status="not_applicable",
            reason="no domain-anchored LEI",
        )

    lei = identity.lei.strip().upper()
    if not _LEI_RE.fullmatch(lei):
        return CorporateStructureResult(
            status="not_applicable",
            reason="invalid LEI format",
        )

    source_url = f"{GLEIF_API_BASE}/{lei}"
    _pace_gleif_request()
    status, body, _ = fetcher(
        source_url,
        timeout=timeout,
        headers=_gleif_headers(source_url),
        max_body_bytes=MAX_GLEIF_BYTES,
    )
    if status == 404:
        return CorporateStructureResult(
            status="empty",
            reason="LEI record not found in GLEIF",
            lei=lei,
            source_url=source_url,
        )
    if status != 200 or not body:
        logger.info("GLEIF record unavailable for LEI %s (status=%s)", lei, status)
        return CorporateStructureResult(
            status="error",
            reason=f"GLEIF HTTP {status}",
            lei=lei,
            source_url=source_url,
        )

    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return CorporateStructureResult(
            status="error",
            reason="invalid GLEIF JSON",
            lei=lei,
            source_url=source_url,
        )

    data = _mapping(_mapping(payload).get("data"))
    attrs = _mapping(data.get("attributes"))
    entity = _mapping(attrs.get("entity"))
    legal_name = _extract_legal_name(entity)
    if not legal_name:
        return CorporateStructureResult(
            status="empty",
            reason="GLEIF record contained no legal name",
            lei=lei,
            source_url=source_url,
        )

    raw_status = str(entity.get("status") or "").strip()
    entity_status = _clean_text(raw_status, max_chars=40) if raw_status else None
    raw_jurisdiction = str(entity.get("jurisdiction") or "").strip()
    jurisdiction = _clean_text(raw_jurisdiction, max_chars=40) if raw_jurisdiction else None
    headquarters = _extract_headquarters(entity)
    legal_form = _extract_legal_form(entity)

    direct_name, direct_lei = _fetch_parent_info(
        lei, "direct-parent", http_get=fetcher, timeout=timeout
    )
    ultimate_name, ultimate_lei = _fetch_parent_info(
        lei, "ultimate-parent", http_get=fetcher, timeout=timeout
    )

    return CorporateStructureResult(
        status="captured",
        lei=lei,
        legal_name=legal_name,
        entity_status=entity_status,
        jurisdiction=jurisdiction,
        headquarters=headquarters,
        legal_form=legal_form,
        direct_parent_name=direct_name,
        direct_parent_lei=direct_lei,
        ultimate_parent_name=ultimate_name,
        ultimate_parent_lei=ultimate_lei,
        source_url=source_url,
    )


def render_corporate_structure_block(result: CorporateStructureResult) -> str:
    """Render a compact Markdown block for prompt and prep-packet inclusion."""
    if result.status != "captured" or not result.legal_name or not result.lei:
        return ""
    meta_parts: list[str] = []
    if result.entity_status:
        meta_parts.append(f"Status: {result.entity_status}")
    if result.jurisdiction:
        meta_parts.append(f"Jurisdiction: {result.jurisdiction}")
    if result.legal_form:
        meta_parts.append(f"Legal Form: {result.legal_form}")
    direct_line = (
        f"{result.direct_parent_name} (LEI: {result.direct_parent_lei or 'unknown'})"
        if result.direct_parent_name
        else "None reported (standalone or parent not indexed)"
    )
    ultimate_line = (
        f"{result.ultimate_parent_name} (LEI: {result.ultimate_parent_lei or 'unknown'})"
        if result.ultimate_parent_name
        else "None reported (standalone or parent not indexed)"
    )
    lines = [
        "=== CORPORATE STRUCTURE (GLEIF LEI) ===",
        f"Legal Name: {result.legal_name}",
        f"LEI: {result.lei}" + (f" ({', '.join(meta_parts)})" if meta_parts else ""),
    ]
    if result.headquarters:
        lines.append(f"Headquarters: {result.headquarters}")
    lines.extend(
        [
            f"Direct Parent: {direct_line}",
            f"Ultimate Parent: {ultimate_line}",
            f"Source: {result.source_url or ''}",
        ]
    )
    return "\n".join(lines)


__all__ = [
    "GLEIF_API_BASE",
    "MAX_GLEIF_BYTES",
    "CorporateStructureResult",
    "collect_corporate_structure",
    "render_corporate_structure_block",
]
