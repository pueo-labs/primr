"""Current Gemini models are registered, priced, and the defaults are current.

Model-selection policy: every newer model must be resolvable and priced so the
cost gate can quote it, and the FLASH/PRO defaults track the newest stable
Flash-class and Pro-class models rather than a superseded preview.
"""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock

import pytest

from primr.config.models import PrimrModels

NEW_GEMINI_MODELS = [
    "gemini-4-carbon",
    "gemini-4-neon",
    "gemini-4-hydrogen",
    "gemini-4-argon",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
]


@pytest.mark.parametrize("model", NEW_GEMINI_MODELS)
def test_new_gemini_model_is_registered_and_priced(model: str) -> None:
    config = PrimrModels.get_model_config(model)
    assert config is not None, f"{model} must be in ALL_MODELS"
    assert config.provider == "google"
    # Prices must be present so the mandatory cost gate cannot KeyError.
    assert config.cost_per_1m_input_tokens > 0
    assert config.cost_per_1m_output_tokens > 0
    # A representative estimate must compute without raising.
    assert PrimrModels.calculate_cost(model, 100_000, 20_000) > 0


def test_default_tiers_are_the_latest_stable_gemini_models() -> None:
    assert PrimrModels.FLASH_MODEL == "gemini-4-hydrogen"
    assert PrimrModels.PRO_MODEL == "gemini-4-carbon"
    for model in (PrimrModels.FLASH_MODEL, PrimrModels.PRO_MODEL):
        assert "preview" not in model
        assert PrimrModels.get_model_config(model).available


def test_argon_has_synchronous_limits_and_scheduled_standard_cache_prices() -> None:
    config = PrimrModels.get_model_config("gemini-4-argon")
    assert config is not None
    assert config.max_input_tokens == 1_048_576
    assert config.max_output_tokens == 65_536
    assert config.standard_rates(date(2026, 11, 30)) == (2.0, 10.0, 0.1)
    assert config.standard_rates(date(2026, 12, 1)) == (4.0, 20.0, 0.2)
    assert PrimrModels.calculate_cost(
        config.name,
        1_000_000,
        1_000_000,
        cached_input_tokens=500_000,
        pricing_date=date(2026, 12, 1),
    ) == pytest.approx(22.1)


def test_hydrogen_and_neon_use_flat_published_standard_rates() -> None:
    hydrogen = PrimrModels.get_model_config("gemini-4-hydrogen")
    neon = PrimrModels.get_model_config("gemini-4-neon")
    assert hydrogen is not None
    assert neon is not None
    assert hydrogen.max_input_tokens == 1_048_576
    assert hydrogen.max_output_tokens == 65_536
    assert neon.max_output_tokens == 65_536
    assert hydrogen.price_change_date is None
    assert neon.price_change_date is None
    assert hydrogen.standard_rates(date(2026, 12, 4)) == (1.5, 7.5, 0.075)
    assert neon.standard_rates(date(2026, 12, 4)) == (3.0, 15.0, 0.15)
    assert PrimrModels.FLASH_MODEL == "gemini-4-hydrogen"
    assert PrimrModels.PRO_MODEL == "gemini-4-carbon"


def test_hydrogen_rejects_minimal_thinking_and_matches_2027_rates() -> None:
    from primr.ai.genai_factory import supported_thinking_levels
    from primr.ai.providers.gemini import GeminiProvider

    assert "minimal" not in supported_thinking_levels("gemini-4-hydrogen")
    assert "low" in supported_thinking_levels("gemini-4-hydrogen")
    provider = GeminiProvider()
    provider._client = MagicMock()
    with pytest.raises(ValueError, match="thinking_level"):
        provider.chat(
            [{"role": "user", "content": "ExampleCo"}],
            model="gemini-4-hydrogen",
            thinking_level="minimal",
            retries=0,
        )
    provider._client.models.generate_content.assert_not_called()

    breakdown = PrimrModels.calculate_cost_breakdown(
        "gemini-4-hydrogen",
        1_000_000,
        1_000_000,
        cached_input_tokens=500_000,
        pricing_date=date(2027, 1, 1),
    )
    assert breakdown.input_rate_per_million == pytest.approx(1.50)
    assert breakdown.output_rate_per_million == pytest.approx(7.50)
    assert breakdown.cached_input_rate_per_million == pytest.approx(0.075)


