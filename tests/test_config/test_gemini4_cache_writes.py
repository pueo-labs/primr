"""Tests for Gemini 4 paid cache-write ceilings and request opt-outs (#411)."""

from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.genai import types as genai_types

from primr.ai.deep_research import DeepResearchOrchestrator
from primr.ai.genai_factory import (
    gemini_cache_control_opt_out,
    gemini_interactions_cache_control_opt_out,
    is_gemini_4_model,
)
from primr.ai.providers.gemini import GeminiProvider
from primr.config.model_config import ModelConfig
from primr.config.models import PrimrModels
from primr.utils.cost_estimate_policy import (
    cache_write_estimate_notes,
    deep_research_cache_write_notes,
    scheduled_price_change_notes,
)
from primr.utils.cost_estimator import estimate_cost


class _FrozenDateTime:
    def __init__(self, target: date) -> None:
        self._target = target

    def now(self, tz=None):
        return datetime(
            self._target.year,
            self._target.month,
            self._target.day,
            12,
            0,
            tzinfo=tz or timezone.utc,
        )


@pytest.mark.parametrize(
    ("model", "expected_ceiling"),
    [
        ("gemini-4-carbon", 5.00),
        ("gemini-4-neon", 3.75),
        ("gemini-4-hydrogen", 1.875),
    ],
)
def test_gemini4_write_ceiling_applies_from_2027_01_12(model: str, expected_ceiling: float) -> None:
    config = PrimrModels.get_model_config(model)
    assert config is not None
    assert config.write_ceiling(tier_applied=False, pricing_date=date(2027, 1, 11)) is None
    assert config.write_ceiling(
        tier_applied=False, pricing_date=date(2027, 1, 12)
    ) == pytest.approx(expected_ceiling)
    assert config.write_ceiling(tier_applied=True, pricing_date=date(2027, 1, 12)) == pytest.approx(
        expected_ceiling
    )


@pytest.mark.parametrize(
    "model", ["gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.1-pro-preview"]
)
def test_gemini3_and_earlier_have_no_write_ceiling(model: str) -> None:
    config = PrimrModels.get_model_config(model)
    assert config is not None
    assert config.write_ceiling(tier_applied=False, pricing_date=date(2027, 1, 11)) is None
    assert config.write_ceiling(tier_applied=False, pricing_date=date(2027, 1, 12)) is None


def test_cache_write_heavy_run_estimate_and_budget_enforcement(monkeypatch) -> None:
    from primr.core.cli_budget import estimate_fits_budget

    # Direct Gemini-only route exercises gemini-4-carbon (Pro) on an input-heavy run.
    for key in ("XAI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-ci-tests")

    before_breakdown = PrimrModels.calculate_cost_breakdown(
        "gemini-4-carbon",
        2_000_000,
        50_000,
        pricing_date=date(2027, 1, 11),
        force_input_price_ceiling=True,
    )
    after_breakdown = PrimrModels.calculate_cost_breakdown(
        "gemini-4-carbon",
        2_000_000,
        50_000,
        pricing_date=date(2027, 1, 12),
        force_input_price_ceiling=True,
    )
    assert before_breakdown.input_rate_per_million == pytest.approx(4.00)
    assert after_breakdown.input_rate_per_million == pytest.approx(5.00)
    assert after_breakdown.input_cost == pytest.approx(before_breakdown.input_cost * 1.25)
    assert after_breakdown.output_cost == pytest.approx(before_breakdown.output_cost)

    # Full estimate before vs on/after 2027-01-12 with patched UTC clock.
    monkeypatch.setattr("primr.config.model_config.datetime", _FrozenDateTime(date(2027, 1, 11)))
    monkeypatch.setattr(
        "primr.utils.cost_estimate_policy.datetime", _FrozenDateTime(date(2027, 1, 11))
    )
    est_before = estimate_cost("complete", fast_mode=True, use_historical=False)

    monkeypatch.setattr("primr.config.model_config.datetime", _FrozenDateTime(date(2027, 1, 12)))
    monkeypatch.setattr(
        "primr.utils.cost_estimate_policy.datetime", _FrozenDateTime(date(2027, 1, 12))
    )
    est_after = estimate_cost("complete", fast_mode=True, use_historical=False)

    assert est_after.input_cost > est_before.input_cost
    assert est_after.total_cost > est_before.total_cost
    assert any("cache-write price ceilings" in note for note in est_after.notes)

    # Hard budget set between the base-rate quote and the 1.25x cache-write quote
    # must pass before 2027-01-12 and fail closed on 2027-01-12.
    tight_budget = round((est_before.total_cost + est_after.total_cost) / 2, 4)
    assert tight_budget > est_before.total_cost
    assert tight_budget < est_after.total_cost
    assert (
        estimate_fits_budget(estimated_cost_usd=est_before.total_cost, budget_usd=tight_budget)
        is True
    )
    assert (
        estimate_fits_budget(estimated_cost_usd=est_after.total_cost, budget_usd=tight_budget)
        is False
    )


