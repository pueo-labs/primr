"""Load frozen post-gap writer inputs from a completed fast-mode run folder.

Supports side-by-side writer evaluations without re-running live scraping,
search, or hiring collection (#409). Runs created before frozen-input
persistence landed fall back to ``_collection_cache.json`` (plus
``_frozen_hiring_block.txt`` if present) and surface every missing artifact
explicitly in ``degraded_missing``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from primr.core.fast_run_gaps import FROZEN_WRITER_INPUTS_NAME, FROZEN_WRITER_INPUTS_VERSION
from primr.core.fast_run_hiring import FROZEN_HIRING_BLOCK_NAME
from primr.utils.logging_config import get_logger

logger = get_logger("core.frozen_replay")

COLLECTION_CACHE_NAME = "_collection_cache.json"
FROZEN_CV_ENRICHMENT_NAME = "_frozen_cv_enrichment.json"


@dataclass(frozen=True)
class FrozenWriterInputs:
    """Frozen inputs needed to replay the workbook and section-writing stages."""

    run_dir: Path
    source: str
    company_label: str
    website: str | None
    raw_corpus: str
    external_sources_raw: str
    combined_insights: str
    summarized: str
    hiring_block: str
    source_urls: tuple[str, ...]
    external_text_parts: tuple[str, ...]
    external_raw_parts: tuple[str, ...]
    hypothesis_block: str = ""
    cv_enrichment_sections: tuple[dict[str, Any], ...] = ()
    degraded_missing: tuple[str, ...] = field(default_factory=tuple)

    @property
    def is_complete(self) -> bool:
        """True when all post-gap writer inputs loaded directly from the snapshot."""
        return not self.degraded_missing

    def inventory(self) -> dict[str, Any]:
        """Return a body-free summary of the loaded frozen artifacts."""
        return {
            "run_dir": str(self.run_dir),
            "source": self.source,
            "is_complete": self.is_complete,
            "degraded_missing": list(self.degraded_missing),
            "company_label": self.company_label,
            "website": self.website,
            "raw_corpus_chars": len(self.raw_corpus),
            "external_sources_raw_chars": len(self.external_sources_raw),
            "combined_insights_chars": len(self.combined_insights),
            "hiring_block_chars": len(self.hiring_block),
            "source_url_count": len(self.source_urls),
            "cv_enrichment_sections": len(self.cv_enrichment_sections),
        }


def _load_json_dict(path: Path) -> dict[str, Any] | None:
    try:
        if not path.is_file() or path.stat().st_size <= 0:
            return None
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _load_cv_enrichment(run_dir: Path) -> tuple[tuple[dict[str, Any], ...], bool]:
    payload = _load_json_dict(run_dir / FROZEN_CV_ENRICHMENT_NAME)
    if payload is None:
        return (), False
    sections = payload.get("sections")
    if not isinstance(sections, list):
        return (), False
    return tuple(row for row in sections if isinstance(row, dict)), True


def _load_hiring_block_fallback(run_dir: Path) -> tuple[str, bool]:
    path = run_dir / FROZEN_HIRING_BLOCK_NAME
    try:
        if path.is_file():
            return path.read_text(encoding="utf-8"), True
    except OSError as exc:
        logger.debug("Could not read frozen hiring block %s: %s", path, exc)
    return "", False


def _str_tuple(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(str(item) for item in value)


def load_frozen_writer_inputs(run_dir: str | Path) -> FrozenWriterInputs:
    """Load frozen writer inputs from *run_dir*, raising ValueError if unusable."""
    root = Path(run_dir).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"Run directory does not exist: {root}")

    cv_sections, has_cv = _load_cv_enrichment(root)
    frozen = _load_json_dict(root / FROZEN_WRITER_INPUTS_NAME)
    if frozen is not None and frozen.get("version") == FROZEN_WRITER_INPUTS_VERSION:
        missing: list[str] = []
        if not has_cv:
            missing.append(FROZEN_CV_ENRICHMENT_NAME)
        website = frozen.get("website")
        return FrozenWriterInputs(
            run_dir=root,
            source=FROZEN_WRITER_INPUTS_NAME,
            company_label=str(frozen.get("company_label") or root.name),
            website=str(website) if isinstance(website, str) and website else None,
            raw_corpus=str(frozen.get("raw_corpus") or ""),
            external_sources_raw=str(frozen.get("external_sources_raw") or ""),
            combined_insights=str(frozen.get("combined_insights") or ""),
            summarized=str(frozen.get("summarized") or ""),
            hiring_block=str(frozen.get("hiring_block") or ""),
            source_urls=_str_tuple(frozen.get("source_urls")),
            external_text_parts=_str_tuple(frozen.get("external_text_parts")),
            external_raw_parts=_str_tuple(frozen.get("external_raw_parts")),
            hypothesis_block=str(frozen.get("hypothesis_block") or ""),
            cv_enrichment_sections=cv_sections,
            degraded_missing=tuple(missing),
        )

    cache = _load_json_dict(root / COLLECTION_CACHE_NAME)
    if cache is None:
        raise ValueError(
            f"Neither {FROZEN_WRITER_INPUTS_NAME} nor {COLLECTION_CACHE_NAME} found in {root}"
        )

    from primr.core.fast_run_collection import _pools_from_external_data
    from primr.core.insights_assembly import build_combined_insights, build_external_sources_raw

    external_raw = cache.get("external_data")
    external_data = (
        {str(k): str(v) for k, v in external_raw.items()} if isinstance(external_raw, dict) else {}
    )
    source_urls, _seen, ext_text_parts, ext_raw_parts = _pools_from_external_data(external_data)
    hiring_block, has_hiring = _load_hiring_block_fallback(root)
    summarized = str(cache.get("summarized") or "")
    raw_corpus = str(cache.get("raw_corpus") or "")
    degraded: list[str] = ["post_gap_sources"]
    if not has_hiring:
        degraded.append(FROZEN_HIRING_BLOCK_NAME)
    if not has_cv:
        degraded.append(FROZEN_CV_ENRICHMENT_NAME)

    return FrozenWriterInputs(
        run_dir=root,
        source=COLLECTION_CACHE_NAME,
        company_label=root.name,
        website=None,
        raw_corpus=raw_corpus,
        external_sources_raw=build_external_sources_raw(ext_raw_parts, hiring_block),
        combined_insights=build_combined_insights(summarized, ext_text_parts, hiring_block),
        summarized=summarized,
        hiring_block=hiring_block,
        source_urls=tuple(source_urls),
        external_text_parts=tuple(ext_text_parts),
        external_raw_parts=tuple(ext_raw_parts),
        cv_enrichment_sections=cv_sections,
        degraded_missing=tuple(degraded),
    )


__all__ = [
    "COLLECTION_CACHE_NAME",
    "FROZEN_CV_ENRICHMENT_NAME",
    "FrozenWriterInputs",
    "load_frozen_writer_inputs",
]
