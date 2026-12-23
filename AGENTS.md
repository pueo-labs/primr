# Primr

Primr turns a company name and website into evidence-grounded, long-form strategic reports (Strategic Overview, YAML-defined strategy documents, and optional skill packs) as Word and Markdown artifacts. It is a CLI-first, local-first Python package (`src/` layout), LLM API client, adaptive scraper, and MCP/A2A agent that trains and serves no models. Read [README.md](README.md), the [Company Analyst Product Contract](docs/design/company-analyst-product-contract.md), [ROADMAP.md](ROADMAP.md), and [docs/NEXT_STEPS.md](docs/NEXT_STEPS.md) before changing source. Operating primr is documented separately in [clients/primr-operator.md](clients/primr-operator.md).

Reports mix cited facts with reasoned strategy because companies rarely publish strategy. Never frame report quality as fact verification or gate prose quality with regexes or a lone LLM judge. Hard floors (resolving citations, valid rendered artifacts, spend gates, and SSRF/fencing boundaries) remain automated and blocking.

## Layout and seams

`src/primr/` uses one package per concern: `core/` (pipeline orchestration, CLI, strategy), `ai/` (providers, routing, deep research), `data/` (scraping, hiring, fallbacks), `pipeline/` (recovery, retries, circuit breakers), `prompts/` (YAML composition), `output/` (MD/TXT/DOCX rendering), `qa/` (analysis, calibration), `agentic/` (hypotheses, hooks, subagents), `skill_pack/` (planning, authoring, validation), `config/` (near-leaf settings/env/models), `utils/` (shared seams), and `mcp_server/`, `a2a/`, `api/` (agent and HTTP surfaces).

Use the existing seam rather than inventing a second way:
- Async from sync: `utils.async_utils.run_sync` (not bare `asyncio.run` or `get_event_loop`)
- Console and logging: `utils.console.get_console()` and `utils.logging_config.get_logger(__name__)` (not `print(` or `logging.getLogger`)
- Config, JSON, atomic writes, models: `config/` (`settings`, `env`, `models`), stdlib `json`, `utils.atomic_io`, and `config/models.py` (no ad-hoc `os.environ` reads or hardcoded model strings)
- Outbound HTTP: existing scraping-tier clients or `data.http_client` (the multi-client scrape set is closed)
- MCP HTTP trust and local jobs: SDK transport security + `config.mcp` allowlists; `LocalJobSupervisor` + `SingleJobStore`

Sources of truth: [README.md](README.md), [ROADMAP.md](ROADMAP.md), [docs/NEXT_STEPS.md](docs/NEXT_STEPS.md), [docs/design/](docs/design/README.md). Source, tests, and lockfiles outrank stale prose.

Agent scratch directory: `.agent/` (gitignored; never store secrets there).

<!-- agent-baseline v1. Shared across repositories. Edit the canonical copy, not this block. -->
## Working agreements

### Start tidy, stop tidy
Work here may come from several agent tools, and sessions can end partway through a task.
- **Check first.** Before new work, run `git fetch --prune`, then check `git worktree list`, local and remote branches, and open PRs. Finish, merge or park leftover work instead of starting a parallel attempt. Squash merges hide merged work from ancestry, so check PR state, not only `git branch --merged`.
- **Checkpoint and hand off.** Commit and push at meaningful checkpoints. Before stopping, leave a short handoff note in the PR or commit message saying what is done and what is next.
- **Keep the tree clean.** Fixtures, scratch scripts, logs and generated output go only in the designated test or temp locations or this repository's gitignored agent scratch directory. Remove scratch artifacts before finishing.
- **Leave no orphans.** Merge promptly, delete merged branches, and close finished PRs and issues. Remove a worktree or branch only once its work is merged or pushed, never with `--force`. Run `git worktree prune` for entries whose directories are gone.
- **Goal state.** One `main` with CI passing. Never leave `main` red or work stranded on a side branch.
- **Ask when unclear.** If it is unclear whether leftover work should be finished, kept or removed, stop and ask instead of guessing.

### Evidence over assertion
- Done means the repository's own checks pass on the exact revision and the evidence matches the claim: a test, a smoke run, a measurement. Say which commands ran and what they showed.
- The author of a change never certifies its own work. Tests you wrote or changed are judged by CI or an independent reviewer, not by your summary.
- Never weaken, skip or delete a check, test or lint rule to get green. Fix the root cause, or stop and report.

### Stay current
- Use the latest stable release of dependencies, toolchains, actions and base images. Pins and lockfiles exist for reproducibility and are bumped by automation; they are never a reason to stay on an old version.
- Never downgrade or pin back to make CI pass. A hold needs a reason, a linked upstream issue and an expiry date, and is tracked as debt.
- Fix security advisories by updating.

### Privacy, spend and CI
- Privacy first: no telemetry, analytics or phone-home code. Network calls only for the product's stated purpose.
- No paid service calls, cloud resources or new spend without the owner's explicit approval. Add a dependency only with a stated need.
- Private repositories run CI only on the self-hosted runners, with no hosted fallback. Public repositories never use self-hosted runners.
- Never cancel CI runs, and never set `cancel-in-progress: true`.