def test_flash_model_stays_reversible_via_env_override(monkeypatch) -> None:
    from primr.ai.stage_routing import stage_model_for_pricing

    for key in ("XAI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-ci-tests")
    monkeypatch.setenv("PRIMR_GEMINI_UTILITY_MODEL", "gemini-3.8-flash")
    assert stage_model_for_pricing("fast.scrape_summary", "scraping") == "gemini-3.8-flash"


def test_argon_shutdown_quotes_carbon_and_rejects_new_requests() -> None:
    argon = PrimrModels.get_model_config("gemini-4-argon")
    assert argon is not None
    assert argon.expiration_date == date(2026, 12, 15)
    assert argon.replacement_model == "gemini-4-carbon"
    argon.require_available(date(2026, 12, 14))
    before = PrimrModels._resolve_pricing_config("gemini-4-argon", date(2026, 12, 14))
    after = PrimrModels._resolve_pricing_config("gemini-4-argon", date(2026, 12, 15))
    assert before is not None
    assert before.name == "gemini-4-argon"
    assert after is not None
    assert after.name == "gemini-4-carbon"
    assert PrimrModels.get_price("gemini-4-argon", date(2026, 12, 14)) == (4.0, 20.0)
    assert PrimrModels.get_price("gemini-4-argon", date(2026, 12, 15)) == (4.0, 20.0)
    with pytest.raises(ValueError, match=r"expired on 2026-12-15.*gemini-4-carbon"):
        argon.require_available(date(2026, 12, 15))


@pytest.mark.parametrize(
    ("name", "before", "retired", "replacement"),
    [
        ("gemini-3-pro-preview", date(2026, 3, 8), date(2026, 3, 9), "gemini-4-carbon"),
        (
            "gemini-3-pro-image-preview",
            date(2026, 6, 24),
            date(2026, 6, 25),
            "gemini-nano-banana-2.1",
        ),
    ],
)
def test_retired_routes_reject_new_work_but_keep_historical_costs(
    name, before, retired, replacement
):
    config = PrimrModels.get_model_config(name)
    assert config is not None
    config.require_available(before)
    with pytest.raises(ValueError, match=replacement):
        config.require_available(retired)
    assert PrimrModels.calculate_cost(name, 1000, 1000) > 0


@pytest.mark.parametrize(
    "model",
    ["gemini-3-flash-preview"],
)
def test_direct_google_routes_without_announced_shutdown_are_not_selectable(model):
    """Rows without a shutdown date can still be kept off the automatic route."""
    config = PrimrModels.get_model_config(model)
    assert config is not None
    assert config.expiration_date is None
    assert config.available is False
    assert config.replacement_model
    with pytest.raises(ValueError, match="unavailable"):
        config.require_available(date(2026, 10, 20))


@pytest.mark.parametrize("method", ["chat", "search_and_summarize"])
def test_retired_gemini_request_stops_before_sdk_client_creation(method, monkeypatch):
    from primr.ai.providers.gemini import GeminiProvider

    provider = GeminiProvider()
    client_factory = MagicMock()
    monkeypatch.setattr(provider, "_get_client", client_factory)
    call = getattr(provider, method)
    argument = [{"role": "user", "content": "control"}] if method == "chat" else "control"
    with pytest.raises(ValueError, match="gemini-4-carbon"):
        call(argument, model="gemini-3-pro-preview")
    client_factory.assert_not_called()


def test_retired_configured_utility_route_stops_during_selection(monkeypatch):
    from primr.ai.routing import Role, pick_model_for_role

    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-ci-tests")
    monkeypatch.setenv("PRIMR_GEMINI_UTILITY_MODEL", "gemini-3-pro-preview")
    with pytest.raises(ValueError, match="gemini-4-carbon"):
        pick_model_for_role(Role.UTILITY)


