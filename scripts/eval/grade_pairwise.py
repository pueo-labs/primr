"""Pairwise, bias-controlled grading of briefs on matched sections or whole reports.

Implements the June 2026 LLM-as-judge consensus so a screen is defensible:
- Pairwise (A vs B), not absolute 1-10 scoring (less noisy, less length-biased).
- Position bias: every pair is judged in BOTH orders; an order-dependent verdict
  is recorded as a tie (and counted explicitly via position_flips / flip_rate).
- Length bias: the judge contract explicitly says not to reward length/padding.
- Self-preference: a 3-judge panel across families (OpenAI + xAI + Gemini). The
  Anthropic family is excluded as a judge because it is a candidate writer.
  Per-judge results are reported so same-family pairings are visible, not hidden.
- Pinned contract: temperature 0, fixed rubric prompt.

Model judges (including whole-report pairwise screens) are explicitly tagged
`"role": "second_opinion_only"`; human blind reads remain the release gate.

    uv run python scripts/eval/grade_pairwise.py \
        --baseline "output/<standard>.md" --candidate "output/<premium>.md" \
        --mode whole-report --evidence-dir "working/<company>" \
        --label whole-report-screen
"""

from __future__ import annotations

import argparse
import inspect
import json
import re
from collections.abc import Sequence
from itertools import combinations
from pathlib import Path
from typing import Any, Literal

from primr.ai.providers import KNOWN_PROVIDERS, build_provider
from primr.config.env import load_primr_env
from primr.core.frozen_replay import FrozenWriterInputs, load_frozen_writer_inputs
from primr.qa.calibration_measurement import wilson_lower_bound
from primr.utils.console import console
from primr.utils.content_sanitizer import fence_untrusted

DEFAULT_MAX_EVIDENCE_CHARS = 24000
DEFAULT_MAX_REPORT_CHARS = 60000

ShortVerdict = Literal["base", "cand", "tie"]
LongVerdict = Literal["baseline", "candidate", "tie"]

_SHORT_TO_LONG: dict[str, LongVerdict] = {
    "base": "baseline",
    "cand": "candidate",
    "tie": "tie",
}

# Matched analytical sections to compare head-to-head (skipped if absent in either
# brief). Chosen to exercise analysis, not boilerplate.
SECTIONS = [
    "Executive Summary",
    "SWOT Analysis",
    "Strategic Positioning Hypothesis",
    "Competitive Landscape",
    "Strategic Tensions",
]

# 3-judge panel across families. Anthropic is excluded because it writes a
# candidate, so using it as judge would introduce self-preference.
JUDGES = [
    ("openai", "gpt-6-luna"),
    ("xai", "grok-4.7"),
    ("gemini", "gemini-3.5-flash-lite"),
]

RUBRIC = (
    "You are grading two excerpts (A and B) - the SAME section of a strategic "
    "company brief, written by two different systems. Pick which is the stronger "
    "STRATEGIC ANALYSIS, judging: analytical depth (non-obvious insight, causal "
    "reasoning), specificity (concrete facts/numbers over generic claims), "
    "actionability (useful to a decision-maker), and factual care (claims are "
    "careful, not overconfident). Do NOT reward length, verbosity, or padding - "
    "if one is longer but not better, that is not a point in its favour. "
    'Reply with ONLY compact JSON: {"winner": "A" | "B" | "tie", "reason": "<=15 words"}.'
)

WHOLE_REPORT_RUBRIC = (
    "You are grading two full strategic company reports (A and B) written by two "
    "different systems for the same target company. Pick which report is stronger "
    "OVERALL, judging: whole-report coherence (one integrated strategic thesis rather "
    "than stitched or contradictory fragments), non-repetition (minimal boilerplate or "
    "cross-section restatement), decision usefulness (clear strategic choices, "
    "trade-offs, and priorities), evidence grounding (concrete sourced facts rather "
    "than generic claims), and explicit uncertainty (honest gaps rather than filler "
    "or false precision). Do NOT reward length, verbosity, or padding - if one "
    "report is longer but repetitive or padded, that is a weakness, not a point "
    "in its favour. "
    'Reply with ONLY compact JSON: {"winner": "A" | "B" | "tie", "reason": "<=15 words"}.'
)


def _provider(name: str):
    entry = next((p for p in KNOWN_PROVIDERS if p.name == name), None)
    return build_provider(entry) if entry else None