### Writing and attribution
- No AI or tool attribution anywhere: no `Co-authored-by` trailer naming a tool, model or bot, no "Generated with" lines, and no tool names as credit in commits, PRs, issues, release notes, comments or docs.
- No em dashes, en dashes or emoji in anything written to the repository or forge.
- Instruction files name no individuals. Say "the owner" or "the maintainer".
<!-- end agent-baseline v1 -->

## Verify

Setup: `uv sync --locked --all-extras`, then `uv run playwright install chromium` and `uv run patchright install chromium`. Use `--no-sync` during verification. Toolchain: pinned in `.python-version`, `pyproject.toml`, and CI workflows. Do not restate toolchain versions here.

```bash
uv run --no-sync primr --version
uv run --no-sync pytest tests/test_architecture.py -q
uv run --no-sync ruff check src/primr/
uv run --no-sync ruff format --check src/ tests/
uv run --no-sync mypy src/primr/ --ignore-missing-imports --disable-error-code=import-untyped --exclude 'src/primr/api/'
uv run --no-sync zensical build --strict
uv run --no-sync bandit -r src/primr -c .bandit --severity-level medium --confidence-level medium -q
uv run --no-sync pip-audit
PRIMR_VALIDATE_SDIST=1 uv run --no-sync pytest tests/test_release_integrity.py::test_built_sdist_matches_release_inventory -q
GEMINI_API_KEY=fake-key-for-ci-tests uv run --no-sync pytest -q tests/test_core/test_resume_recovery.py tests/test_core/test_research_agent_resume.py tests/test_data/test_scrape_resume.py --cov=primr.core.cli --cov=primr.core.research_agent --cov=primr.data.scrape --cov-fail-under=13 --cov-report=term
GEMINI_API_KEY=fake-key-for-ci-tests uv run --no-sync pytest tests/ --ignore=tests/manual -x --tb=short -q -k "not test_wait_times_out_when_no_change" -m "not integration" --cov=src/primr --cov-branch --cov-fail-under=81
```

In PowerShell, set `$env:GEMINI_API_KEY = 'fake-key-for-ci-tests'` and `$env:PRIMR_VALIDATE_SDIST = '1'` before running. For portable plugin changes, also run `uv run --no-sync python scripts/sync_agent_plugin.py --check` and `uv run --no-sync pytest tests/test_agent_plugin.py -q`.

## Repository gates

- **Spend and approval:** never launch a billable run without a fresh dry-run estimate, explicit approval, and a hard budget cap. Keep real provider calls out of local tests.
- **Security and privacy:** route every outbound URL through `utils.security.is_safe_url` (validated post-redirect); fence untrusted scraped text with `utils.content_sanitizer.fence_untrusted`; never commit real company data (use `Acme Corp`, `ExampleCo`, `acme.example`) or secrets.
- **Product boundary:** Primr is single-job by design (URL in, artifact out); do not add daemons or always-on watchers. New user-facing CLI features use noun/verb subcommands (`primr <command> [args]`), not new legacy flag-commands.
- **Architecture and typing:** verify library APIs and model IDs against `uv.lock`, `config/models.py`, and current docs rather than memory. Do not grow files pinned in `tests/test_architecture.py` or add files over ~800 lines without a split plan. Keep `config/` near-leaf, preserve `check_untyped_defs = True`, and never add `ignore_errors` mypy modules or lower the coverage ratchet.
- **Generated files and dependencies:** regenerate `agent-plugin/` via `scripts/sync_agent_plugin.py`, Primr Zero mirrors via `scripts/sync_primr_zero_skill.py`, and both `deploy/*-requirements.lock` exports via the CI-pinned `uv` release (see [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md)). Never add unused dependencies; heavy peripheral libraries belong in optional extras.
- **Git, CI, and releases:** branch off `main` and merge via PR. Never add workflow concurrency groups that cancel runs; serialized release/Pages workflows must use `cancel-in-progress: false` and `queue: max` (checked by `tests/test_supply_chain_pins.py`). Update `docs/CHANGELOG.md` under `[Unreleased]` for user-facing changes, and synchronize all version surfaces (`pyproject.toml`, `src/primr/__init__.py`, `uv.lock`, `CITATION.cff`, `claude-code/.claude-plugin/plugin.json`, `agent-plugin/plugin.json`, `openclaw/Dockerfile.primr`, `ROADMAP.md`, `docs/NEXT_STEPS.md`, `docs/README.md`) in release changes.

## Deeper docs

- [docs/CONTRIBUTING.md](docs/CONTRIBUTING.md): dev setup, container lock exports, dependency workflow, test shards
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): package layout, seams, and execution stages
- [docs/design/runtime-language-boundaries.md](docs/design/runtime-language-boundaries.md): Python-first runtime and language adoption gates
- [docs/design/agentic-balance.md](docs/design/agentic-balance.md): determinism vs model judgment and layered eval rules
- [docs/CHANGELOG.md](docs/CHANGELOG.md): shipped release history
