"""CLI adapters for local research memory and tracked-company profiles."""

from __future__ import annotations

import argparse
import sys
from typing import Any

from primr.utils.console import console, prompt_yes_no
from primr.utils.terminal import can_prompt_for_input
from primr.utils.validators import InputValidationError


def add_memory_company_arguments(parser: argparse.ArgumentParser) -> None:
    """Register research-memory and tracked-company profile CLI flags."""
    parser.add_argument(
        "--memory",
        type=str,
        metavar="COMPANY",
        help="View research memory (hypotheses) for a company",
    )
    parser.add_argument(
        "--memory-list", action="store_true", help="List all companies with research memory"
    )
    parser.add_argument(
        "--memory-clear",
        type=str,
        metavar="COMPANY",
        help="Clear research memory and tracked profile for one company (use --yes non-interactively)",
    )
    parser.add_argument(
        "--memory-clear-all",
        action="store_true",
        help="Clear all research memory and tracked company profiles (use --yes non-interactively)",
    )
    parser.add_argument(
        "--company-track",
        type=str,
        metavar="COMPANY",
        help="Track a company profile in the local per-user data directory",
    )
    parser.add_argument(
        "--company-url",
        type=str,
        metavar="URL",
        help="Company URL for --company-track",
    )
    parser.add_argument(
        "--company-list",
        action="store_true",
        help="List tracked company profiles",
    )
    parser.add_argument(
        "--company-show",
        type=str,
        metavar="COMPANY",
        help="Show a tracked company profile",
    )
    parser.add_argument(
        "--company-export",
        type=str,
        metavar="COMPANY",
        help="Export a tracked company profile bundle",
    )


def rewrite_company_command_args(
    args: list[str] | None,
    parser: argparse.ArgumentParser,
) -> list[str]:
    """Rewrite leading `company ...`, `memory ...`, and `orchestrate ...` syntax into flags."""
    raw_args = list(sys.argv[1:] if args is None else args)
    if not raw_args:
        return raw_args

    lead = raw_args[0].casefold()
    if lead == "orchestrate":
        return ["--orchestrate", *raw_args[1:]]

    if lead == "memory":
        return _rewrite_memory_command_args(raw_args, parser)

    if lead != "company":
        return raw_args

    if len(raw_args) == 1:
        return ["--company-list"]

    action = raw_args[1].casefold()
    if action == "list":
        trailing = raw_args[2:]
        if trailing and not trailing[0].startswith("-"):
            parser.error("Usage: primr company list")
        return ["--company-list", *trailing]

    if action == "track":
        if (
            len(raw_args) < 4
            or raw_args[2].startswith("-")
            or raw_args[3].startswith("-")
            or (len(raw_args) > 4 and not raw_args[4].startswith("-"))
        ):
            parser.error('Usage: primr company track "Company Name" https://company.com')
        return ["--company-track", raw_args[2], "--company-url", raw_args[3], *raw_args[4:]]

    if action == "show":
        if (
            len(raw_args) < 3
            or raw_args[2].startswith("-")
            or (len(raw_args) > 3 and not raw_args[3].startswith("-"))
        ):
            parser.error('Usage: primr company show "Company Name"')
        return ["--company-show", raw_args[2], *raw_args[3:]]

    if action == "export":
        if (
            len(raw_args) < 3
            or raw_args[2].startswith("-")
            or (len(raw_args) > 3 and not raw_args[3].startswith("-"))
        ):
            parser.error('Usage: primr company export "Company Name"')
        return ["--company-export", raw_args[2], *raw_args[3:]]

    parser.error("Unknown company action. Use track, list, show, or export.")
    return raw_args


def _rewrite_memory_command_args(
    raw_args: list[str],
    parser: argparse.ArgumentParser,
) -> list[str]:
    if len(raw_args) < 2:
        return raw_args

    action = raw_args[1].casefold()
    if action == "list":
        trailing = raw_args[2:]
        if trailing and not trailing[0].startswith("-"):
            parser.error("Usage: primr memory list")
        return ["--memory-list", *trailing]

    if action == "clear":
        rest = raw_args[2:]
        if not rest:
            parser.error('Usage: primr memory clear "Company Name" [--yes] | --all [--yes]')
        if "--all" in rest:
            trailing = [token for token in rest if token != "--all"]
            if any(not token.startswith("-") for token in trailing):
                parser.error("Usage: primr memory clear --all [--yes]")
            return ["--memory-clear-all", *trailing]
        if rest[0].startswith("-") or (len(rest) > 1 and not rest[1].startswith("-")):
            parser.error('Usage: primr memory clear "Company Name" [--yes]')
        return ["--memory-clear", rest[0], *rest[1:]]

    return raw_args


