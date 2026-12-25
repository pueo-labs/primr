"""The ``primr render`` subcommand: convert a Markdown report to DOCX (+ TXT).

Primr's provider-backed pipeline renders DOCX internally, but the Primr Zero /
host-assisted path writes Markdown directly and had no way to reach that
converter, so host-written dossiers stayed Markdown-only. This verb exposes the
existing ``markdown_to_docx`` renderer as a standalone, zero-cost step (no
model calls, no network), so any Markdown report gets the same ``.docx`` and
``.txt`` artifacts as a paid run plus an optional machine-readable completion
manifest when finishing a Primr Zero bundle.

Dispatched from ``primr.core.cli`` like the other noun/verb subcommands.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from primr.core.cli_command_output import (
    emit_json,
    report_command_error,
    suppress_json_command_stdout,
)
from primr.core.host_completion_manifest import (
    build_host_completion_manifest,
    default_completion_manifest_path,
    write_host_completion_manifest,
)
from primr.utils.console import console

if TYPE_CHECKING:
    from primr.output.collection_coverage import CollectionCoverage


def is_render_command(args: list[str] | None) -> bool:
    """Return True for a ``primr render ...`` invocation."""
    argv = args if args is not None else sys.argv[1:]
    return len(argv) >= 1 and argv[0] == "render"


def _create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="primr render",
        description="Convert a Markdown report to DOCX (and TXT). Zero cost: no model calls.",
    )
    parser.add_argument("report", help="Path to the Markdown (.md) report to render.")
    parser.add_argument("--title", default=None, help="Optional document title override.")
    parser.add_argument("--subtitle", default=None, help="Optional document subtitle.")
    parser.add_argument("--no-txt", action="store_true", help="Skip the plain-text (.txt) sibling.")
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Write artifacts here instead of beside the source file.",
    )
    parser.add_argument(
        "--evidence-bundle", help="Verified prep bundle supplying collection counts."
    )
    manifest_group = parser.add_mutually_exclusive_group()
    manifest_group.add_argument(
        "--manifest",
        action="store_true",
        help="Write a sibling machine-readable completion manifest JSON.",
    )
    manifest_group.add_argument(
        "--no-manifest",
        action="store_true",
        help="Skip writing the completion manifest even when --evidence-bundle is supplied.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit one machine-readable JSON result object to stdout.",
    )
    return parser


def _fail_render(json_output: bool, error_type: str, message: str) -> int:
    return report_command_error(
        json_output=json_output,
        operation="render",
        error_type=error_type,
        message=message,
        exit_code=1,
    )


def run_render(args: list[str] | None) -> int:
    """Render a Markdown report to DOCX (+ TXT). Returns a process exit code."""
    argv = args if args is not None else sys.argv[1:]
    parsed = _create_parser().parse_args(argv[1:])
    json_output = bool(parsed.json)

    source = Path(parsed.report)
    if not source.is_file():
        return _fail_render(json_output, "not_found", f"Report not found: {source}")
    if not json_output and source.suffix.lower() not in {".md", ".markdown", ".txt"}:
        console.warn(f"Rendering a non-Markdown file ({source.suffix}); proceeding anyway.")

    try:
        markdown_text = source.read_text(encoding="utf-8")
    except Exception as exc:
        return _fail_render(json_output, "read_error", f"Could not read {source}: {exc}")
    if not markdown_text.strip():
        return _fail_render(json_output, "empty_report", f"Report is empty: {source}")

    from primr.output.final_artifact import canonicalize_final_markdown

    markdown_text = canonicalize_final_markdown(markdown_text)

    coverage: CollectionCoverage | None = None
    if parsed.evidence_bundle:
        from primr.core.collection_coverage import load_prep_coverage

        try:
            coverage = load_prep_coverage(parsed.evidence_bundle)
        except (OSError, ValueError) as exc:
            return _fail_render(
                json_output,
                "invalid_evidence_bundle",
                f"Cannot verify collection coverage: {exc}",
            )

    dest_dir = Path(parsed.output_dir) if parsed.output_dir else source.parent
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
    except Exception as exc:
        return _fail_render(
            json_output,
            "output_unwritable",
            f"Output directory not writable: {dest_dir} ({exc})",
        )

    stem = source.stem
    # Only pass an explicit --title. Auto-titling from the filename stripped the
    # first H1 (often "1. Executive Summary" on host-written Zero reports).
    title = parsed.title
    docx_path = dest_dir / f"{stem}.docx"

    prev_quiet = bool(getattr(console, "quiet", False))
    try:
        if json_output:
            console.quiet = True
        with suppress_json_command_stdout(json_output):
            from primr.output.markdown_converter import markdown_to_docx

            markdown_to_docx(
                markdown_text=markdown_text,
                output_path=docx_path,
                title=title,
                subtitle=parsed.subtitle,
                coverage=coverage,
            )
    except Exception as exc:
        return _fail_render(json_output, "render_failed", f"DOCX conversion failed: {exc}")
    finally:
        if json_output:
            console.quiet = prev_quiet

    if not docx_path.is_file() or docx_path.stat().st_size <= 0:
        return _fail_render(
            json_output, "render_failed", f"DOCX conversion produced no file: {docx_path}"
        )
    if not json_output:
        console.ok(f"DOCX: {docx_path}")

    written_txt_path: Path | None = None
    if not parsed.no_txt:
        txt_path = dest_dir / f"{stem}.txt"
        if txt_path.resolve() == source.resolve():
            written_txt_path = source
            if not json_output:
                console.info(f"TXT:  {source} (kept original input file)")
        else:
            try:
                from primr.utils.atomic_io import atomic_write_text

                atomic_write_text(txt_path, markdown_text)
                written_txt_path = txt_path
                if not json_output:
                    console.ok(f"TXT:  {txt_path}")
            except Exception as exc:
                if not json_output:
                    console.warn(f"TXT sibling skipped: {exc}")

    should_write_manifest = not parsed.no_manifest and (
        bool(parsed.manifest) or bool(parsed.evidence_bundle)
    )
    written_manifest_path: Path | None = None
    manifest_payload: dict[str, Any] | None = None
    if should_write_manifest or json_output:
        try:
            manifest_payload = build_host_completion_manifest(
                source_path=source,
                markdown_text=markdown_text,
                docx_path=docx_path,
                txt_path=written_txt_path,
                evidence_bundle_dir=parsed.evidence_bundle,
                coverage=coverage,
            )
        except ValueError as exc:
            return _fail_render(
                json_output,
                "invalid_evidence_bundle",
                f"Cannot inspect evidence bundle for completion manifest: {exc}",
            )

    if should_write_manifest and manifest_payload is not None:
        manifest_path = default_completion_manifest_path(dest_dir, stem)
        try:
            written_manifest_path = write_host_completion_manifest(manifest_path, manifest_payload)
            if not json_output:
                console.ok(f"Manifest: {written_manifest_path}")
        except Exception as exc:
            return _fail_render(
                json_output,
                "manifest_write_failed",
                f"Could not write completion manifest: {exc}",
            )

    if json_output:
        assert manifest_payload is not None
        emit_json(
            {
                "schema_version": "primr.render.v1",
                "operation": "render",
                "ok": True,
                "manifest_path": (
                    str(written_manifest_path) if written_manifest_path is not None else None
                ),
                "completion_manifest": manifest_payload,
            }
        )
    else:
        console.info("Rendered with no model calls or network requests ($0.00).")
    return 0
