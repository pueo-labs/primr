"""Relevance-ranked context assembly for the section-writing stage.

The section writer's evidence subset has been a blind first-N-chars truncation of
the scraped corpus, shared across all sections. This ranks the corpus's
``[Page: ...]`` blocks by relevance to a reference text (the analysis workbook,
which already distilled the run's key themes) and keeps the most-relevant blocks
up to a character budget, so the budget is spent on signal rather than on scrape
order.

This is context *assembly* — a relevance rank, deterministic and dependency-free
— not a content gate (it never judges quality or blocks shipping). Its effect on
the brief is validated by eval, not asserted (see docs/design/eval-plan.md
Eval 4). It stays *shared* across sections, preserving the cached prompt prefix
from roadmap #8; per-section routing is a separate, eval-gated step.
"""

from __future__ import annotations

import math
import re
from collections import Counter

# Corpus blocks are "\n\n"-separated and page blocks start with "[Page:" (the
# same shape fast_run_gaps / the analysis prompt rely on).
_PAGE_SPLIT = re.compile(r"\n\n(?=\[Page:)")
_WORD = re.compile(r"[a-z0-9]{3,}")  # 3+ char tokens, lowercased
_BM25_K1 = 1.5
_BM25_B = 0.75

# Cheap stoplist (no nltk dependency): high-frequency words that carry no
# relevance signal, plus a few corpus-generic terms.
_STOP = frozenset(
    {
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "are",
        "was",
        "were",
        "has",
        "have",
        "will",
        "its",
        "their",
        "our",
        "you",
        "your",
        "can",
        "not",
        "but",
        "all",
        "any",
        "into",
        "more",
        "than",
        "other",
        "such",
        "may",
        "also",
        "which",
        "who",
        "what",
        "when",
        "where",
        "they",
        "them",
        "been",
        "would",
        "company",
        "business",
        "services",
        "service",
        "products",
        "product",
        "page",
        "home",
        "about",
    }
)


def _tokens(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.lower()) if w not in _STOP]


def rank_corpus_by_relevance(raw_corpus: str, reference_text: str, budget_chars: int) -> str:
    """Return the most relevant slice of ``raw_corpus`` within ``budget_chars``.

    Splits the corpus into ``[Page: ...]`` blocks, scores each with BM25
    against ``reference_text`` (IDF over the run's pages plus term-frequency
    saturation), packs greedily by score per character, compares against the
    highest-scoring single fitting page, and returns the stronger selection.

    Conservative fallbacks (never raise, never return empty for non-empty input):
    - corpus already within budget -> returned unchanged (no reordering), so small
      runs are byte-identical;
    - no ``[Page:]`` structure, or an empty reference -> plain leading truncation
      (the prior behavior), so we never do worse than before.
    """
    if budget_chars <= 0 or len(raw_corpus) <= budget_chars:
        return raw_corpus

    blocks = [b for b in _PAGE_SPLIT.split(raw_corpus) if b.strip()]
    if len(blocks) <= 1:
        return raw_corpus[:budget_chars]

    query_terms = set(_tokens(reference_text))
    if not query_terms:
        return raw_corpus[:budget_chars]

    tokenized = [_tokens(block) for block in blocks]
    n_docs = len(blocks)
    avgdl = sum(len(toks) for toks in tokenized) / max(1, n_docs)
    if avgdl <= 0.0:
        return raw_corpus[:budget_chars]

    doc_freq: Counter[str] = Counter()
    for toks in tokenized:
        for term in set(toks):
            if term in query_terms:
                doc_freq[term] += 1

    # Standard BM25 IDF (non-negative when a term is absent from at least one doc;
    # terms appearing in every page receive ~0 weight so repeated company names
    # cannot dominate rare financial/product terms).
    idf: dict[str, float] = {}
    for term in query_terms:
        df = doc_freq.get(term, 0)
        if df == 0 or df >= n_docs:
            idf[term] = 0.0
        else:
            idf[term] = math.log((n_docs - df + 0.5) / (df + 0.5) + 1.0)

    # If every query term appeared on every page (or on none), fall back to
    # smoothed positive IDF so matching pages still outrank empty ones.
    if not any(v > 0.0 for v in idf.values()):
        for term in query_terms:
            df = doc_freq.get(term, 0)
            if df > 0:
                idf[term] = math.log(1.0 + 1.0 / (df + 0.5))

    scored: list[tuple[int, str, float]] = []
    for idx, (block, toks) in enumerate(zip(blocks, tokenized, strict=True)):
        if not toks:
            scored.append((idx, block, 0.0))
            continue
        tf = Counter(toks)
        dl = len(toks)
        norm = _BM25_K1 * (1.0 - _BM25_B + _BM25_B * (dl / avgdl))
        bm25 = 0.0
        for term, term_idf in idf.items():
            freq = tf.get(term, 0)
            if freq > 0 and term_idf > 0.0:
                bm25 += term_idf * (freq * (_BM25_K1 + 1.0)) / (freq + norm)
        scored.append((idx, block, bm25))

    # Greedy packing by score density (BM25 per character), keeping blocks
    # ordered by BM25 score in the final slice.
    by_density = sorted(
        scored,
        key=lambda item: (item[2] / max(1, len(item[1])), item[2]),
        reverse=True,
    )
    packed: list[tuple[int, str, float]] = []
    used = 0
    for item in by_density:
        block = item[1]
        cost = len(block) + (2 if packed else 0)
        if used + cost > budget_chars:
            continue
        packed.append(item)
        used += cost

    # Compare density-packed subset against the highest-scoring single fitting page
    # (classic 1/2-approximation for 0-1 knapsack).
    fitting_singles = [item for item in scored if len(item[1]) <= budget_chars]
    best_single = max(fitting_singles, key=lambda item: item[2]) if fitting_singles else None
    packed_score = sum(item[2] for item in packed)

    if best_single is not None and (not packed or best_single[2] > packed_score):
        return best_single[1]

    if not packed:
        top = max(scored, key=lambda item: item[2])
        return top[1][:budget_chars]

    packed.sort(key=lambda item: item[2], reverse=True)
    return "\n\n".join(item[1] for item in packed)