def test_cache_write_and_scheduled_notes_dates() -> None:
    assert cache_write_estimate_notes(["gemini-4-carbon"], today=date(2027, 1, 11)) == []
    assert any(
        "cache-write price ceilings" in note
        for note in cache_write_estimate_notes(["gemini-4-carbon"], today=date(2027, 1, 12))
    )

    # Unchanged base rates must never emit a fake base-rate change notice.
    hydrogen_notes = scheduled_price_change_notes(["gemini-4-hydrogen"], today=date(2027, 1, 5))
    assert any("2027-01-12" in note and "cache writes" in note for note in hydrogen_notes)
    assert not any("rates change on" in note for note in hydrogen_notes)

    synthetic = ModelConfig(
        name="synthetic-flat-after",
        display_name="Synthetic Flat",
        provider="google",
        cost_per_1m_input_tokens=1.5,
        cost_per_1m_output_tokens=7.5,
        max_input_tokens=100_000,
        max_output_tokens=8_000,
        price_change_date=date(2027, 2, 1),
        cost_per_1m_input_tokens_after=1.5,
        cost_per_1m_output_tokens_after=7.5,
    )
    PrimrModels.ALL_MODELS[synthetic.name] = synthetic
    try:
        assert scheduled_price_change_notes([synthetic.name], today=date(2027, 1, 5)) == []
    finally:
        PrimrModels.ALL_MODELS.pop(synthetic.name, None)

    # Deep Research agent note before and after cutover.
    assert deep_research_cache_write_notes(0, today=date(2027, 1, 12)) == []
    assert any(
        "2027-01-12" in n for n in deep_research_cache_write_notes(1, today=date(2027, 1, 5))
    )
    assert any(
        "cannot send cache_control" in n
        for n in deep_research_cache_write_notes(1, today=date(2027, 1, 12))
    )


def test_gemini4_cache_control_opt_out_helpers(monkeypatch) -> None:
    monkeypatch.delenv("GOOGLE_GENAI_USE_VERTEXAI", raising=False)
    assert is_gemini_4_model("gemini-4-carbon") is True
    assert is_gemini_4_model("models/gemini-4-hydrogen") is True
    assert is_gemini_4_model("gemini-3.8-flash") is False

    cc = gemini_cache_control_opt_out("gemini-4-carbon")
    assert isinstance(cc, genai_types.RequestCacheControl)
    assert cc.mode == genai_types.RequestCacheControlMode.OFF
    assert gemini_interactions_cache_control_opt_out("gemini-4-carbon") == {"mode": "off"}

    assert gemini_cache_control_opt_out("gemini-3.8-flash") is None
    assert gemini_interactions_cache_control_opt_out("gemini-3.8-flash") is None

    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    assert gemini_cache_control_opt_out("gemini-4-carbon") is None
    assert gemini_interactions_cache_control_opt_out("gemini-4-carbon") is None