def _sections(md: str) -> dict[str, str]:
    """Split a brief into {heading: body} by level-2 markdown headings."""
    out: dict[str, str] = {}
    cur, buf = None, []
    for line in md.splitlines():
        m = re.match(r"^##\s+(.*)", line)
        if m:
            if cur is not None:
                out[cur.strip()] = "\n".join(buf).strip()
            cur, buf = m.group(1), []
        elif cur is not None:
            buf.append(line)
    if cur is not None:
        out[cur.strip()] = "\n".join(buf).strip()
    return out


def _match(want: str, have: dict[str, str]) -> str | None:
    for k in have:
        if want.lower() in k.lower():
            return k
    return None


def _bound_text(text: str, max_chars: int, *, label: str = "report") -> str:
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    marker = f"\n\n[{label} truncated at {max_chars} chars]"
    keep = max(0, max_chars - len(marker))
    return text[:keep] + marker


def build_evidence_digest(inputs: FrozenWriterInputs, *, max_chars: int) -> str:
    """Build a bounded, spotlight-fenced evidence digest from frozen writer inputs."""
    meta_lines = [f"Company: {inputs.company_label}"]
    if inputs.website:
        meta_lines.append(f"Website: {inputs.website}")
    meta_lines.append(f"Snapshot source: {inputs.source}")
    if inputs.degraded_missing:
        meta_lines.append(f"Missing frozen fields: {', '.join(inputs.degraded_missing)}")

    blocks = ["\n".join(meta_lines)]
    if inputs.combined_insights.strip():
        blocks.append(inputs.combined_insights.strip())
    else:
        for heading, body in (
            ("Summarized Insights", inputs.summarized),
            ("Hiring Signals", inputs.hiring_block),
            ("Raw Corpus", inputs.raw_corpus),
            ("External Sources", inputs.external_sources_raw),
        ):
            if body.strip():
                blocks.append(f"### {heading}\n{body.strip()}")
    if inputs.hypothesis_block.strip():
        blocks.append(f"### Hypotheses\n{inputs.hypothesis_block.strip()}")

    bounded = _bound_text("\n\n".join(blocks), max_chars, label="evidence")
    return fence_untrusted("frozen_evidence", bounded)


def _judge_once(
    prov,
    model: str,
    sec: str,
    a: str,
    b: str,
    *,
    rubric: str = RUBRIC,
    evidence_block: str = "",
) -> str:
    prompt_parts = [rubric]
    if evidence_block:
        prompt_parts.append(evidence_block)
    prompt_parts.append(f"Section: {sec}")
    prompt_parts.append(f"[A]\n{a}")
    prompt_parts.append(f"[B]\n{b}")
    msg = [
        {"role": "system", "content": "You are a precise, unbiased evaluator."},
        {"role": "user", "content": "\n\n".join(prompt_parts)},
    ]
    try:
        resp = prov.chat(msg, model=model, max_tokens=120, temperature=0.0)
    except Exception as e:
        return f"error:{str(e)[:40]}"
    raw = resp.text.strip()
    s, e = raw.find("{"), raw.rfind("}")
    if s >= 0 and e > s:
        try:
            winner = str(json.loads(raw[s : e + 1]).get("winner", "tie")).strip().upper()
            return winner if winner in ("A", "B", "TIE") else "TIE"
        except (json.JSONDecodeError, ValueError):
            pass
    return "TIE"


def _invoke_judge(
    prov,
    model: str,
    sec: str,
    a: str,
    b: str,
    *,
    rubric: str,
    evidence_block: str,
) -> str:
    if rubric == RUBRIC and not evidence_block:
        return _judge_once(prov, model, sec, a, b)
    target = getattr(_judge_once, "side_effect", None)
    fn = target if callable(target) else _judge_once
    sig = inspect.signature(fn)
    accepts_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    if accepts_kwargs or ("rubric" in sig.parameters and "evidence_block" in sig.parameters):
        return _judge_once(prov, model, sec, a, b, rubric=rubric, evidence_block=evidence_block)
    sec_ctx = f"{sec}\n\n{evidence_block}" if evidence_block else sec
    return _judge_once(prov, model, sec_ctx, a, b)


def _map_raw_verdict(raw: str, *, order: Literal["ab", "ba"]) -> ShortVerdict:
    if raw.startswith("error"):
        return "tie"
    if raw == "A":
        return "base" if order == "ab" else "cand"
    if raw == "B":
        return "cand" if order == "ab" else "base"
    return "tie"


