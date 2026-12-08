"""Offline unit tests for scripts/eval/provider_bakeoff.py (#332)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_SCRIPT_PATH = Path(__file__).resolve().parents[2] / "scripts" / "eval" / "provider_bakeoff.py"
_SPEC = importlib.util.spec_from_file_location("provider_bakeoff", _SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_BAKEOFF = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _BAKEOFF
_SPEC.loader.exec_module(_BAKEOFF)


def test_filter_matrix_supports_hydrogen_vs_38_flash_pair() -> None:
    filtered = _BAKEOFF._filter_matrix_entries(
        list(_BAKEOFF.MATRIX),
        "gemini-4-hydrogen,gemini-3.8-flash",
    )

    assert [entry[2] for entry in filtered] == ["gemini-4-hydrogen", "gemini-3.8-flash"]


def test_filter_matrix_accepts_labels_case_insensitively_and_rejects_unknown() -> None:
    filtered = _BAKEOFF._filter_matrix_entries(
        list(_BAKEOFF.MATRIX),
        "gemini 4 hydrogen, Gemini 3.8 Flash",
    )

    assert [entry[0] for entry in filtered] == ["Gemini 4 Hydrogen", "Gemini 3.8 Flash"]
    with pytest.raises(ValueError, match="Unknown bake-off model filter"):
        _BAKEOFF._filter_matrix_entries(list(_BAKEOFF.MATRIX), "gemini-nonexistent-99")


def test_estimate_prices_hydrogen_vs_38_flash_offline() -> None:
    pair = [
        (label, name, model, None)
        for label, name, model in _BAKEOFF._filter_matrix_entries(
            list(_BAKEOFF.MATRIX),
            "gemini-4-hydrogen,gemini-3.8-flash",
        )
    ]
    judges = [("gemini", "gemini-3.5-flash-lite", None)]

    projected = _BAKEOFF._estimate(pair, judges, samples=2)

    assert projected > 0.0
    assert projected < 1.0