def test_generate_content_sends_cache_control_opt_out_for_gemini4(monkeypatch) -> None:
    monkeypatch.delenv("GOOGLE_GENAI_USE_VERTEXAI", raising=False)
    provider = GeminiProvider()
    fake_client = MagicMock()
    fake_response = SimpleNamespace(
        text="ok",
        usage_metadata=SimpleNamespace(
            prompt_token_count=10,
            candidates_token_count=5,
            thoughts_token_count=0,
            cached_content_token_count=0,
        ),
    )
    fake_client.models.generate_content.return_value = fake_response
    provider._client = fake_client

    provider.chat(
        [{"role": "user", "content": "ExampleCo"}],
        model="gemini-4-carbon",
        retries=0,
    )
    sent_config = fake_client.models.generate_content.call_args.kwargs["config"]
    assert sent_config.cache_control is not None
    assert sent_config.cache_control.mode == genai_types.RequestCacheControlMode.OFF

    fake_client.models.generate_content.reset_mock()
    provider.chat(
        [{"role": "user", "content": "ExampleCo"}],
        model="gemini-3.8-flash",
        retries=0,
    )
    sent_flash_config = fake_client.models.generate_content.call_args.kwargs["config"]
    assert sent_flash_config.cache_control is None

    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "1")
    fake_client.models.generate_content.reset_mock()
    provider.chat(
        [{"role": "user", "content": "ExampleCo"}],
        model="gemini-4-carbon",
        retries=0,
    )
    sent_vertex_config = fake_client.models.generate_content.call_args.kwargs["config"]
    assert sent_vertex_config.cache_control is None


@pytest.mark.asyncio
async def test_interactions_model_call_sends_opt_out_and_agent_call_never_does(monkeypatch) -> None:
    monkeypatch.delenv("GOOGLE_GENAI_USE_VERTEXAI", raising=False)
    orch = object.__new__(DeepResearchOrchestrator)
    orch._api_call_count = 0
    fake_sdk = MagicMock()
    fake_interaction = SimpleNamespace(id="int_123", outputs=[SimpleNamespace(text="hello")])
    fake_sdk.interactions.create.return_value = fake_interaction
    orch._client = fake_sdk

    await orch._execute_followup("prev_123", "Elaborate on ExampleCo")
    kwargs = fake_sdk.interactions.create.call_args.kwargs
    assert kwargs["model"] == PrimrModels.PRO_MODEL
    assert kwargs["cache_control"] == {"mode": "off"}
    assert "agent" not in kwargs

    # Verify Vertex mode omits cache_control on model= calls too.
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    fake_sdk.interactions.create.reset_mock()
    await orch._execute_followup("prev_123", "Elaborate on ExampleCo")
    assert "cache_control" not in fake_sdk.interactions.create.call_args.kwargs

    # Verify Deep Research agent= calls never send cache_control.
    from primr.ai.deep_research import DeepResearchClient

    monkeypatch.delenv("GOOGLE_GENAI_USE_VERTEXAI", raising=False)
    dr_client = object.__new__(DeepResearchClient)
    dr_client._client = fake_sdk
    dr_client.AGENT_ID = PrimrModels.DEEP_RESEARCH_AGENT
    fake_sdk.interactions.create.reset_mock()
    dr_client._start_research("Research ExampleCo")
    agent_kwargs = fake_sdk.interactions.create.call_args.kwargs
    assert agent_kwargs["agent"] == PrimrModels.DEEP_RESEARCH_AGENT
    assert "cache_control" not in agent_kwargs

    fake_sdk.interactions.create.reset_mock()
    dr_client._start_research_stream("Research ExampleCo")
    stream_kwargs = fake_sdk.interactions.create.call_args.kwargs
    assert stream_kwargs["agent"] == PrimrModels.DEEP_RESEARCH_AGENT
    assert "cache_control" not in stream_kwargs