def _verdict_detail(
    prov,
    model: str,
    sec: str,
    base: str,
    cand: str,
    *,
    rubric: str = RUBRIC,
    evidence_block: str = "",
) -> dict[str, Any]:
    ab_raw = _invoke_judge(
        prov, model, sec, base, cand, rubric=rubric, evidence_block=evidence_block
    )
    ba_raw = _invoke_judge(
        prov, model, sec, cand, base, rubric=rubric, evidence_block=evidence_block
    )
    v1 = _map_raw_verdict(ab_raw, order="ab")
    v2 = _map_raw_verdict(ba_raw, order="ba")
    position_flip = ab_raw in ("A", "B") and ab_raw == ba_raw
    order_disagreement = v1 != v2
    verdict: ShortVerdict = (
        "tie" if ab_raw.startswith("error") or ba_raw.startswith("error") or v1 != v2 else v1
    )
    return {
        "ab_raw": ab_raw,
        "ba_raw": ba_raw,
        "v1": v1,
        "v2": v2,
        "verdict": verdict,
        "position_flip": position_flip,
        "order_disagreement": order_disagreement,
    }


def _verdict(prov, model, sec, base, cand) -> str:
    """Both orderings; order-dependent => tie. Returns 'candidate'|'baseline'|'tie'."""
    detail = _verdict_detail(prov, model, sec, base, cand)
    return _SHORT_TO_LONG[str(detail["verdict"])]


def _judge_id(name: str, model: str) -> str:
    return f"{name}:{model}" if model else name


