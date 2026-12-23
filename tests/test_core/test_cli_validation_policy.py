"""Tests for provider-key requirements at the CLI command boundary."""

from types import SimpleNamespace

from primr.core.cli_validation_policy import should_include_api_keys


def test_vendor_research_dry_run_is_keyless():
    config = SimpleNamespace(command="generate-vendor", dry_run_requested=True)
    assert should_include_api_keys(config) is False


def test_vendor_research_execution_uses_its_specific_structured_preflight():
    config = SimpleNamespace(command="generate-vendor", dry_run_requested=False)
    assert should_include_api_keys(config) is False


def test_research_execution_still_requires_provider_configuration():
    config = SimpleNamespace(command="research", dry_run_requested=False)
    assert should_include_api_keys(config) is True


def test_deterministic_improve_does_not_require_provider_configuration():
    config = SimpleNamespace(command="improve", improve_agentic=False)
    assert should_include_api_keys(config) is False


def test_agentic_improve_requires_provider_configuration():
    config = SimpleNamespace(command="improve", improve_agentic=True)
    assert should_include_api_keys(config) is True


def test_analyze_report_does_not_require_provider_configuration():
    config = SimpleNamespace(command="analyze-report", dry_run_requested=False)
    assert should_include_api_keys(config) is False


def test_analyze_report_cli_runs_without_api_keys_or_prompting(monkeypatch, tmp_path, capsys):
    from primr.core.cli import main
    from primr.utils.config_validation import reset_config

    for env_var in (
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "XAI_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "OPENROUTER_API_KEY",
        "AZURE_OPENAI_API_KEY",
        "AWS_BEARER_TOKEN_BEDROCK",
    ):
        monkeypatch.delenv(env_var, raising=False)
    monkeypatch.setattr(
        "primr.core.cli._should_offer_interactive_key_setup",
        lambda _result: (_ for _ in ()).throw(AssertionError("must not prompt for API keys")),
    )
    monkeypatch.setattr("primr.utils.logging_config.setup_logging", lambda **_kwargs: None)
    reset_config()

    report_path = tmp_path / "ExampleCo_Strategic_Overview.md"
    report_path.write_text(
        "# ExampleCo Strategic Overview\n\n"
        "## Executive Summary\n\n"
        "ExampleCo delivers workflow software (Reported). [cite: 1]\n\n"
        "## Evidence Sources\n\n"
        "[1] ExampleCo Website - https://example.com\n",
        encoding="utf-8",
    )

    try:
        rc = main(["--analyze-report", str(report_path)])
    finally:
        reset_config()

    assert rc == 0
    assert capsys.readouterr().out.strip()
