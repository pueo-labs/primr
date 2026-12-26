"""System-diagnostic `primr doctor` checks.

Extracted from `primr.core.cli` for isolated unit testing.

`run_doctor` orchestrates six smaller checks (API keys, providers,
dependencies, filesystem, zero-spend API policy, Gemini resource cleanup) and
emits a compact readiness summary. Provider rows share the routing collectors,
including the existing zero-token local capacity probe.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys

from primr.ai.availability_sanitize import (
    safe_code,
    safe_code_or,
    safe_count,
    safe_display_label,
    safe_env_label,
)
from primr.ai.genai_factory import default_genai_http_options
from primr.ai.provider_availability import (
    AvailabilityState,
    ProviderQuotaSnapshot,
    availability_decision,
)
from primr.ai.provider_availability_collectors import (
    LOCAL_OPENAI_COMPATIBLE_PROVIDER,
    collect_provider_availability_snapshots,
)
from primr.config.config import LOGS_DIR, OUTPUT_DIR, WORKING_DIR
from primr.utils.atomic_io import atomic_replace
from primr.utils.console import console
from primr.utils.terminal import can_prompt_for_input

logger = logging.getLogger(__name__)

# Doctor provider rows use this width. Brand labels must fit it.
DOCTOR_PROVIDER_LABEL_WIDTH = 18
LOCAL_PROVIDER_LABEL = "Ollama"


def _is_offline_error(exc: BaseException) -> bool:
    """Return whether a search probe failed because the network or DNS is down."""
    name = type(exc).__name__.lower()
    if "dns" in name or "timeout" in name or name in {"connectionerror", "connecterror"}:
        return True
    text = str(exc).lower()
    return any(
        needle in text
        for needle in (
            "error resolving dns",
            "name or service not known",
            "temporary failure in name resolution",
            "no connections available",
            "network is unreachable",
        )
    )


def _report_offline_search(warnings_count: int) -> int:
    console.warn("No network or DNS; search checks skipped")
    console.info("  Check the network or DNS, then rerun primr doctor")
    return warnings_count + 1


def _search_probe_configured() -> bool:
    """Return whether a live search probe should run.

    Missing Google Search credentials are a configuration error, reported
    before this probe. The default web search probe always runs.
    """
    search_provider = os.environ.get("SEARCH_PROVIDER", "auto").lower().strip()
    if search_provider != "google":
        return True
    search_key = os.environ.get("SEARCH_API_KEY", "")
    search_engine_id = os.environ.get("SEARCH_ENGINE_ID", "")
    return len(search_key) >= 10 and len(search_engine_id) >= 10


def _check_api_keys(all_passed: bool, warnings_count: int) -> tuple[bool, int]:
    """Check API key configuration. Live search probes run separately."""
    # Key presence is reported once in the provider table. Keep malformed
    # credentials actionable without treating an optional missing key as failure.
    from primr.ai.providers import KNOWN_PROVIDERS

    for entry in KNOWN_PROVIDERS:
        value = os.environ.get(entry.api_key_env, "")
        if value and entry.name != "ollama" and len(value) < 10:
            console.error(f"{entry.api_key_env} set but appears too short")
            all_passed = False
    gemini_key = os.environ.get("GEMINI_API_KEY", "")
    if len(gemini_key) >= 10 and not gemini_key.startswith("AI"):
        console.warn("Gemini key format unusual (expected to start with 'AI')")
        warnings_count += 1

    search_provider = os.environ.get("SEARCH_PROVIDER", "auto").lower().strip()
    search_key = os.environ.get("SEARCH_API_KEY", "")
    search_engine_id = os.environ.get("SEARCH_ENGINE_ID", "")

    if search_provider == "google":
        console.warn(
            "SEARCH_PROVIDER=google uses Google Custom Search JSON API, which is closed "
            "to new customers and retires on 2027-01-01. Unset SEARCH_PROVIDER (or set "
            "SEARCH_PROVIDER=auto) to use the keyless DuckDuckGo default."
        )
        warnings_count += 1
        if not search_key or len(search_key) < 10:
            console.error(
                "SEARCH_API_KEY not set or invalid (legacy SEARCH_PROVIDER=google retires 2027-01-01)"
            )
            console.info("  Unset SEARCH_PROVIDER to use keyless DuckDuckGo search.")
            all_passed = False
        elif not search_engine_id or len(search_engine_id) < 10:
            console.error(
                "SEARCH_ENGINE_ID not set or invalid (legacy SEARCH_PROVIDER=google retires 2027-01-01)"
            )
            console.info("  Unset SEARCH_PROVIDER to use keyless DuckDuckGo search.")
            all_passed = False

    return all_passed, warnings_count


def _check_search_connectivity(all_passed: bool, warnings_count: int) -> tuple[bool, int]:
    """Probe search without treating a dead network as a configuration failure.

    The default backend is chosen by the search library and can be Brave rather
    than DuckDuckGo, so the label is web search.
    """
    search_provider = os.environ.get("SEARCH_PROVIDER", "auto").lower().strip()
    if search_provider == "google":
        import requests

        search_key = os.environ.get("SEARCH_API_KEY", "")
        search_engine_id = os.environ.get("SEARCH_ENGINE_ID", "")
        params: dict[str, str | int] = {
            "q": "test",
            "key": search_key,
            "cx": search_engine_id,
            "num": 1,
        }
        try:
            response = requests.get(
                "https://www.googleapis.com/customsearch/v1",
                params=params,
                timeout=10,
            )
        except Exception as exc:
            if _is_offline_error(exc):
                return all_passed, _report_offline_search(warnings_count)
            from primr.utils.security import mask_sensitive_data

            console.error(f"Google Search API check failed: {mask_sensitive_data(str(exc))}")
            return False, warnings_count
        if response.status_code == 200:
            console.ok("Google Search API working")
        elif response.status_code == 400:
            try:
                error_detail = response.json().get("error", {}).get("message", "Bad Request")
            except (ValueError, AttributeError):
                error_detail = "Bad Request"
            console.error(f"Google Search API config invalid: {error_detail}")
            console.info(
                "  Check SEARCH_ENGINE_ID at: "
                "https://programmablesearchengine.google.com/controlpanel/all"
            )
            all_passed = False
        elif response.status_code == 403:
            console.error("Google Search API key invalid or quota exceeded")
            all_passed = False
        else:
            console.error(f"Google Search API error: HTTP {response.status_code}")
            all_passed = False
        return all_passed, warnings_count

    from primr.data.search_utils import probe_search_engine

    outcome = probe_search_engine("test")
    if outcome.status == "ok":
        engine_label = f" via {outcome.engines[0]}" if outcome.engines else ""
        console.ok(f"Web search working{engine_label} (no API key needed)")
        return all_passed, warnings_count
    if outcome.status == "timeout" or (
        outcome.error
        and (
            _is_offline_error(RuntimeError(outcome.error))
            or any(
                k in outcome.error.lower()
                for k in ("connectionerror", "connecterror", "timeout", "dns")
            )
        )
    ):
        return all_passed, _report_offline_search(warnings_count)
    if outcome.status == "empty":
        console.warn("Web search returned no results for test query")
        return all_passed, warnings_count + 1
    console.error(f"Web search check failed ({outcome.status}): {outcome.error or 'unknown error'}")
    return False, warnings_count


def _check_provider_availability(warnings_count: int) -> int:
    """Report one row per provider, using the shared zero-token local probe."""
    from primr.ai.providers import KNOWN_PROVIDERS, build_provider

    entries = {entry.name: entry for entry in KNOWN_PROVIDERS}
    try:
        snapshots = collect_provider_availability_snapshots()
    except Exception as e:
        console.warn(
            f"Provider availability collection failed: {safe_code(str(e)) or 'availability_error'}"
        )
        return warnings_count + 1

    for snapshot in snapshots:
        local = snapshot.provider == LOCAL_OPENAI_COMPATIBLE_PROVIDER
        provider_code = safe_code(snapshot.provider) or "provider"
        label = (
            LOCAL_PROVIDER_LABEL
            if local
            else safe_display_label(snapshot.display_name or snapshot.provider, provider_code)
        )
        state, detail = _provider_availability_status(snapshot)
        entry = entries.get(snapshot.provider)
        if state == "ready" and entry is not None:
            try:
                usable = build_provider(entry).is_available()
            except Exception:
                usable = False
            if not usable:
                state, detail = "failed", "configured; SDK unavailable"
            elif os.environ.get(entry.api_key_env) and len(os.environ[entry.api_key_env]) < 10:
                state, detail = "failed", "credential too short"
        if entry is not None:
            # OpenAI and Anthropic can price a dry-run and serve eval routes.
            # They cannot execute a full report, so the row must not list those
            # roles as if the key were enough.
            if entry.name in {"openai", "anthropic"}:
                scope = "estimate/eval only"
            else:
                scope = "/".join(entry.roles) or "any"
            detail = scope if state == "not configured" else f"{scope}; {detail}"
            if entry.name == "bedrock":
                detail = f"{detail}; Converse API"
        console.state_row(label, state, detail, label_width=DOCTOR_PROVIDER_LABEL_WIDTH)
        if state in {"unreachable", "failed", "busy"}:
            warnings_count += 1
    return warnings_count


def _check_openai_shutdowns(warnings_count: int) -> int:
    """Warn when OpenAI lists a shutdown the model registry does not record.

    One free, time-bounded ``GET /v1/models`` call; report-only, never changes
    routing.
    """
    from primr.ai.model_shutdowns import ShutdownLookupError, check_openai_shutdowns

    try:
        report = check_openai_shutdowns()
    except ShutdownLookupError as e:
        console.warn(f"OpenAI shutdown lookup failed: {e.reason}")
        return warnings_count + 1
    except Exception as e:
        logger.debug("OpenAI shutdown lookup failed", exc_info=True)
        code = safe_code(type(e).__name__) or "error"
        console.warn(f"OpenAI shutdown lookup failed: {code}; check network and OPENAI_API_KEY")
        return warnings_count + 1

    for finding in report.findings:
        verb = "shut down on" if finding.past else "shuts down on"
        if finding.status == "unrecorded":
            recorded = "registry has no date"
        else:
            replacement = (
                f"; replacement {finding.replacement_model}" if finding.replacement_model else ""
            )
            recorded = f"registry records {finding.recorded_date}{replacement}"
        console.warn(f"{finding.model} {verb} {finding.live_date}; {recorded}")
        warnings_count += 1
    if not report.findings:
        console.ok(f"{report.checked} listed OpenAI model(s); no unrecorded shutdowns")
    if report.unannounced:
        console.info(
            "OpenAI announces no shutdown for recorded retirement(s): "
            + ", ".join(report.unannounced)
        )
    if report.unlisted:
        console.info("Registered but not listed for this key: " + ", ".join(report.unlisted))
    if report.unlisted_retired:
        console.info(f"{len(report.unlisted_retired)} recorded retirement(s) no longer listed")
    return warnings_count


def _configured_lifecycle_providers() -> set[str]:
    """Return registry provider names whose cloud API keys are configured."""
    env_to_provider = {
        "GEMINI_API_KEY": "google",
        "XAI_API_KEY": "xai",
        "OPENAI_API_KEY": "openai",
        "ANTHROPIC_API_KEY": "anthropic",
        "OPENROUTER_API_KEY": "openrouter",
        "AWS_BEARER_TOKEN_BEDROCK": "bedrock",
    }
    return {
        provider for env_var, provider in env_to_provider.items() if os.environ.get(env_var, "")
    }


def _check_model_lifecycle(
    warnings_count: int,
    *,
    providers: set[str] | None = None,
) -> int:
    """Surface offline registry notices for upcoming rate steps and expirations."""
    from primr.ai.model_shutdowns import upcoming_registry_lifecycle_notices

    notices = upcoming_registry_lifecycle_notices(providers=providers)
    if not notices:
        console.ok("No upcoming scheduled rate changes or expirations in active models")
        return warnings_count

    for notice in notices:
        replacement = (
            f"; replacement {notice.replacement_model}" if notice.replacement_model else ""
        )
        if notice.kind == "price_change":
            msg = (
                f"Default model {notice.model} changes rates on "
                f"{notice.effective_date.isoformat()} ({notice.days_until}d): "
                f"{notice.detail}{replacement}"
            )
            console.warn(msg)
            warnings_count += 1
        elif notice.is_active_default:
            verb = "expired on" if notice.days_until <= 0 else "expires on"
            msg = (
                f"Default model {notice.model} {verb} "
                f"{notice.effective_date.isoformat()}{replacement}"
            )
            console.warn(msg)
            warnings_count += 1
        else:
            console.info(
                f"Registered model {notice.model} expires on "
                f"{notice.effective_date.isoformat()} ({notice.days_until}d){replacement}"
            )
    return warnings_count


def _provider_availability_status(snapshot: ProviderQuotaSnapshot) -> tuple[str, str]:
    """Return sanitized state and detail; never expose local hosts or models."""
    decision = availability_decision(snapshot)
    error = safe_code(snapshot.error) or "availability_error"
    if snapshot.provider == LOCAL_OPENAI_COMPATIBLE_PROVIDER:
        model_count = safe_count(snapshot.metadata.get("model_count", 0))
        if decision.available:
            return "ready", f"{model_count} local model(s); $0 API runtime"
        if decision.state is AvailabilityState.BUSY:
            return "busy", f"retry after {decision.retry_after_seconds or 0}s"
        source = safe_code_or(snapshot.metadata.get("endpoint_source"), "unknown")
        if source == "default_localhost" and not any(
            os.environ.get(name)
            for name in ("OLLAMA_API_KEY", "OLLAMA_BASE_URL", "LOCAL_LLM_BASE_URL")
        ):
            return "not configured", "optional; no local server detected"
        return "unreachable", error
    if not snapshot.metadata.get("configured", snapshot.ok) and error == "missing_api_key":
        return "not configured", safe_env_label(snapshot.metadata.get("api_key_env"))
    if not decision.available:
        return "unreachable", error
    return "ready", "key and SDK present; live model probe skipped"


def _check_dependencies(all_passed: bool, warnings_count: int) -> tuple[bool, int]:
    """Check required dependencies without risking the doctor process.

    Playwright starts a native driver while launching Chromium. A preview
    Python or newly released platform wheel can terminate the process before
    Python has an opportunity to raise an exception. Keep that probe in a
    short-lived child so doctor can report the failure instead of crashing.
    The child runs the same launch preflight uses.
    """
    from primr.data.scraping.playwright_compat import (
        SYNC_BROWSER_UNAVAILABLE_REASON,
        chromium_readiness_probe,
        sync_browser_runtime_supported,
    )

    if not sync_browser_runtime_supported():
        console.warn(SYNC_BROWSER_UNAVAILABLE_REASON)
        console.info("Safe non-Playwright collection tiers remain available")
        return all_passed, warnings_count + 1

    try:
        result = subprocess.run(
            [sys.executable, "-c", chromium_readiness_probe()],
            capture_output=True,
            check=False,
            timeout=30,
            text=True,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        console.warn(f"Playwright not ready: isolated probe failed ({type(e).__name__})")
        console.info("  Run: playwright install chromium")
        return all_passed, warnings_count + 1

    if result.returncode == 0:
        console.ok("Playwright Chromium available")
        return all_passed, warnings_count

    message = (result.stdout or "").strip()
    if result.returncode == 2 and message:
        console.error(message)
        return False, warnings_count

    if not message:
        message = f"Playwright not ready: isolated probe exited with status {result.returncode}"
    console.warn(message)
    console.info("  Run: playwright install chromium")
    return all_passed, warnings_count + 1


def _check_filesystem(all_passed: bool, warnings_count: int) -> tuple[bool, int]:
    """Check filesystem access."""

    def _atomic_write_probe(directory: str) -> None:
        # Probe the same temp-write + atomic_replace path real runs use for
        # state files, so doctor surfaces the sync-client/antivirus lock
        # contention (OneDrive et al.) that would bite a live pipeline.
        os.makedirs(directory, exist_ok=True)
        target = os.path.join(directory, ".primr_test")
        tmp = f"{target}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("test")
            f.flush()
            os.fsync(f.fileno())
        atomic_replace(tmp, target)
        os.remove(target)

    try:
        _atomic_write_probe(OUTPUT_DIR)
        console.ok("Output directory writable")
    except Exception as e:
        console.error(f"Cannot write to output directory: {e}")
        all_passed = False

    try:
        _atomic_write_probe(WORKING_DIR)
        console.ok("Working directory writable")
    except Exception as e:
        console.error(f"Cannot write to working directory: {e}")
        all_passed = False

    try:
        cache_path = os.path.join(LOGS_DIR, "cache.db")
        if os.path.exists(cache_path):
            cache_size = os.path.getsize(cache_path) / (1024 * 1024)
            console.ok(f"Cache accessible ({cache_size:.1f} MB)")
        else:
            console.ok("Cache directory ready")
    except Exception as e:
        console.warn(f"Cache check failed: {e}")
        warnings_count += 1

    return all_passed, warnings_count


def _check_api_connectivity(all_passed: bool, warnings_count: int) -> tuple[bool, int]:
    """Report live-probe policy without making a billable generation request."""
    gemini_key = os.environ.get("GEMINI_API_KEY", "")
    if gemini_key:
        console.ok("Gemini key present; live model probe skipped to avoid model spend")
    else:
        console.info("No Gemini key; no live model probe requested")

    return all_passed, warnings_count


def _check_gemini_resources(all_passed: bool, warnings_count: int) -> tuple[bool, int]:
    """Check for orphaned Gemini resources that could be incurring costs."""
    gemini_key = os.environ.get("GEMINI_API_KEY", "")
    if not gemini_key:
        console.info("Skipping Gemini resource check (no API key)")
        return all_passed, warnings_count

    try:
        from google import genai

        client = genai.Client(api_key=gemini_key, http_options=default_genai_http_options())
        python_cmd = f'"{sys.executable}"'

        try:
            caches = list(client.caches.list())
            if caches:
                console.warn(f"Found {len(caches)} orphaned cache(s) - costing money!")
                console.info(
                    f"  Run: {python_cmd} scripts/check_gemini_resources.py --delete-caches"
                )
                warnings_count += 1
            else:
                console.ok("No orphaned caches")
        except Exception:
            logger.debug("Could not list Gemini caches", exc_info=True)
            console.warn("Gemini cache inventory could not be verified")
            warnings_count += 1

        try:
            stores = list(client.file_search_stores.list())
            if stores:
                console.warn(f"Found {len(stores)} orphaned file search store(s)")
                console.info(
                    f"  Run: {python_cmd} scripts/check_gemini_resources.py "
                    "--delete-stores --force-empty"
                )
                warnings_count += 1
            else:
                console.ok("No orphaned file search stores")
        except Exception:
            logger.debug("Could not list Gemini file search stores", exc_info=True)
            console.warn("Gemini file search store inventory could not be verified")
            warnings_count += 1

    except ImportError:
        console.warn("google-genai not installed, skipping resource check")
        warnings_count += 1
    except Exception:
        logger.debug("Gemini resource check failed", exc_info=True)
        console.warn("Gemini resource inventory could not be verified")
        warnings_count += 1

    return all_passed, warnings_count


def _check_key_shadowing(warnings_count: int) -> int:
    """Warn when an OS environment variable shadows a configured .env key.

    A common, confusing failure mode: the user edits the .env file but a stale
    shell/OS environment variable keeps overriding it, so the change never takes
    effect and key validation keeps using the old value.
    """
    from primr.config.env import KEY_HELP, describe_key_source, mask_secret

    for env_name in KEY_HELP:
        _active, _source, shadowed = describe_key_source(env_name)
        if shadowed is not None:
            console.warn(
                f"{env_name} is set by an OS environment variable, which overrides your "
                f".env file value ({mask_secret(shadowed)}). Edits to the .env file are "
                f"ignored until you clear the environment variable."
            )
            warnings_count += 1
    return warnings_count


def _show_file_locations() -> None:
    """Surface where each category of primr file lives.

    One place that documents the on-disk story (roadmap #12): per-run
    artifacts resolve relative to the invocation directory; shared state
    (vendor research) lives in the per-user cache so it is never duplicated
    per company folder. Durable operator state (research memory) lives in the
    per-user data directory.
    """
    from pathlib import Path

    from primr.agentic.memory import get_default_memory_path
    from primr.core.vendor_research import get_vendor_research_dir
    from primr.utils.usage_tracker import get_usage_file
    from primr.utils.user_cache import get_user_cache_dir, get_user_data_dir

    locations = [
        ("Deliverables (per run)", str(Path(OUTPUT_DIR).resolve())),
        ("Working files (per run)", str(Path(WORKING_DIR).resolve())),
        ("User cache (shared)", str(get_user_cache_dir())),
        ("User data (durable)", str(get_user_data_dir())),
        ("Research memory", str(get_default_memory_path())),
        ("Vendor research (shared)", str(get_vendor_research_dir())),
        ("Usage history", str(get_usage_file().resolve())),
    ]
    for label, path in locations:
        console.wrapped(f"{label}: {path}", indent="  ")
    console.info(
        "Per-run folders are safe to archive/delete after a run; "
        "the user cache is shared across runs (PRIMR_CACHE_DIR to relocate), "
        "and durable memory and usage history use PRIMR_DATA_DIR when relocation is needed."
    )


def run_scraper_stats() -> int:
    """`primr doctor --scraper-stats`: per-tier analytics across recent runs.

    Aggregates the JSONL scrape traces (logs/scrape_traces/) into per-tier
    success rate, latency p95, and content-quality signals so sticky-tier
    policy and circuit-breaker thresholds can be tuned from data.
    """
    from primr.data.scraping.trace_stats import (
        DEFAULT_TRACE_DIR,
        aggregate_scraper_stats,
        format_scraper_stats,
    )

    console.banner("Scraper Stats")
    console.blank()

    summary = aggregate_scraper_stats()
    if summary is None:
        console.info(f"No scrape traces found under {DEFAULT_TRACE_DIR.resolve()}")
        console.info("Run a research job first; traces are written per run.")
        return 0

    for line in format_scraper_stats(summary).splitlines():
        console.info(line)
    return 0


def _check_transport_security(
    all_passed: bool,
    warnings_count: int,
    *,
    show_default: bool = True,
) -> tuple[bool, int]:
    """Check offline OpenSSL PQ capability and active provider TLS profile."""
    from primr.utils.pq_transport import PQTransportPolicy, inspect_runtime_tls_capabilities

    try:
        caps = inspect_runtime_tls_capabilities()
    except ValueError as exc:
        console.error(f"Invalid transport TLS profile: {exc}")
        return False, warnings_count

    if caps.active_provider_policy is PQTransportPolicy.STRICT_PQ:
        if caps.pq_enforcement_supported:
            console.ok("Provider TLS profile: strict-pq (ML-KEM hybrid)")
        else:
            console.error(f"Provider TLS profile: strict-pq unsupported ({caps.openssl_version})")
            all_passed = False
    elif not show_default:
        return all_passed, warnings_count
    elif caps.pq_enforcement_supported:
        console.ok("Provider TLS profile: default (strict-pq capable)")
    else:
        console.info("Provider TLS profile: default (no OpenSSL ML-KEM)")

    if console.verbose:
        groups = ", ".join(caps.default_pq_hybrid_groups) or "none"
        console.wrapped(f"PQ hybrid groups: {groups} ({caps.openssl_version})", indent="  ")
        console.wrapped(
            "Public scraping stays decoupled from strict-pq; "
            "TLS hybrid KEX does not establish PQ certificate auth.",
            indent="  ",
        )
    return all_passed, warnings_count


def run_doctor(*, fix: bool = False) -> int:
    """Run system diagnostics. Exit code 0 if all checks pass, 1 otherwise."""
    console.banner("Primr Doctor")
    console.blank()

    all_passed = True
    warnings_count = 0

    console.step("Environment")
    py_version = sys.version_info
    if py_version >= (3, 11):
        console.ok(f"Python {py_version.major}.{py_version.minor}.{py_version.micro}")
    else:
        console.error(f"Python {py_version.major}.{py_version.minor} (need 3.11+)")
        all_passed = False
    _show_install_source()

    console.step("Configuration")
    all_passed, warnings_count = _check_api_keys(all_passed, warnings_count)
    warnings_count = _check_key_shadowing(warnings_count)
    all_passed, warnings_count = _check_transport_security(
        all_passed,
        warnings_count,
        show_default=console.verbose
        or bool(os.environ.get("PRIMR_PROVIDER_TLS_PROFILE", "").strip()),
    )

    if _search_probe_configured():
        console.step("Connectivity")
        all_passed, warnings_count = _check_search_connectivity(all_passed, warnings_count)

    console.step("Providers")
    warnings_count = _check_provider_availability(warnings_count)

    if os.environ.get("OPENAI_API_KEY"):
        console.step("OpenAI Model Lifecycle")
        warnings_count = _check_openai_shutdowns(warnings_count)

    lifecycle_providers = _configured_lifecycle_providers()
    if lifecycle_providers:
        console.step("Model Lifecycle")
        warnings_count = _check_model_lifecycle(warnings_count, providers=lifecycle_providers)

    console.step("Dependencies")
    all_passed, warnings_count = _check_dependencies(all_passed, warnings_count)

    console.step("File System")
    all_passed, warnings_count = _check_filesystem(all_passed, warnings_count)

    if console.verbose:
        console.step("File Locations")
        _show_file_locations()

    if os.environ.get("GEMINI_API_KEY"):
        console.step("Gemini Resources")
        all_passed, warnings_count = _check_gemini_resources(all_passed, warnings_count)

    console.step("Updates")
    warnings_count += _check_for_update()

    console.blank()
    if all_passed:
        console.wrapped("Keyless ready: prep | recon | render ($0 model calls)")
        if warnings_count:
            console.wrapped(f"{warnings_count} warning(s); see details above")
        console.wrapped('Next: primr prep "ExampleCo" https://example.com --dry-run')
    else:
        console.error("Some checks failed; see details above")
        console.wrapped("Next: primr doctor --fix")

    if fix:
        if all_passed and warnings_count == 0:
            return 0
        from primr.core.cli_init import _run_init_flow

        console.blank()
        console.info("Launching guided setup...")
        return _run_init_flow(
            non_interactive=not can_prompt_for_input(),
            assume_yes=False,
            skip_browsers=False,
            run_doctor_after=True,
            doctor_runner=run_doctor,
        )

    return 0 if all_passed else 1


def _show_install_source() -> None:
    """Show which primr is actually running, and from where.

    This is the single most useful line for the "why doesn't my command exist"
    confusion: a stale released install (pipx/pip) shadows a newer working tree.
    An editable/dev install resolves the package *inside* the source tree rather
    than site-packages, so we can tell the two apart and flag a mismatch with
    the repo the user is sitting in.
    """
    from importlib import import_module

    _pkg = import_module("primr")

    pkg_dir = os.path.dirname(_pkg.__file__)
    editable = "site-packages" not in pkg_dir.replace("\\", "/")
    kind = "editable/dev" if editable else "installed release"
    console.ok(f"primr {_pkg.__version__} ({kind})")
    if console.verbose:
        console.wrapped(f"  running from {pkg_dir}", indent="  ")
        console.wrapped(f"  python {sys.version.split()[0]} @ {sys.executable}", indent="  ")

    from primr.config.env import keystore_sandbox_warning

    sandbox = keystore_sandbox_warning()
    if sandbox:
        console.warn(f"  {sandbox}")
    if not editable:
        # A released install in a directory that also looks like a primr checkout
        # is the classic "my edits aren't taking" trap.
        cwd = os.getcwd()
        if os.path.exists(os.path.join(cwd, "src", "primr", "__init__.py")):
            console.warn(
                "  You are inside a primr checkout but running an installed release, "
                "not this source. Editable dev install: pip install -e .  (or use uv run primr)"
            )


def _check_for_update() -> int:
    """Report whether a newer primr release is available on PyPI.

    An unreachable release source is a warning, not a pass. The doctor exit
    code still follows hard failures only.
    """
    from primr import __version__
    from primr.utils.version_check import get_latest_version, is_newer, update_check_disabled

    if update_check_disabled():
        console.muted("Update check disabled (PRIMR_NO_UPDATE_CHECK)")
        return 0

    try:
        latest = get_latest_version(force=True)
    except Exception:
        logger.debug("doctor update check failed", exc_info=True)
        latest = None
    if not latest:
        console.warn(f"Update check skipped (no network); installed v{__version__}")
        return 1
    if is_newer(latest, __version__):
        console.warn(f"Update available: v{__version__} -> v{latest}")
        console.info("  Run: primr update")
        return 1
    console.ok(f"primr is up to date (v{__version__})")
    return 0