def _confirm_memory_clear(prompt_text: str, *, assume_yes: bool) -> tuple[bool, int]:
    if assume_yes:
        return True, 0
    if not can_prompt_for_input():
        console.error("Refusing to clear research memory non-interactively. Re-run with --yes.")
        return False, 1
    if not prompt_yes_no(prompt_text, default=False):
        console.info("Cancelled.")
        return False, 0
    return True, 0


def _handle_memory_clear(memory: Any, config: Any) -> int:
    from primr.agentic.company_profiles import CompanyProfileStore

    assume_yes = bool(getattr(config, "init_yes", False))
    try:
        store = CompanyProfileStore()
    except Exception as exc:
        console.error(f"Failed to initialize company profile store: {exc}")
        return 1

    if getattr(config, "memory_clear_all", False):
        proceed, exit_code = _confirm_memory_clear(
            "Clear all stored research memory and tracked company profiles?",
            assume_yes=assume_yes,
        )
        if not proceed:
            return exit_code
        try:
            cleared_memories = memory.clear_all()
            cleared_profiles = store.clear_all()
        except Exception as exc:
            console.error(f"Failed to clear research memory: {exc}")
            return 1
        console.ok(
            f"Cleared {cleared_memories} research memory file(s) and "
            f"{cleared_profiles} tracked company profile(s)."
        )
        return 0

    company = getattr(config, "memory_clear", None)
    if not company:
        return 1
    proceed, exit_code = _confirm_memory_clear(
        f"Clear stored research memory and tracked profile for {company}?",
        assume_yes=assume_yes,
    )
    if not proceed:
        return exit_code
    try:
        deleted_memory = memory.delete_company(company)
        deleted_profile = store.delete_profile(company)
    except (InputValidationError, ValueError, OSError) as exc:
        console.error(f"Failed to clear research memory for {company}: {exc}")
        return 1
    if not deleted_memory and not deleted_profile:
        console.info(f"No stored research memory or tracked profile found for {company}.")
        return 0
    removed_parts: list[str] = []
    if deleted_memory:
        removed_parts.append("research memory")
    if deleted_profile:
        removed_parts.append("tracked company profile")
    console.ok(f"Cleared {' and '.join(removed_parts)} for {company}.")
    return 0


def handle_memory(config: Any) -> int:
    """Handle research memory commands."""
    from primr.agentic.memory import ResearchMemory

    try:
        memory = ResearchMemory()
    except Exception as e:
        console.error(f"Failed to initialize research memory: {e}")
        return 1

    if getattr(config, "memory_clear_all", False) or getattr(config, "memory_clear", None):
        return _handle_memory_clear(memory, config)

    if config.memory_list:
        console.banner("Research Memory")
        companies = memory.list_companies()
        if not companies:
            console.info("No research memory found.")
            console.info("Run research to start tracking hypotheses.")
            return 0

        console.info(f"Found {len(companies)} company/companies with research memory:")
        console.blank()
        for company in sorted(companies):
            hypotheses = memory.get_hypotheses(company)
            console.ok(f"  {company}: {len(hypotheses)} hypothesis/hypotheses")
        return 0

    company = config.memory_company
    if not company:
        if config.website:
            company = config.website
        elif config.company_name and config.company_name.lower() != "memory":
            company = config.company_name
        else:
            console.error("Company name required")
            console.info('Usage: primr memory "Company Name"')
            console.info('   or: primr --memory "Company Name"')
            console.info("   or: primr --memory-list")
            return 1

    console.banner(f"Research Memory: {company}")

    hypotheses = memory.get_hypotheses(company)
    if not hypotheses:
        console.info(f"No hypotheses found for {company}")
        console.info("Run research to generate hypotheses.")
        return 0

    console.info(f"Found {len(hypotheses)} hypothesis/hypotheses:")
    console.blank()

    by_confidence: dict[str, list[Any]] = {}
    for hypothesis in hypotheses:
        level = hypothesis.confidence.value
        if level not in by_confidence:
            by_confidence[level] = []
        by_confidence[level].append(hypothesis)

    order = ["confirmed", "validated", "untested", "invalidated"]
    extra_levels = [level for level in by_confidence if level not in order]
    for level in [*order, *sorted(extra_levels)]:
        if level in by_confidence:
            console.step(f"{level.upper()} confidence ({len(by_confidence[level])})")
            for hypothesis in by_confidence[level]:
                console.info(f"  - {hypothesis.claim}")
                if hypothesis.evidence:
                    if isinstance(hypothesis.evidence, (list, tuple)):
                        evidence_text = "; ".join(str(item) for item in hypothesis.evidence)
                    else:
                        evidence_text = str(hypothesis.evidence)
                    snippet = (
                        f"{evidence_text[:100]}..." if len(evidence_text) > 100 else evidence_text
                    )
                    console.info(f"    Evidence: {snippet}")
                if hypothesis.topic:
                    console.info(f"    Topic: {hypothesis.topic}")
            console.blank()

    return 0