def _summarize_per_judge(
    judge_ids: list[str],
    item_records: list[dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    per_judge_stats: dict[str, dict[str, Any]] = {}
    total_cand = 0
    total_base = 0
    total_tie = 0
    total_flips = 0
    total_disagreements = 0

    for jid in judge_ids:
        counts: dict[str, int] = {"cand": 0, "base": 0, "tie": 0}
        flips = 0
        disagreements = 0
        for item in item_records:
            detail = item["per_judge"].get(jid)
            if detail is None:
                continue
            counts[detail["verdict"]] += 1
            if detail["position_flip"]:
                flips += 1
            if detail["order_disagreement"]:
                disagreements += 1

        n_items = counts["cand"] + counts["base"] + counts["tie"]
        decisive = counts["cand"] + counts["base"]
        win_rate = (counts["cand"] / decisive) if decisive > 0 else None
        wlb = wilson_lower_bound(counts["cand"], decisive) if decisive > 0 else None
        flip_rate = (flips / n_items) if n_items > 0 else 0.0

        per_judge_stats[jid] = {
            "counts": counts,
            "total_items": n_items,
            "decisive_trials": decisive,
            "position_flips": flips,
            "position_flip_rate": flip_rate,
            "order_disagreements": disagreements,
            "cand_win_rate": win_rate,
            "cand_wilson_lower_bound": wlb,
        }
        total_cand += counts["cand"]
        total_base += counts["base"]
        total_tie += counts["tie"]
        total_flips += flips
        total_disagreements += disagreements

    overall_decisive = total_cand + total_base
    overall_trials = overall_decisive + total_tie
    overall = {
        "decisive_trials": overall_decisive,
        "total_trials": overall_trials,
        "cand_wins": total_cand,
        "base_wins": total_base,
        "ties": total_tie,
        "cand_win_rate": (total_cand / overall_decisive) if overall_decisive > 0 else None,
        "cand_wilson_lower_bound": (
            wilson_lower_bound(total_cand, overall_decisive) if overall_decisive > 0 else None
        ),
        "position_flips": total_flips,
        "position_flip_rate": (total_flips / overall_trials) if overall_trials > 0 else 0.0,
        "order_disagreements": total_disagreements,
    }
    return per_judge_stats, overall


def _compute_pairwise_agreement(
    judge_ids: list[str],
    item_records: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    agreement: dict[str, dict[str, Any]] = {}
    for j1, j2 in combinations(judge_ids, 2):
        shared_pairs: list[tuple[str, str]] = []
        decisive_pairs: list[tuple[str, str]] = []
        for item in item_records:
            d1 = item["per_judge"].get(j1)
            d2 = item["per_judge"].get(j2)
            if d1 is None or d2 is None:
                continue
            v1, v2 = str(d1["verdict"]), str(d2["verdict"])
            shared_pairs.append((v1, v2))
            if v1 in ("cand", "base") and v2 in ("cand", "base"):
                decisive_pairs.append((v1, v2))

        shared_count = len(shared_pairs)
        shared_decisive = len(decisive_pairs)
        all_rate = (
            sum(1 for v1, v2 in shared_pairs if v1 == v2) / shared_count
            if shared_count > 0
            else 0.0
        )
        decisive_rate = (
            sum(1 for v1, v2 in decisive_pairs if v1 == v2) / shared_decisive
            if shared_decisive > 0
            else None
        )
        agreement[f"{j1}_vs_{j2}"] = {
            "all_items_rate": all_rate,
            "decisive_items_rate": decisive_rate,
            "shared_items": shared_count,
            "shared_decisive_items": shared_decisive,
        }
    return agreement


def evaluate_pairwise(
    *,
    baseline_text: str,
    candidate_text: str,
    label: str,
    judges: Sequence[tuple[str, str, Any]],
    mode: Literal["sections", "whole-report"] = "sections",
    evidence_inputs: FrozenWriterInputs | None = None,
    max_evidence_chars: int = DEFAULT_MAX_EVIDENCE_CHARS,
    max_report_chars: int = DEFAULT_MAX_REPORT_CHARS,
) -> dict[str, Any]:
    """Run pairwise comparison across resolved judges and compute structured summary."""
    rubric = WHOLE_REPORT_RUBRIC if mode == "whole-report" else RUBRIC
    evidence_block = (
        build_evidence_digest(evidence_inputs, max_chars=max_evidence_chars)
        if evidence_inputs is not None
        else ""
    )

    pairs: list[tuple[str, str, str]] = []
    if mode == "whole-report":
        pairs.append(
            (
                "Whole Report",
                _bound_text(baseline_text, max_report_chars, label="baseline"),
                _bound_text(candidate_text, max_report_chars, label="candidate"),
            )
        )
    else:
        base_secs = _sections(baseline_text)
        cand_secs = _sections(candidate_text)
        for want in SECTIONS:
            bk, ck = _match(want, base_secs), _match(want, cand_secs)
            if not bk or not ck:
                console.muted(f"  skip '{want}' (missing in one brief)")
                continue
            pairs.append(
                (
                    want,
                    _bound_text(base_secs[bk], max_report_chars, label="baseline"),
                    _bound_text(cand_secs[ck], max_report_chars, label="candidate"),
                )
            )

    judge_ids = [_judge_id(n, m) for n, m, _ in judges]
    provider_names = [n for n, _, _ in judges]
    duplicate_provider_names = len(set(provider_names)) != len(provider_names)

    rows: list[dict[str, Any]] = []
    item_records: list[dict[str, Any]] = []
    tally = {"candidate": 0, "baseline": 0, "tie": 0}

    for item_name, base_chunk, cand_chunk in pairs:
        per_judge_long: dict[str, str] = {}
        per_judge_detail: dict[str, dict[str, Any]] = {}
        short_votes: list[ShortVerdict] = []

        for (n, m, p), jid in zip(judges, judge_ids, strict=True):
            detail = _verdict_detail(
                p,
                m,
                item_name,
                base_chunk,
                cand_chunk,
                rubric=rubric,
                evidence_block=evidence_block,
            )
            short_v: ShortVerdict = detail["verdict"]
            long_v = _SHORT_TO_LONG[short_v]
            legacy_key = jid if duplicate_provider_names else n
            per_judge_long[legacy_key] = long_v
            per_judge_detail[jid] = detail
            tally[long_v] += 1
            short_votes.append(short_v)

        maj_short: ShortVerdict = max(("cand", "base", "tie"), key=short_votes.count)
        maj_long = _SHORT_TO_LONG[maj_short]
        rows.append({"section": item_name, "majority": maj_long, "per_judge": per_judge_long})
        item_records.append(
            {
                "item": item_name,
                "majority": maj_short,
                "per_judge": per_judge_detail,
            }
        )
        console.ok(f"  {item_name:<34} -> {maj_long:<10} {per_judge_long}")

    per_judge_stats, overall = _summarize_per_judge(judge_ids, item_records)
    pairwise_agreement = _compute_pairwise_agreement(judge_ids, item_records)

    return {
        "role": "second_opinion_only",
        "label": label,
        "mode": mode,
        "evidence_inventory": evidence_inputs.inventory() if evidence_inputs is not None else None,
        "tally": tally,
        "sections": rows,
        "items": item_records,
        "per_judge_stats": per_judge_stats,
        "pairwise_agreement": pairwise_agreement,
        "overall": overall,
    }


def _parse_panel(spec: str | None) -> list[tuple[str, str]]:
    if not spec:
        return list(JUDGES)
    panel: list[tuple[str, str]] = []
    for item in spec.split(","):
        item = item.strip()
        if not item:
            continue
        name, _, model = item.partition(":")
        panel.append((name, model))
    return panel


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Pairwise bias-controlled brief grading")
    ap.add_argument("baseline_pos", nargs="?", default=None, help="Baseline report markdown path")
    ap.add_argument("candidate_pos", nargs="?", default=None, help="Candidate report markdown path")
    ap.add_argument("--baseline", dest="baseline_opt", default=None)
    ap.add_argument("--candidate", dest="candidate_opt", default=None)
    ap.add_argument("--label", default="candidate")
    ap.add_argument("--mode", choices=("sections", "whole-report"), default="sections")
    ap.add_argument(
        "--evidence-dir",
        default=None,
        help="Optional working run directory containing frozen writer inputs (#409).",
    )
    ap.add_argument("--max-evidence-chars", type=int, default=DEFAULT_MAX_EVIDENCE_CHARS)
    ap.add_argument("--max-report-chars", type=int, default=DEFAULT_MAX_REPORT_CHARS)
    ap.add_argument(
        "--judges",
        default=None,
        help="Override the panel: comma-separated provider:model (e.g. "
        "'ollama:qwen3:8b' for a FREE local judge while developing). Default is "
        "the cross-family cloud panel.",
    )
    ap.add_argument("--out", default=None)
    args = ap.parse_args(argv)

    baseline_arg = args.baseline_opt or args.baseline_pos
    candidate_arg = args.candidate_opt or args.candidate_pos
    if not baseline_arg or not candidate_arg:
        ap.error(
            "Both baseline and candidate paths are required "
            "(via --baseline/--candidate or positional arguments)."
        )

    load_primr_env()

    evidence_inputs: FrozenWriterInputs | None = None
    if args.evidence_dir:
        try:
            evidence_inputs = load_frozen_writer_inputs(args.evidence_dir)
        except ValueError as exc:
            console.error(f"Could not load frozen evidence from {args.evidence_dir}: {exc}")
            return 2

    panel = _parse_panel(args.judges)
    judges = [(n, m, _provider(n)) for n, m in panel]
    judges = [(n, m, p) for n, m, p in judges if p is not None]
    console.info(f"Judges: {', '.join(f'{n}:{m}' for n, m, _ in judges)}")

    baseline_text = Path(baseline_arg).read_text(encoding="utf-8")
    candidate_text = Path(candidate_arg).read_text(encoding="utf-8")

    result = evaluate_pairwise(
        baseline_text=baseline_text,
        candidate_text=candidate_text,
        label=args.label,
        judges=judges,
        mode=args.mode,
        evidence_inputs=evidence_inputs,
        max_evidence_chars=args.max_evidence_chars,
        max_report_chars=args.max_report_chars,
    )

    tally = result["tally"]
    n_judge_items = sum(tally.values()) or 1
    console.blank()
    console.step(f"Pairwise result ({args.mode}, second_opinion_only): {args.label} vs baseline")
    console.info(
        f"  candidate wins: {tally['candidate']}  ties: {tally['tie']}  "
        f"baseline wins: {tally['baseline']}  (of {n_judge_items} judge-items)"
    )
    rows = result["sections"]
    sec_maj = [r["majority"] for r in rows]
    console.info(
        f"  by item majority -> candidate {sec_maj.count('candidate')} / "
        f"tie {sec_maj.count('tie')} / baseline {sec_maj.count('baseline')}"
    )
    overall = result["overall"]
    wlb = overall["cand_wilson_lower_bound"]
    wlb_text = f"{wlb:.3f}" if wlb is not None else "n/a"
    console.info(
        f"  position flips: {overall['position_flips']} "
        f"(rate {overall['position_flip_rate']:.2%})  wilson_lower_bound: {wlb_text}"
    )

    out = args.out or f"output/eval/pairwise_{args.label}.json"
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(json.dumps(result, indent=2), encoding="utf-8")
    console.info(f"  wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