def test_aliases_and_restricted_legacy_models_do_not_advertise_as_flagships():
    assert PrimrModels.is_latest_model("gemini-4-carbon")
    assert PrimrModels.is_latest_model("gemini-4-neon")
    assert PrimrModels.is_latest_model("gemini-4-hydrogen")
    assert not PrimrModels.is_latest_model("gemini-4-argon")
    assert not PrimrModels.is_latest_model("gemini-3-pro-image")
    assert PrimrModels.is_latest_model("gemini-3.8-flash")
    for name in (
        "gemini-3.7-flash",
        "gemini-3.5-flash",
        "gemini-3-pro-preview",
        "gemini-3-flash-preview",
        "gemini-3.1-pro-preview",
        "gemini-2.5-pro",
    ):
        assert PrimrModels.get_model_config(name) is not None
        assert not PrimrModels.is_latest_model(name)


def test_gemini_25_quotes_follow_announced_successor_without_rewriting_history():
    """Dec 1, 2026 quotes use the successor record. The id stays selectable until then."""
    pro = PrimrModels.get_model_config("gemini-2.5-pro")
    flash = PrimrModels.get_model_config("gemini-2.5-flash")
    lite = PrimrModels.get_model_config("gemini-2.5-flash-lite")
    assert pro is not None
    assert flash is not None
    assert lite is not None
    assert pro.name == "gemini-2.5-pro"
    assert flash.name == "gemini-2.5-flash"
    assert pro.cost_per_1m_input_tokens == 1.25
    assert flash.cost_per_1m_input_tokens == 0.30
    assert pro.expiration_date == date(2026, 12, 1)
    assert flash.expiration_date == date(2026, 12, 1)
    assert pro.available is True
    assert flash.available is True
    assert pro.replacement_model == "gemini-3.8-flash"
    assert flash.replacement_model == "gemini-3.5-flash-lite"
    assert not lite.deprecated
    assert lite.available is True
    assert lite.expiration_date is None
    before = PrimrModels._resolve_pricing_config("gemini-2.5-pro", date(2026, 11, 30))
    after = PrimrModels._resolve_pricing_config("gemini-2.5-pro", date(2026, 12, 1))
    assert before is not None
    assert before.name == "gemini-2.5-pro"
    assert after is not None
    assert after.name == "gemini-3.8-flash"
    flash_after = PrimrModels._resolve_pricing_config("gemini-2.5-flash", date(2026, 12, 1))
    assert flash_after is not None
    assert flash_after.name == "gemini-3.5-flash-lite"
    assert PrimrModels.get_price("gemini-2.5-pro", date(2026, 11, 30)) == (1.25, 10.0)
    assert PrimrModels.get_price("gemini-2.5-flash", date(2026, 11, 30)) == (0.30, 2.50)
    assert PrimrModels.get_price("gemini-2.5-pro", date(2026, 12, 1)) == (0.75, 3.75)
    assert PrimrModels.get_price("gemini-2.5-pro", date(2027, 1, 1)) == (1.50, 7.50)
    assert PrimrModels.get_price("gemini-2.5-flash", date(2026, 12, 1)) == (0.30, 2.50)
    pro.require_available(date(2026, 11, 30))
    with pytest.raises(ValueError, match=r"expired on 2026-12-01.*gemini-3.8-flash"):
        pro.require_available(date(2026, 12, 1))
    lite.require_available(date(2026, 12, 1))


def test_verified_alias_prices_are_current_without_rewriting_historical_identity():
    legacy = PrimrModels.get_model_config("gemini-3.5-flash")
    assert legacy is not None
    assert legacy.name == "gemini-3.5-flash"
    assert legacy.cost_per_1m_input_tokens == 1.5
    assert PrimrModels.get_price(legacy.name, date(2026, 5, 20)) == (1.5, 9.0)
    assert PrimrModels.get_price(legacy.name, date(2026, 10, 20)) == (0.75, 3.75)
    assert PrimrModels.get_price(legacy.name, date(2027, 1, 1)) == (1.5, 7.5)
    assert PrimrModels.calculate_cost(
        legacy.name,
        1_000_000,
        1_000_000,
        cached_input_tokens=500_000,
        pricing_date=date(2026, 10, 20),
    ) == pytest.approx(4.1625)
    with pytest.raises(ValueError, match="unavailable"):
        PrimrModels.require_model_available(legacy.name)