def handle_company(config: Any) -> int:
    """Handle tracked-company profile commands."""
    from primr.agentic.company_profiles import CompanyProfileStore

    try:
        store = CompanyProfileStore()
    except Exception as exc:
        console.error(f"Failed to initialize company profile store: {exc}")
        return 1

    if config.company_profile_list:
        return _handle_company_list(store)

    if config.company_profile_track:
        if not config.company_profile_url:
            console.error("Company URL required")
            console.info('Usage: primr company track "Company Name" https://company.com')
            console.info(
                '   or: primr --company-track "Company Name" --company-url https://company.com'
            )
            return 1
        try:
            profile = store.track(config.company_profile_track, config.company_profile_url)
        except InputValidationError as exc:
            console.error(str(exc))
            return 1
        console.ok(f"Tracked company: {profile.name}")
        console.info(f"URL: {profile.url}")
        console.info(f"Profile: {store.profile_dir(profile)}")
        console.info(f"Freshness: {profile.freshness_status}")
        return 0

    if config.company_profile_show:
        try:
            profile = store.get_profile(config.company_profile_show)
        except InputValidationError as exc:
            console.error(str(exc))
            return 1
        if profile is None:
            console.info(f"No tracked company profile found for {config.company_profile_show}")
            return 0
        console.banner(f"Tracked Company: {profile.name}")
        console.info(f"URL: {profile.url}")
        console.info(f"Freshness: {profile.freshness_status}")
        staleness = _profile_staleness_label(profile)
        if staleness:
            console.info(f"Staleness: {staleness}")
        console.info(f"Last run: {profile.last_run_at or 'none'}")
        console.info(f"Run pointers: {len(profile.run_pointers)}")
        console.info(f"Retention: {profile.retention_policy}")
        console.info(f"Profile: {store.profile_dir(profile)}")
        return 0

    if config.company_profile_export:
        from primr.agentic.memory import ResearchMemory

        try:
            memory = ResearchMemory()
            hypotheses = [
                hypothesis.to_dict()
                for hypothesis in memory.get_hypotheses(
                    config.company_profile_export,
                    include_expired=True,
                )
            ]
            export = store.export_profile(
                config.company_profile_export,
                hypotheses=hypotheses,
            )
        except InputValidationError as exc:
            console.error(str(exc))
            return 1
        except Exception as exc:
            console.error(f"Failed to export company profile: {exc}")
            return 1
        console.ok(f"Exported company profile: {config.company_profile_export}")
        console.info(f"JSON: {export.json_path}")
        console.info(f"Markdown: {export.markdown_path}")
        console.info(f"Hypotheses: {len(export.payload['hypotheses'])}")
        console.info(f"Flagged gaps: {len(export.payload['flagged_gaps'])}")
        return 0

    console.error("Company command required")
    console.info('Usage: primr company track "Company Name" https://company.com')
    console.info("   or: primr company list")
    console.info('   or: primr company show "Company Name"')
    console.info('   or: primr company export "Company Name"')
    return 1


def _handle_company_list(store: Any) -> int:
    console.banner("Tracked Companies")
    profiles = store.list_profiles()
    if not profiles:
        console.info("No tracked company profiles found.")
        console.info('Run: primr company track "Company Name" https://company.com')
        return 0

    console.info(f"Found {len(profiles)} tracked company profile(s):")
    console.blank()
    for profile in profiles:
        console.ok(f"  {profile.name}: {profile.url}")
        staleness = _profile_staleness_label(profile)
        freshness_line = (
            f"{profile.freshness_status} ({staleness})" if staleness else profile.freshness_status
        )
        console.info(f"    Freshness: {freshness_line}")
        console.info(f"    Last run: {profile.last_run_at or 'none'}")
    return 0


def _profile_staleness_label(profile: Any) -> str | None:
    if not isinstance(getattr(profile, "last_run_at", None), str):
        return None
    fn = getattr(profile, "staleness_status", None)
    if not callable(fn):
        return None
    value = fn()
    return value if isinstance(value, str) and value != "unrun" else None
