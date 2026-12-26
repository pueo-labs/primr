# Next Steps

Released baseline: **v1.39.54**

Next implementation candidate: **v1.40.0**

This is Primr's canonical executable queue. It states the next bounded change,
the order in which later release gates unlock, and the evidence required to
advance. It does not assign delivery dates or effort estimates. Version labels
are candidate ship points, not calendar commitments.

Use one source for each kind of information:

| Question | Source of truth |
|----------|-----------------|
| What should be implemented next? | This file |
| What must unlock before a later release band? | [`ROADMAP.md`](https://github.com/pueo-labs/primr/blob/main/ROADMAP.md) |
| Why is a workstream designed this way? | [`docs/design/`](design/README.md) |
| What has already shipped? | [`CHANGELOG.md`](CHANGELOG.md) |
| What must the product remain? | [Company Analyst Product Contract](design/company-analyst-product-contract.md) |

When these sources disagree, correct the stale source in the same pull request.
Do not create another active queue in a design document or issue description.

## Product filter

Every release must strengthen the same product: a bare company-and-website
invocation produces an evidence-grounded long-form Strategic Overview and
selected YAML strategy documents as reliable Markdown and Word artifacts.
Primr is a research and consulting-prep tool whose reports mix cited facts with
reasoned strategy that is usually not public. It is not only a fact checker:
quality means grounded research plus sharper, more specific, more useful
strategic thinking, never just more verifiable statements. Primr Zero stays the free-first agent-host path. Provider-backed execution
stays estimate-first, explicitly approved, and budget-governed.

Architecture, providers, ledgers, memory, and agent protocols are supporting
capabilities. They advance only when they improve report quality, execution
choice, safety, reliability, or maintainability without creating a second
product.

## Current executable card

v1.39.54 hardens host-adapter and MCP status contracts (`#458`), qualifies
post-quantum TLS profiles and closes remaining auxiliary provider HTTP/TLS
bypasses (`#452`), exposes keyless `prep_company` and chunked bundle resources
over MCP and A2A (`#408`), adds host completion manifests and
`primr render --manifest/--json`, adds GLEIF corporate structure and multi-year
SEC XBRL financial ratios, advances `#287`/`#301`/`#302` zero-spend
foundations, burns down all 15 grandfathered Ruff `C901` complexity
exemptions across `src/primr/`, enables global `disallow_untyped_defs = True`
and `disallow_incomplete_defs = True` across all 545 modules with zero
`ignore_errors` modules, and refreshes compatible dependencies (`cryptography
51.0.1`, `ruff 0.17.8`, deferred `#432` major bumps except held `pymupdf<2`) and
container lock exports. That patch does not finish the Overview read.
v1.39.53 migrates documentation builds from Material for MkDocs to Zensical
(#421), wires typed search outcomes into gap deepening and cross-validation
(#407), clarifies the MCP/A2A no-key doctor warning to name CLI `primr prep`
and `primr recon` (#408), documents optional `PRIMR_SEC_CONTACT` (#406),
refreshes `.env.example`, sets `asyncio_default_fixture_loop_scope = "function"`,
updates 63 compatible minor/patch Python dependencies (`mcp 2.4.1`, `a2a-sdk
1.4.1`, `openai 3.76.1`, `recon-tool 2.33.0`, `httpx 0.29.0`, `filelock
4.7.0`, `lxml 6.2.1`; `pymupdf 2.x` tracked in #432), and allows
`primr --analyze-report` to run without API keys (#434). That patch does not
finish the Overview read.
v1.39.52 executes the planned 2027-01-01 `DEFAULT_FLASH_MODEL` promotion from
`gemini-3.8-flash` to `gemini-4-hydrogen` (#410, moving the static xAI+Gemini
estimate to ~$1.14 / ~$1.33 with AI Strategy; reversible via `AI_FAST_MODEL` /
`PRIMR_GEMINI_UTILITY_MODEL` or reverting `DEFAULT_FLASH_MODEL`), accounts for
and opts out of paid Gemini 4 cache writes before 2027-01-12 (#411), demotes
Google Custom Search ahead of 2027-01-01 retirement and adds typed search
outcomes, `model_synthesis` labels, and doctor engine attribution (#407), adds
domain-anchored SEC XBRL disclosed figures (#406), adds frozen post-gap writer
replay and a written side-by-side read decision rule (#409), documents the
MCP/A2A keyless prep design (#408), moves Dependabot to daily on `uv 0.14.0`
with reviewed dependency bumps (#412; Pillow hold tracked in #414), fixes
one-arg dry-run prep hints (#399), replaces emoji status marks with ASCII
prefixes plus a hygiene test (#400), and hardens replay cost-cap and XBRL
validation. That patch does not finish the Overview read.
v1.39.51 records a body-free run pointer for companies the operator already
tracks, adds `primr memory clear`, lets skill packs take `--strategy-report`
and `--opportunity-links` with no extra model spend, and fills `--execs` from
first-party pages already in the run folder. Help and dry-run describe that
brief. That patch does not finish the Overview read.
v1.39.50 registers OpenAI `gpt-6.3-astra` with explicit prompt-cache opt-out,
refreshes December 2026 model lifecycles, `recon-tool 2.32.0`, and compatible
dependencies, aligns grounded-lite vendor refresh pricing and `--deep-research`
forwarding, adds offline `primr doctor` model lifecycle advisories and Deep
Research `Interaction.usage` extraction, hardens A2A IPv6 Host/Origin
allowlists, MCP skill-pack and strategy execution, concurrency locks,
SSRF/egress, prompt fencing, and symlink-safe atomic outputs, and hardens the
OpenSSF Scorecard workflow on `pueo-labs/primr`. That patch does not finish the
Overview read.
v1.39.49 completes the #332 Gemini 4 Hydrogen vs 3.8 Flash OpenRouter bake-off
and December 2026 OpenRouter flagship catalog refresh, runs unconditional
`canonicalize_final_markdown`, adds surgical JSON contradiction resolution,
fixes bold-prefix label/citation QA and Gemini/Anthropic usage accounting,
hardens skill-pack `--from-report` and pipe-table `script_safety`, fixes
host-boundary search filtering, circuit-breaker recovery, scraping 429
backoff/resume safety, and DOCX table/citation parsing, hardens SSRF/egress,
untrusted prompt fencing, filesystem safety, MCP/A2A/API authz, per-tenant
memory isolation, and A2A DNS-rebinding/rate-limit controls, and refreshes
`README.md` and linked operator guides. That patch does not finish the Overview
read.
v1.39.48 fixes half-open circuit breaker admission (#363), removes dead
diminishing-returns tracking from fast-mode cross-validation (#366), replaces
substring keyword matching in link scoring and model-eval decision utility with
whole-token/sequence matching (#367), switches context curation to BM25 plus
density-aware knapsack packing (#368), bounds scraping rate-limiter burst and
backoff jitter (#369), splits body vs bibliography citation coverage with
dangling-citation warnings (#362), uses Student-t quantiles with report count
and design effect in report-clustered Wilson bounds (#364), reports model-eval
calibration comparisons as an informational soft signal instead of hard
`FAIL_CALIBRATION` (#365), and displays Cohen's kappa alongside raw judge
agreement (#370). That patch does not finish the Overview read.
v1.39.47 fixes session spend double-counting, writing-stage routing,
per-request dry-run pricing (#361), failover route anchoring, quiet optional
context skips, keyless link-selection sibling caps, and adds YAML-rendered
Primr Zero host briefs with a resumable long-form drafting workflow synced
across all skill mirrors. That patch does not finish the Overview read.
v1.39.46 echoes the parsed company and URL in keyless dry-run hints, adds
titles and annotations to all 17 MCP tools, aligns repo `skills/` frontmatter
with the Agent Skills specification, adopts the shared `AGENTS.md` baseline
v1, and refreshes `scripts/eval/provider_bakeoff.py` to current catalog IDs.
That patch does not finish the Overview read.
v1.39.45 raises the `filelock` security floor to 4.3.0 and refreshes the
locked Python and container dependency sets. That patch does not finish the
Overview read.
v1.39.44 asks Ollama chats for a visible answer unless the caller sets
another reasoning effort. That patch does not finish the Overview read.
v1.39.43 registers GPT-6.2 Astra and Sol at the published standard rates
and records the GPT-5.6 Sol list rate after the 2026-11-21 promotion
guarantee. Defaults stay on their current models. That patch does not finish
the Overview read. v1.39.42 registers Gemini 4 Hydrogen and Neon at the published standard
rates and records the Gemini 4 Argon shutdown on 2026-12-15. Defaults stay
`gemini-3.8-flash` and `gemini-4-carbon`. That patch does not finish the
Overview read. v1.39.41 keeps doctor and the skill-pack MCP schema honest,
and the cost checks follow the Gemini 4 rate in effect since 2026-12-01. v1.39.40 refreshes the source and deployment
dependencies. Since v1.39.39, a completed research run with `--execs`
writes a leadership brief beside the report. When the run folder already
holds first-party leadership pages, the brief uses those local records. It
still does not search the web, call a model, or change the Strategic Overview.
The leadership comparison remains later. v1.40 still waits on the side-by-side read. v1.39.38 repeats a role
plan's recorded opportunity links and refusals on the skill-pack report. A
recorded skill is marked included or not included, and a refusal is not
written into a skill body. v1.39.37 names the smallest useful intervention
on the AI Strategy card, and a skill-pack role plan can record an explicit
link or an explicit refusal. A job ad, a DNS or recon signal, or another weak
basis does not become a skill.
v1.39.36 keeps doctor, cancellation, and queue accept honest, updates the
optional Anthropic, A2A, and Google GenAI SDKs, and adds an opt-in leadership
brief from sources already in hand. That brief does not search the web or
change the Strategic Overview.
v1.39.35 raises the soupsieve and dnspython floors, installs CPython 3.15.2
in CI, and makes new requests use current model ids. The Strategic Overview
writing steps on this line are included.
v1.39.34 ordered the
roadmap around Primr's outputs: Overview depth, the strategy library, skill
packs, and Primr Zero parity. Model defaults and prices were rechecked
against every provider on 2026-10-29 with no catalog change. Longer Strategic Overview sections move
the default full run from $1.24 to about $1.26 ($1.08 without the AI Strategy).
Catalogs were rechecked on 2026-11-02. No newer generally available flagship
and no price change. Scheduled Gemini steps are unchanged.
A later owner decision, recorded 2026-11-14 and rechecked for Gemini 2.5 on
2026-11-16, moves the Pro default from Gemini 4 Argon to `gemini-4-carbon`
at the same $2/$10 rate through 2026-11-30 and $4/$20 from 2026-12-01.
Argon stays registered. Every xAI tier, including writing, uses `grok-4.7`.
Direct `gemini-2.5-pro` and `gemini-2.5-flash` shut down on 2026-12-01.
v1.39.33 states plainly that Primr's reports mix
cited facts with reasoned strategy and that Primr is not only a fact checker.
v1.39.32 refocuses v1.40 on making the
Strategic Overview, AI Strategy, and skill pack better, checked by side by
side reads instead of human fact adjudication. In v1.39.31, every default route uses the current
provider flagship (Grok 4.7, Gemini 3.8 Flash and 4 Argon, Gemini 3.5
Flash-Lite, GPT-6 Luna and 6.1 Terra, Claude Haiku and Sonnet 5.5) by owner
decision rather than a measured promotion, and estimates disclose scheduled
price changes. In v1.39.30 the evaluator harness adds an
`authority_without_support` variant, so v1.40 judges are also tested on
whether a trust cue substitutes for support. In v1.39.29, `AGENTS.md` is the single agent guide and
`CLAUDE.md` imports it; the operator guide is `clients/primr-operator.md`.
In v1.39.28, Word reports open with the title and
Executive Summary; recorded collection counts move to one closing note, and
writer section envelopes are parsed at the section boundary instead of leaking
as prose. Ambiguous envelopes withhold the polished DOCX. v1.39.27 makes
`primr doctor` warn when OpenAI's
free model list reports a shutdown date the registry does not record; the
check is report-only. v1.39.26 adds the library-only evaluator
validation harness described below and takes reviewed dependency updates; no
judge has been measured with it and it arms no gate. v1.39.25 raises the transitive filelock,
virtualenv, and dnspython security floors, routes OpenAI-only reasoning to
GPT-5.6 Terra after the o4-mini shutdown, and replaces retired OpenAI and xAI
image models. It does not advance the report-quality gate. v1.39.24 refreshes
current provider catalogs and standard/cache prices, fixes prompt-tier accounting and gateway ceilings, and
retains evaluated report defaults. It binds judge comparisons to the original
claims, verdicts, and source captures, rejects incomplete local judge plans, and
excludes failed or changed artifacts from agreement counts. It retains bounded
ingestion, native PDF containment, explicit browser sandbox defaults, and the
patched telemetry/environment dependency floors. It retains provider-specific
model retirement checks, explicit spend gates, the MCP session-resource security
floor, maintained Python 3.11-3.15 support, and the updated direct Gemini catalog.
Keyless startup, diagnostics, streams, collection signatures, and Word evidence
labels now follow the interface rules. Research stages have typed ownership
boundaries and an acyclic first-party import graph. Dependency proposals remain
reviewed and maintainer-authored. These maintenance changes do not advance the
report-quality or backend-promotion gate. The additional security review confines
agent artifact reuse by current-job ownership, bounds HTTP body expansion,
protects Windows scrape paths, and repairs QA and cloud-runner integration.

### v1.40.0 candidate: Strategic Overview depth and quality

**Objective:** make the Strategic Overview the best consultant-prep document
Primr can produce: a long-form report with clear sections, typically 50 or more
pages, written the way a large consulting firm would prepare to understand a
company, guide it, and hit the ground running. It serves any role, not only a
CIO. It is not a financial analyst's report and not a fact lookup.

**Why this is next:** the Overview is the primary product and the foundation
every strategy document and skill pack builds on. Reviews of real reports found
genuine insight held back by fixable prompt rules.

**What good looks like:**

- A clear governing view of the company that the whole report develops.
- Every section earns its place and adds depth. When a theme recurs, later
  sections add a new angle, evidence, consequence, or question instead of
  restating it. Repetition is fixed by deepening sections, never by cutting
  length or dropping sections.
- Specific to this company: its names, numbers, mechanisms, and tensions, not
  consultant boilerplate that would fit any firm. Real financial and operating
  anchors where the company or its filings disclose them.
- Facts cited where sources exist, following good company-research practice;
  strategic reasoning written with confidence, without a hedge on every
  sentence.

**How changes are checked:** read before and after reports for the same
companies side by side, blind to which is which, and keep the change when it
reads better without losing depth or length. Model judges may help as a second
opinion, not a verdict. Hard floors stay automated and blocking: valid
citations, valid Markdown and Word artifacts, and spend and egress limits. Any
paid run needs a fresh estimate, explicit approval, and a cost cap.

**Explicitly outside this card:** shortening the report, provider promotion,
unapproved paid runs, a deterministic prose-quality gate, and a new public
command whose purpose is the Overview read. v1.39.51 already added
`primr memory clear`, skill-pack `--strategy-report` / `--opportunity-links`,
and local `--execs` extraction. Those do not finish step 5.

**Implementation status (2026-11-16):** steps 1 to 4 below shipped in v1.39.35
for the standard writer, the fast-mode system prompt, and the deep-research
overview prompts (higher section floors, build-don't-restate, disclosed
financial anchors, load-bearing labels, no stray scaffolding, and one
analytical voice). The composed overview selects its own persona, and the
section briefs use that same voice. Strategy prompts are unchanged. A
follow-through on 2026-11-03 stops the composed overview, the fast trust
polish, and the company-brief example from replacing a disclosed or reported
figure with a wide band. v1.40 still waits on step 5, which compares outputs
side by side. That comparison needs an approved, capped paid run because the
Standard writer is provider-backed. Frozen evidence can avoid a new
collection, and it does not make the rewrite free.

The intervention distinction in the AI Strategy card, the v1.39.38 pack
report that repeats a recorded link or refusal, and the v1.39.39 leadership
brief are later lane work. They do not finish step 5, and v1.40 still waits
on the side-by-side read.

**Next, in order (2026-10-29):**

1. Fix the prompt rules that cause restatement across sections: give each
   section ownership of the ideas it should develop and let same-part sections
   see the frameworks they build on, while keeping word floors and section
   count.
2. Anchor financial and operating sections on disclosed figures where they
   exist, with ranges only for true estimates.
3. Replace blanket per-claim hedging with confident analysis; keep citations
   and labels where they add value.
4. Remove leftover scaffolding in rendered text (stray labels, duplicated
   validation lines).
5. Compare before and after on the same companies, using frozen evidence where
   possible. Frozen evidence skips a new collection. The rewrite still needs
   an approved, capped paid run.

## Follow-through after v1.40

1. **Then the strategy library, skill packs, and Primr Zero parity** (v1.41 to
   v1.43), each checked by side by side reads. The AI Strategy card now asks
   for the smallest useful intervention. A job ad, a DNS signal, or a public
   complaint stays too weak to justify a skill or an agent. The role plan can
   now store an explicit link or an explicit refusal, and the pack report
   repeats that record without writing it into a skill body. Pack authoring
   still does not turn a weak signal into a skill. The paid side-by-side read
   remains later work on this lane.
2. **Then compare backends.** Use frozen evidence and output contracts, record
   quality, reliability, latency, and measured cost, and make an explicit
   promotion decision. Preserve preview status when evidence is inconclusive.

Maintenance that may ship as patch releases meanwhile: client-facing report
polish found in real output, a model-currency recheck against the provider
catalogs before each release, and reviewed dependency updates.

Read-only UTCP discovery for cloud job status is not planned. No named
consumer is blocked on a UTCP manual. `GET /status/{job_id}` and the MCP job
check already return the owner-checked status envelope. A UTCP runtime would
be a new dependency, so it stays out of the package.

The [evaluation plan](design/eval-plan.md) owns measurement design. These steps
do not authorize paid runs or create another active release card.

## Parallel readiness lanes

These lanes may produce independently safe patch releases, but they do not
reorder the current executable card or bypass their promotion evidence.

### OpenRouter preview

The optional paid route is wired through CLI, MCP, A2A, supervised workers,
estimation, request-level price ceilings, privacy controls, exact-cost capture,
and runtime budget accounting. v1.39.13 makes dry-run budget decisions explicit:
`--budget 10` reports a $10 per-run ceiling, whether the estimate fits, and
whether launch is executable. A smaller ceiling reports launch as blocked.

Remaining promotion gate:

1. Keep hermetic routing, accounting, and budget regressions green.
2. Run representative report-quality and estimate-versus-actual comparisons
   only after an exact estimate, explicit approval, and a cost cap.
3. Retain preview status unless quality, reliability, and accounting evidence
   support promotion. A configured key or successful one-off run is not enough.

The Primr ceiling is per run. An OpenRouter account or key spending limit is a
separate defense-in-depth control and does not replace Primr approval.

### Maintained Python support

The maintenance lane covers Python 3.11 through 3.15, with newest stable 3.15
for development, release tooling, containers, and primary platform checks.
Native dependencies must install across the claimed matrix. Browser sync
runtime checks retain a fail-closed boundary for unverified greenlet builds;
3.15 needs greenlet 3.5.6 or newer. The isolated native fuzz engine remains on
its hash-pinned CPython 3.13 wheel, with its own audit. These runtime changes do
not promote a provider or report-quality gate.

### Documentation integrity

The explicit `primr draft --local BUNDLE` path produces an unvalidated draft
from frozen prep text using an installed model. Keep runtime isolation, source
excerpt review, transactional MD/DOCX artifacts, and truthful coverage in the
free regression gate. Local draft and self-comparison eval rows remain
review-only; full-report or backend promotion still depends on the quality
instruments and independent comparisons above.

Every user-facing patch updates the smallest appropriate surface:

- Keep the root README as the front door.
- Put operator procedures in task guides.
- Keep only the current executable card here.
- Keep dependency order and long-range gates in the roadmap.
- Move completed implementation detail to the changelog.
- Update examples whenever the CLI or machine-readable contract changes.

### Protocol and plugin currency

Track specification revisions, SDK releases, and host-client acceptance
separately. Current MCP core compatibility does not imply Tasks, OAuth
discovery, or every client extension. Agent Plugins schema validity does not
prove executable availability, writable state, host authorization, or runtime
support. Use the [compatibility review](ROADMAP_REVIEW.md) as a dated evidence
snapshot, then recheck primary sources when upgrading. Keep transport and
installed-layout regressions in the normal free release gate.

## Version gates after v1.39.54

Later bands advance in dependency order. A version is cut when its exit criteria
hold, not because a date or effort estimate was written down.

| Candidate | Capability gate | Depends on |
|-----------|-----------------|------------|
| **v1.40** | Strategic Overview visibly deeper and better (50+ pages, every section adding depth), confirmed by side by side reads | Stable report contract |
| **v1.41** | Strategy library complete and role-agnostic, AI Strategy first, 30+ pages per document | v1.40 writing improvements |
| **v1.42** | Skill packs tied to the company's roles and strategy | v1.41 strategy library |
| **v1.43** | Primr Zero reaches the same artifact quality with no Primr API spend | v1.40 to v1.42 artifact contracts |
| **v1.44** | Measured host-versus-cloud promotion decision and honest single-provider full-report execution | v1.43 parity reads |
| **v1.45** | Durable agent job lifecycle and remaining MCP/A2A control-plane parity | Stable provider execution and existing authorization contract |
| **v1.46+** | Governed run history, retention/deletion/export, progressive artifacts, and further cost levers | v1.45 consumption boundaries |
| **v2.0** | Measured analyst quality, backend freedom, and safe delegation hold together | Completion of the required 1.x pillars |
| **v2.x** | Strategy Delta and measured repeat-engagement continuity | Proven report lift without weaker freshness, privacy, uncertainty, or cost |
| **v3.0** | VLM-first extraction, vertical compounding, and stable post-artifact handoff | Mature 2.x evidence and contracts |

## Release and version update protocol

Use this order for every release. It keeps planned versions distinct from
published versions and prevents package, docs, tag, and registry drift.

1. **Name the candidate.** Put one candidate version and one executable card in
   this file. Keep `ROADMAP.md` Current State on the latest published version.
2. **Implement atomically.** Record user-facing changes under Changelog
   `[Unreleased]`. Do not pre-claim completion in the roadmap.
3. **Prove the exit criteria.** Run focused regressions first, then the complete
   release gate. Record paid measurements only when separately approved.
4. **Choose the final semantic version.** Use a patch for compatible fixes and
   polish, a minor for a compatible capability, and a major only for the stated
   product-contract gate.
5. **Synchronize version surfaces in one release change.** Update
   `pyproject.toml`, `src/primr/__init__.py`, `uv.lock`, `CITATION.cff`, plugin
   manifests, the OpenClaw image default, roadmap Current State and release
   ledger, the docs index currency line, and the dated changelog heading.
6. **Advance this queue.** Mark the released baseline and name the next
   candidate card before merging the release change.
7. **Merge through a green pull request.** Delete the feature branch and verify
   the exact merge commit through the independent `main` workflows.
8. **Publish from the green commit.** Tag that exact commit, let trusted
   publishing create GitHub and PyPI artifacts, and verify their hashes.
9. **Verify the installed product.** Upgrade the supported local launcher,
   confirm `primr --version`, and run a nonbillable smoke check.

If any publication or verification step fails, do not advance Current State or
the next executable card. Correct the release record before starting new work.

## Explicitly not next

- Another README expansion or competing roadmap summary.
- A provider promotion based on connectivity alone.
- A deterministic prose-quality gate or a lone LLM judge.
- Shortening a report or dropping sections to remove repetition.
- A claim-aware rewrite before the representative ledger evaluation.
- Memory before retention, deletion, provenance, and freshness rules.
- A generic orchestration framework, daemon, SaaS surface, or new runtime
  without a measured product bottleneck.

## Standing validation policy

Use free local validation first. Deterministic checks guard spend, egress,
filesystem writes, schemas, citation resolution, version integrity, and other
prose-invariant structure. Content quality is judged by reading whole
outputs side by side, blind where practical; model judges are a second
opinion, not a gate. Every paid evaluation or
run requires an exact estimate, explicit approval, and a cost cap.
