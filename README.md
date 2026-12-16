# Primr

[![CI](https://github.com/pueo-labs/primr/actions/workflows/ci.yml/badge.svg)](https://github.com/pueo-labs/primr/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/primr.svg)](https://pypi.org/project/primr/)
[![Python 3.11-3.15](https://img.shields.io/badge/Python-3.11--3.15-blue.svg)](https://www.python.org/downloads/)
[![License: Apache 2.0](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/pueo-labs/primr/badge)](https://scorecard.dev/viewer/?uri=github.com/pueo-labs/primr)

**Company name + website → researched, long-form strategic reports.**
Built for agent hosts and the CLI: structured research, strategic insight, and
durable Word and Markdown artifacts, not a free-form chat essay.

Point Primr at a company name and website and it does three things:

1. **Strategic Overview.** It researches the company in depth: scrapes the
   site, reads job postings, gathers news, recon, and industry analysis. Then
   it writes a detailed long-form Company Strategic Overview: what the company
   does, how it makes money, its market, tensions, risks, and the questions
   worth asking. That is far more than a list of facts.
2. **AI Strategy.** It builds on everything learned, plus the technology the
   company appears to use (from DNS recon and current platform news), to write
   a long-form AI Strategy. It ideates on what the company may already be
   doing and on what most likely makes sense for it next.
3. **Skill pack (optional).** It ideates on the company's key roles and drafts
   AI agent skills for them.

Facts are cited where sources exist. Strategy and ideas are informed reasoning,
because companies rarely publish their strategy.

Run it two ways. In an agent host (Claude Code, Claude Cowork, Copilot Cowork,
Codex, and others), a bare request defaults to **Primr Zero**: keyless evidence
collection in Primr, with research and writing in the host plan instead of paid
Primr API calls. Run directly in a terminal, the CLI uses the provider-backed
pipeline after a fresh dry-run estimate and your approval.

<p align="center">
  <img
    src="docs/images/primr-demo.png"
    alt="Illustrative primr CLI session for ExampleCo: estimate, then report artifacts"
    width="920"
    loading="lazy"
  />
</p>

<p align="center"><sub>Placeholder demo data (ExampleCo), not a live company capture.</sub></p>

```bash
primr "ExampleCo" https://example.co
```

## What it is for

Use Primr when you need a serious first draft for discovery, account planning,
diligence, competitive analysis, or strategy work, not a two-paragraph pre-call
blurb (use normal web search for that).

- Structured brief with confidence labels, not scattered notes
- Research grounded in public evidence, not only search summaries
- Cost-aware local execution: fresh dry-run quote before any billable work
- Reusable Markdown/DOCX artifacts for humans, agents, and downstream tools

Primr is not a generic crawler, a SaaS collaboration app, a model-serving
platform, or a tool for bypassing authentication, paywalls, or site restrictions.

## Start here

| Where you run it | Default path | Spend | Result |
|---|---|---|---|
| Agent chat pointed at Primr | Primr Zero | $0 Primr model API spend; verify host plan allowance | Evidence bundle + host-written sourced dossier |
| Terminal or script | Provider-backed | Billable after a fresh quote and explicit approval | Primr Strategic Overview + AI Strategy artifacts |
| Explicit `primr draft --local BUNDLE` | Installed local model | $0 model API spend on a local runtime | Cited, unvalidated draft Markdown + DOCX from prep evidence |

Both paths can deliver a Strategic Overview and AI Strategy as Markdown and
DOCX (on the Zero path, `primr render <file>.md` converts host Markdown to DOCX
at `$0`). The provider-backed path additionally owns its measured synthesis,
cross-validation, usage accounting, and recovery stages, targeting a complete
report and strategy near `$1` on the Standard recipe. A configured API key is
capability, not consent to spend.

### Agent path

Point a capable agent at this repository and ask:

```text
primr "ExampleCo" https://example.co
```

The agent defaults to Primr Zero unless you explicitly request paid,
provider-backed, or premium execution. `primr prep` runs noninteractively with
no approval flag. For routing rules, MCP/A2A setup, and host handoff, see
[Agent Integration](docs/AGENT_INTEGRATION.md) and
[Zero-Cost / Primr Zero](docs/ZERO_COST.md). For an unvalidated local-model
draft from captured prep evidence, see
[local draft setup and limits](docs/ZERO_COST.md#draft-with-an-installed-local-model).

### Terminal path

```bash
primr "ExampleCo" https://example.co --dry-run --budget 10
primr "ExampleCo" https://example.co                  # foreground, then approve
primr "ExampleCo" https://example.co --skip-confirm   # background / automation, after approval
```

`--skip-confirm` is the noninteractive approval signal for background or
scripted launches after a person has reviewed the fresh quote. Use
`primr orchestrate` with `--max-cost <usd>` for governed multi-step workflows.
See [Run Modes and Costs](docs/RUN_MODES.md) for the full mode matrix, strategy
options, and cost controls.

## Install

- Python 3.11 through 3.15; Python 3.15 is the default
- No API key or GPU needed for `primr recon`, `primr prep`, or `primr render`
- Keys only for provider-backed runs ([OpenRouter gateway](docs/OPENROUTER.md) routes by default when configured, or direct xAI + Gemini; optional direct OpenAI, Anthropic, Bedrock, Azure)
- `primr init` installs browser dependencies for scrape tiers

```bash
uv tool install --python 3.15 primr
primr --version
```

With pipx, use `pipx install --python python3.15 primr` with Python 3.15
installed. Plain `pip install primr` also works inside a Python 3.11 through
3.15 virtual environment. Download and inspect convenience installers before
running them. For those scripts, upgrades, PATH fixes, and source-checkout
setup, see [Installation and Upgrades](docs/INSTALLATION.md).

Provider-backed setup only when you want billable runs:

```bash
primr init
primr doctor
```

Keys and settings: [API Key Setup](docs/API_KEYS.md) |
[OpenRouter Gateway](docs/OPENROUTER.md) | [Configuration](docs/CONFIG.md).

## Common commands

| Need | Command | Guide |
|------|---------|-------|
| Agent-host dossier (Zero by default) | `primr "Company" https://company.com` | [Zero-Cost](docs/ZERO_COST.md) |
| Keyless evidence bundle | `primr prep "Company" https://company.com` | [Zero-Cost](docs/ZERO_COST.md) |
| Estimate a paid run with a ceiling | `primr "Company" https://company.com --dry-run --budget 10` | [Run Modes](docs/RUN_MODES.md) |
| Strategic Overview only | `primr "Company" https://company.com --no-ai-strategy` | [Run Modes](docs/RUN_MODES.md) |
| Site corpus only | `primr "Company" https://company.com --mode scrape` | [Run Modes](docs/RUN_MODES.md) |
| DNS only (no keys) | `primr recon company.com` | [Run Modes](docs/RUN_MODES.md) |
| Skills pack | `primr skills "Company" https://company.com` | [Skill Packs](docs/SKILL_PACK.md) |
| Tracked companies and memory | `primr company list` / `primr memory "Company"` | [Research memory](docs/design/2.0-research-memory.md) |
| Optional leadership brief | `primr "Company" https://company.com --execs` | [Run Modes](docs/RUN_MODES.md#optional-leadership-brief) |
| Markdown to DOCX/TXT ($0) | `primr render "output/report.md"` | [Artifacts](docs/ARTIFACTS.md) |
| Strategy on existing report | `primr --ai-strategy-only "output/report.md" --dry-run` | [Strategy Portfolio](docs/STRATEGY_PORTFOLIO.md) |
| Check or install an update | `primr update --check` / `primr update` | [Installation](docs/INSTALLATION.md) |

Focused help: `primr --help`. Everything: `primr --help-all`.

## Cost gate

Billable runs require a fresh `--dry-run` estimate and explicit approval. A
`--budget 10` cap sets a hard $10 ceiling for that run, not a target or launch
permission; oversized plans refuse before any paid call. Unattended runs stay
fail-closed without their explicit approval flag. See
[Run Modes and Costs](docs/RUN_MODES.md#cost-controls).

## Outputs

Default: customer-facing files under `output/`, diagnostics under `working/`.

- `<Company>_Strategic_Overview_<date>.md` / `.docx`
- `<Company>_AI_Strategy_<date>.md` / `.docx` (unless `--no-ai-strategy`)
- `run_manifest.json` (estimate, approval, audit)

Agent inventory (paths and roles only, no report body):
`primr://output/artifacts/by_job/{job_id}`. See [Artifacts](docs/ARTIFACTS.md)
and [Recovery](docs/RECOVERY.md).

## Docs

| Topic | Guide |
|-------|-------|
| Product and delivery contract | [Company Analyst Product Contract](docs/design/company-analyst-product-contract.md) |
| Installation and upgrades | [Installation](docs/INSTALLATION.md) |
| Run modes and costs | [Run Modes](docs/RUN_MODES.md) |
| Primr Zero / host-assisted | [Zero-Cost](docs/ZERO_COST.md) |
| Agent / MCP / A2A | [Agent Integration](docs/AGENT_INTEGRATION.md) · [API](docs/API.md) |
| API keys | [API Keys](docs/API_KEYS.md) |
| OpenRouter gateway | [OpenRouter](docs/OPENROUTER.md) |
| Configuration | [Configuration](docs/CONFIG.md) |
| Artifacts and recovery | [Artifacts](docs/ARTIFACTS.md) · [Recovery](docs/RECOVERY.md) |
| Skill packs | [Skill Packs](docs/SKILL_PACK.md) |
| Security | [Security](docs/SECURITY.md) |
| Contributing and architecture | [Contributing](docs/CONTRIBUTING.md) · [Architecture](docs/ARCHITECTURE.md) |
| Direction and next changes | [Next Steps](docs/NEXT_STEPS.md) · [Roadmap](ROADMAP.md) |
| Release history | [Changelog](docs/CHANGELOG.md) · [GitHub releases](https://github.com/pueo-labs/primr/releases) |

Docs site index: [docs/README.md](docs/README.md).

## Disclaimer

Primr retrieves and analyzes public web content. You are responsible for site
terms, provider costs, output accuracy, and legal fit. AI-generated analysis can
be wrong or outdated. Verify important findings before acting on them.

## License

Apache 2.0. See [LICENSE](LICENSE).
