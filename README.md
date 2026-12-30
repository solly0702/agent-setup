# agent-setup

Single-source compiler ([`setup-agents.py`](setup-agents.py), Python 3.9.9 stdlib-only) that renders shared agent definitions, rules, skills, and model assignments into OpenCode, Claude Code, Codex CLI, and Antigravity CLI configs.

## Overview & Quick Start

`agent-setup` keeps role prompts, routing rules, skill bindings, and model tiers in one repository rather than duplicating them across four tools. Compiling writes managed agent, rule, and skill files atomically while preserving personal content outside managed `AGENTS.md` blocks and leaving global harness settings (`opencode.json`, `config.toml`, `settings.json`) untouched.

| Command | Purpose |
| --- | --- |
| `./setup-agents.py` | Compile and install into all four harnesses under `$HOME`. |
| `./setup-agents.py --dry-run` | Preview planned writes without touching disk. |
| `./setup-agents.py --check` | Read-only drift audit; exits `0` when in sync, `2` on drift, missing, stale, or colliding files. |
| `./setup-agents.py --diff` | Read-only drift audit with unified diffs; exits `2` on drift. |
| `./setup-agents.py --targets opencode,claude` | Limit output to selected targets (`opencode`, `claude`, `codex`, `antigravity` or alias `agy`). |
| `./setup-agents.py --prune` | Remove previously managed agents, rules, or skills no longer present in sources. |
| `./setup-agents.py --prune-unmanaged` | Also remove unmanaged extras in target directories for a 1-to-1 mirror (implies `--prune`; keeps dot-entries in skill dirs). |
| `./setup-agents.py --watch` | Watch sources and re-sync automatically on changes. |
| `./setup-agents.py --audit-permissions` | Print cross-harness permission enforcement gaps to `stderr`. |
| `./setup-agents.py --strict-permissions` | Fail closed (exit `1`) before writing if cross-harness permission gaps exist. |
| `./setup-agents.py --skills-index` | Regenerate `SKILLS-INDEX.md` only and exit (add `--profile <name>` for a profile overlay). |
| `./setup-agents.py --profile <name> --prune` | Apply a named `profile:` overlay (`terraform`, `gcp`, `golang`) over baseline `agents:`, or pass `--profile default` to restore baseline. |
| `./setup-agents.py --home /tmp/test-home` | Redirect all writes into an isolated directory without touching `$HOME`. |

Combine `--home /tmp/test-home` with `--dry-run` or `--check` when testing changes. Additional flags include `--force` (overwrite colliding unmanaged files), `--no-agents`, `--no-rules`, `--no-skills`, `--models`, `--skills-config`, `--skills-index-file`, and `--agy-model-mode`.

### Repository Layout

| Path | Description |
| --- | --- |
| [`agent-sources/`](agent-sources/) | Global agent role prompts, modes, and permission matrices (protected). |
| [`rule-sources/`](rule-sources/) | Global behavioral and routing rules compiled per harness (protected). |
| [`skills/`](skills/) | Git-cloned external skill repositories (gitignored) plus tracked [`skills/skills-index/`](skills/skills-index/) (protected). |
| [`AGENTS.md`](AGENTS.md) | Concise repository instructions, harness setup, governance, and verification commands. |
| [`CORE-SKILLS.md`](CORE-SKILLS.md) | Core skills per agent, 0–5 subagent cap, cross-harness loading, and work-area recommendations. |
| `SKILLS-INDEX.md` | Generated skill catalog (gitignored; refresh with `./setup-agents.py --skills-index`). |
| [`setup-agents.py`](setup-agents.py) | Single-source Python compiler (protected). |
| [`skills.yaml`](skills.yaml) | Agent-editable skill enablement, `agents:`/`profile:` bindings, targets, ignore filters, and `include_paths`. |
| [`models.yaml`](models.yaml) | Per-harness model and reasoning-effort assignments (protected). |
| `agy-default.zsh` | Generated Antigravity CLI shell wrapper (gitignored). |

## Current Architecture

### Compiler & Multi-Harness Pipeline

Inputs live in [`agent-sources/`](agent-sources/), [`rule-sources/`](rule-sources/), [`skills/`](skills/), [`models.yaml`](models.yaml), and [`skills.yaml`](skills.yaml). [`setup-agents.py`](setup-agents.py) validates inputs upfront (including Antigravity's 24,000-byte rule limit), scopes rules per harness (`agent-routing` and `orchestrator-workflow` first, then alphabetical; primary-agent scoping for OpenCode and Antigravity), and swaps files atomically via sibling temp files and `os.replace`.

```mermaid
flowchart LR
  subgraph sources["Tracked Sources"]
    S1["agent-sources/*.md"]
    S2["rule-sources/*.md"]
    S3["models.yaml"]
    S4["skills.yaml"]
    S5["skills/**/SKILL.md"]
  end

  subgraph compiler["Compiler"]
    C["`setup-agents.py
(preflight validation,
rule scoping, atomic writes)`"]
  end

  subgraph outputs["Installed Harness Configs (under --home)"]
    O1["`OpenCode
~/.config/opencode/agents/
~/.config/opencode/AGENTS.md`"]
    O2["`Claude Code
~/.claude/agents/
~/.claude/rules/ & skills/`"]
    O3["`Codex CLI
~/.codex/agents/ (TOML)
~/.codex/AGENTS.md`"]
    O4["`Antigravity CLI
~/.gemini/config/agents/
~/.gemini/config/rules/`"]
    O5["`Shared Skills
~/.agents/skills/`"]
  end

  subgraph generated["Generated Artifacts (repo root when --home is $HOME)"]
    G1["`SKILLS-INDEX.md
agy-default.zsh`"]
  end

  S1 --> C
  S2 --> C
  S3 --> C
  S4 --> C
  S5 --> C
  C --> O1
  C --> O2
  C --> O3
  C --> O4
  C --> O5
  C --> G1
```

Global settings files (`opencode.json`, `config.toml`, `settings.json`) are intentionally outside this pipeline. OpenCode and Codex `AGENTS.md` files are updated only inside a managed comment block.

### 5-Agent Hub-and-Spoke Topology & Permission Boundaries

Built-in harness agents (`general`, `explore`, `build`, `plan`) are banned. Only `orchestrator` spawns subagents; spokes cannot message each other or spawn nested agents.

```mermaid
flowchart TD
  U["User"] <--> O["`orchestrator (Primary Hub)
Plans, routes, validates,
user-approved git commit/PR
No file edits`"]

  subgraph readonly["Read-Only Spokes"]
    E["`explorer
Local discovery + consented web
Hybrid Evidence Manifest (inline)
No edit, shell, or subagent`"]
    A["`advisor
Evidence-only review (no web)
4 passes: architecture, feasibility,
adversary, diff
No edit, shell, or subagent`"]
  end

  subgraph exec["Execution Spokes (Stage-Only)"]
    IS["`implementer-simple
Simple tier (1-2 files)
Anchored Edit Specs (or strict
Replace/With on local/*) + tests
No commit/PR/protected files`"]
    IC["`implementer-complex
Medium/Complex + scoped:/escalated:
Multi-file edits + scoped test-fix
No commit/PR/protected files`"]
  end

  O <--> E
  O <--> A
  O <--> IS
  O <--> IC
```

Key enforcement boundaries:
- **`orchestrator`**: `edit: *` denied; shell runs with `ask`, denying destructive git/rm commands, `--no-verify`, `git config --list`, and raw `git remote` URLs.
- **`explorer` & `advisor`**: both deny `edit`, `shell`, and `subagent`. `advisor` also denies `webfetch` and `websearch`, returning only `GO`, `GO WITH CONDITIONS`, `NO-GO`, or `Advisor needs evidence:`.
- **`implementer-simple` & `implementer-complex`**: both deny `subagent`, `webfetch`, `websearch`, edits to `.git`, git config, protected `agent-setup` sources/generated outputs, and installed harness directories, plus shell commit/push/`gh`/destructive git commands and `rm -rf`.

### Tiered Workflow, Outer/Inner Loops & Escalation

Every request is classified as `Simple`, `Medium`, or `Complex` before execution. Classification only moves up mid-task: any advisor trigger forces at least `Medium`, and auth, authz, tokens, credentials, secrets, permissions, destructive actions, or data/schema migrations force `Complex` regardless of file count (see [`rule-sources/orchestrator-workflow.md`](rule-sources/orchestrator-workflow.md)).

```mermaid
flowchart TD
  REQ["User Request"] --> CLS{"`orchestrator classifies tier
(up-only escalation;
auth/secrets/migration = Complex;
advisor trigger >= Medium)`"}

  CLS -->|"Simple (1-2 files)"| EXM["`simple:/workspace: exemption
Pre-read + ref check (code/config)
+ 1-line user confirm`"]
  EXM --> IS["`implementer-simple
(Anchored Edit Specs, or strict
Replace/With on local/*, + tests)`"]
  IS -->|"`Hidden complexity / mismatch
(escalated: or explorer)`"| IC

  CLS -->|"Medium (<=5 files, scoped:)"| PLAN_M["User plan approval"]
  CLS -->|"Medium (open-ended)"| EXP_M["`explorer
(Hybrid Evidence Manifest)`"]
  EXP_M --> ADV_M["Optional single advisor pass"]
  ADV_M --> PLAN_M
  PLAN_M --> IC["`implementer-complex
(multi-file edits + test-fix loop)`"]

  CLS -->|"Complex"| EXP_C["`explorer
(Hybrid Evidence Manifest)`"]
  EXP_C --> ADV_P["`Parallel advisor passes
(architecture + feasibility)`"]
  ADV_P --> ADV_X{"`Conditions, NO-GO,
evidence gap, or high-risk?`"}
  ADV_X -->|"Yes"| ADV_ADV["`Fresh advisor adversary pass
(max 1 outer-loop gap re-run)`"]
  ADV_X -->|"No"| PLAN_C["User plan approval"]
  ADV_ADV -->|"Resolved"| PLAN_C
  ADV_ADV -->|"Still blocked"| STOP["Stop and report to user"]
  PLAN_C --> IC
  IC --> INNER{"Check failed?"}
  INNER -->|"`Yes (<= 2 retries per
distinct failure)`"| IC
  INNER -->|"Cap hit / repeated error"| DIG["`Failure digest -> orchestrator triage
(<= 3 post-implement dispatches;
Complex diff pass excluded)`"]
  DIG --> IC
  DIG -->|"Unresolved"| STOP
  INNER -->|"Pass (Complex)"| ADV_D["`Mandatory post-code
advisor diff pass`"]
  INNER -->|"Pass (Medium)"| VAL["orchestrator independent validation"]

  IS -->|"Simple done"| VAL
  ADV_D --> VAL
  VAL --> GATE["Separate Commit / PR approval gate"]
```

### Agent Roles, Exemptions & Budget Caps

| Agent | Mode | Scope | Write / Shell Access |
| --- | --- | --- | --- |
| `orchestrator` | Primary | Plan, classify, route, validate, run approved git commit/push/PR | No file edits; shell `ask` with destructive denies |
| `explorer` | Subagent | Local code discovery and consented public-web lookups; returns inline Hybrid Evidence Manifest | Read-only (no edits, shell, or spawning) |
| `advisor` | Subagent | Evidence-based `architecture`, `feasibility`, `diff`, and fresh `adversary` passes | Read-only, no web (no edits, shell, or spawning) |
| `implementer-simple` | Subagent | Simple tier (1–2 files), Anchored Edit Specs (or strict `Replace`/`With` on `local/*`), named tests | Stage-only edits; no commit/PR/protected files |
| `implementer-complex` | Subagent | Medium/Complex tasks, `scoped:`/`escalated:` paths, multi-file edits, scoped test-fix loops | Stage-only edits; no commit/PR/protected files |

Exemptions in [`rule-sources/git-and-exemptions.md`](rule-sources/git-and-exemptions.md) let the orchestrator bypass `explorer` when verified:
- **`simple: <reason>`**: 1–2 files, exact scope, low risk, orchestrator pre-reads files, runs one bounded read-only reference check for code/config edits (skipping docs, comments, or typos) to route wider coupling to `Medium` upfront, gets 1-line user confirmation, and passes Anchored Edit Specs (or exact unique `Replace`/`With` blocks when `## Local strict search-and-replace` is injected or ambiguity warrants it) to `implementer-simple`.
- **`scoped: <reason>`**: bounded `Medium`-tier fast-path directly to `implementer-complex` when all 5 guardrails hold: exact named list (<=5 files in 1–2 modules) verified by bounded read-only ref check, zero advisor/`Complex` triggers and zero web lookups, orchestrator-stamped `HEAD` + tree status, user plan approval before the first Git write, and stop-before-edit claim verification by `implementer-complex`.
- **`escalated: <reason>`**: promotion from `implementer-simple` to `implementer-complex` after hidden complexity or a bounded test failure surfaces, when the escalation packet (compact redacted failure digest, surfaced files/symbols, working-tree state) plus orchestrator-verified reads already bound all affected files and callers (with updated user scope approval if new files are added).
- **`workspace: <reason>`**: every file sits outside all Git repositories with exact scope; simple edits use Anchored Edit Specs (or strict `Replace`/`With` blocks when `## Local strict search-and-replace` is injected or ambiguity warrants it); Git safeguards are skipped, verification still applies.
- **`refresh: <repo path>`**: read-only reference refresh of one named repository where project rules define one; no edits or branch changes.

Budget caps prevent runaway loops:
- **Post-implement dispatch cap**: at most 3 further dispatches after the first implement (spawns and resumes both count). On `Complex` tasks, the single mandatory post-code `advisor` diff review is excluded from this cap.
- **Per-check retry cap**: at most 2 repair-and-retest cycles per distinct failing check (`command` plus first error line) across the entire task, stopping early if the identical failure repeats without a materially different strategy.
- **Outer-loop gap cap**: on `NO-GO` or `Advisor needs evidence:`, at most 1 targeted `explorer` lookup plus 1 `advisor` re-run before escalating to the user.

## Architecture Trade-offs: 5-Agent Hub-and-Spoke vs. Alternatives

| Dimension | Single Agent | Orchestrator + Executor (2-Agent) | Current 5-Agent Hub-and-Spoke |
| --- | --- | --- | --- |
| **Blast radius & permissions** | High: one agent reads, edits, runs shell, and commits. | Medium: planner avoids edits, executor still handles discovery, edits, and tests. | Low: read-only spokes, stage-only implementers, edit-less hub, explicit commit/PR gate. |
| **Context hygiene** | Low: search dumps, logs, and diffs crowd one window. | Medium: planning is separated, executor accumulates search + edit + test noise. | High: `explorer` returns bounded inline evidence; `advisor` reads evidence only; fresh `adversary` avoids anchoring. |
| **Model cost efficiency** | Poor for mixed work: top model handles grep and boilerplate edits. | Moderate: planner on high tier, executor carries both trivial and hard edits on one tier. | High on cloud tiers: low/`local/*` for discovery and trivial edits, strong coder for complex work, `xhigh` only for review passes. |
| **Latency & coordination overhead** | Lowest: zero handoffs or serialization. | Low–medium: one handoff per edit cycle. | Highest: inline evidence serialization, approval gates, and sequential runs when `local/*` models are configured. |
| **Independent review** | None: same context grades its own plan and diff. | Partial: planner can inspect diffs, still shares task framing with plan creation. | Strongest: isolated `advisor` passes and fresh-session `adversary` review check evidence without sunk-cost bias. |
| **Setup & maintenance burden** | Minimal: one prompt file per tool. | Low: two roles, simple routing rules. | High: 5 prompts, routing/workflow rules, cross-harness permission compilation, drift audits. |
| **Best-fit workload** | Solo spikes, throwaway scripts, fast interactive prototyping. | Small-to-medium repos where speed matters more than hard separation. | Multi-harness workflows, sensitive/high-risk changes, repositories needing repeatable safety gates. |

### vs. Single Agent

- **Pros:**
  - Enforces least-privilege denies instead of relying on prompt discipline alone (no accidental commit, push, protected-file edit, or destructive git command during exploration or debugging).
  - Keeps primary context cleaner by pushing raw discovery and failed test-loop noise into subagents.
  - Routes cheap lookups and 1–2 file edits off the top-tier reasoning model.
  - Adds independent evidence-only review (`advisor`) and separate plan vs. commit/PR approvals on risky changes.
- **Cons:**
  - Keeps bounded hub-and-spoke handoff latency and coordination overhead: Hybrid Evidence Manifests, Anchored Edit Specs, and compact failure digests avoid full source re-serialization, but summaries, version stamps, approval gates, and escalations still route through `orchestrator`.
  - When `implementer-simple` runs on a `local/*` backend, `## Local strict search-and-replace` still requires exact unique `Replace`/`With` blocks, adding friction on small edits that a single agent could apply in one turn.
  - Early `partial`/`blocked` stops and budget caps trade uninterrupted momentum for predictable failure handling.
  - Compiling prompts, rules, and permissions across four harnesses requires ongoing maintenance via [`setup-agents.py`](setup-agents.py).

### vs. Orchestrator + Executor (2-Agent)

- **Pros:**
  - Separates read-only discovery (`explorer`) from file mutation (`implementer-*`), eliminating accidental edits during investigation.
  - Splits trivial edits (`implementer-simple`) from multi-file/debugging work (`implementer-complex`) so simple tasks do not pay for heavy coding models or broad discretion.
  - Inserts an independent `advisor` with no web access, no edits, and a fresh-session `adversary` pass instead of asking the planner to critique its own design.
  - Bounds recovery loops explicitly with failure digests, up-only tier promotion, and a fixed dispatch budget.
- **Cons:**
  - Requires more routing rules (`Simple`/`Medium`/`Complex`, exemptions, escalation triggers) to keep the orchestrator from misclassifying work.
  - Serializes even more under `local/*` model backends, where `## Local runtime concurrency` forces sequential execution of `explorer` and `implementer-simple`.
  - Still adds a promotion hop when a `Simple` task uncovers unexpected coupling despite the pre-flight reference check, even though `escalated:` avoids an extra `explorer` pass when surfaced files are bounded.
  - Increases per-harness permission parity risk, requiring `--audit-permissions` or `--strict-permissions` to catch enforcement gaps.

### When Each Architecture Wins

- **Single Agent** wins for exploratory prototyping, throwaway scripts, and one-off edits where speed beats safety boundaries.
- **Orchestrator + Executor** wins for small trusted repositories with uniform task complexity and low tolerance for routing overhead.
- **5-Agent Hub-and-Spoke** wins when you run multiple harnesses, touch auth/secrets/migrations/shared infrastructure, want tiered model spend (including local backends), and value bounded retries plus independent review over raw turn speed.

## Configuration, Governance & Verification

### Model Tiering

All per-harness model assignments live in [`models.yaml`](models.yaml) using `[provider/]<model>[#<effort>]`. Consult that file directly for current model IDs rather than duplicating them here. Role-to-tier intent stays consistent across harnesses:

- **`orchestrator`**: high-tier reasoning model at `high` effort for planning, classification, and validation.
- **`explorer` & `implementer-simple`**: fast low-tier cloud model or `local/*` backend for bounded discovery and exact 1–2 file edits.
- **`implementer-complex`**: strong coding model at `high` effort for multi-file edits and scoped test-fix loops.
- **`advisor`**: highest-tier reasoning model at `xhigh` effort for architecture, feasibility, adversary, and post-code diff passes.

Three harness-specific behaviors are injected automatically by [`setup-agents.py`](setup-agents.py):
- **`local/*` concurrency guard**: whenever any subagent in a harness uses provider `local`, the compiler injects a `## Local runtime concurrency` section into that harness's primary agent requiring sequential execution instead of parallel local calls.
- **`local/*` strict search-and-replace guard**: whenever `implementer-simple` in a harness uses provider `local`, the compiler injects a `## Local strict search-and-replace` section into both that harness's primary agent (`orchestrator`) and `implementer-simple`, requiring exact unique `Replace`/`With` blocks instead of Anchored Edit Specs (and disallowing pre-edit anchor retries on `implementer-simple`).
- **Antigravity `--agy-model-mode`**: defaults to `tier`. Because frontmatter `model:` on Antigravity subagents only accepts coarse tiers (`pro`/`flash`) and overrides `invoke_subagent`'s `Model:` argument, `tier` mode omits `model:` on subagents and emits a `## Antigravity subagent models` table inside `orchestrator` so each spawn selects the configured model and effort variant. Use `display` or `raw` only when you want rendered model strings written into subagent frontmatter.

### Skill Management

Each subdirectory under [`skills/`](skills/) is a git-cloned skill repository (gitignored except tracked [`skills/skills-index/`](skills/skills-index/)), governed by [`skills.yaml`](skills.yaml). Because `default_enabled: false`, unused catalog skills add zero prompt cost. Run `./setup-agents.py --skills-index` to regenerate `SKILLS-INDEX.md` as the TL;DR catalog of discovered skills (pass `--profile <name>` to inspect a profile overlay).

- **Per-agent guide & recommendations**: see [`CORE-SKILLS.md`](CORE-SKILLS.md) for permission-based core skills per agent, the 0–5 Claude Code subagent preload guideline, cross-harness loading behavior, and work-area packs (`terraform`, `gcp`, `golang`, backend/DB, frontend/QA, docs/review).
- **Per-agent bindings (`agents:`) & profiles (`profile:`)**: baseline `agents:` binds planning/review skills to `orchestrator`, coding/debugging skills to `implementer-complex`, and design/migration skills to `advisor`, while leaving `explorer` and `implementer-simple` empty. Switch into a named overlay (`terraform`, `gcp`, `golang`) with `./setup-agents.py --profile <name> --prune`, verify with `./setup-agents.py --profile <name> --check`, and restore baseline with `./setup-agents.py --profile default --prune`.
- **Duplicate filtering & pruned-dir opt-in**: use `ignore_paths` (relative POSIX paths under `skills/`, such as `ECC/docs` and `ECC/pi/core/skills`) or `ignore_dirs` (global directory basenames) to drop duplicate trees, and `include_paths` (such as `hashicorp-agent-skills/plugins/terraform/skills`) to opt in specific directories under built-in `SKILL_PRUNE_DIRS`.
- **Buckets & tracking**: target-scoped skills such as `targets: claude` install into `~/.claude/skills/`; shared skills install into `~/.agents/skills/`. Managed directories carry a `.managed-by-ai-agents` SHA-256 marker and update via atomic swap.
- **Updating skills**: invoke `/skills-index` (defined in [`skills/skills-index/SKILL.md`](skills/skills-index/SKILL.md)), which runs `./setup-agents.py --skills-index`, reviews `SKILLS-INDEX.md` and `skills.yaml` with you, previews `./setup-agents.py --prune --dry-run` (with `--profile <name>` for non-default profiles), and applies changes only after confirmation.

### Governance

Per [`AGENTS.md`](AGENTS.md):
- **Protected tracked sources (user-applied patch only)**: `agent-sources/*`, `rule-sources/*`, `setup-agents.py`, `models.yaml`, and `skills/*`. For proposed edits to these files, agents summarize the change and write a `git apply --check`-verified `/tmp/<topic>.patch` file for you to review and apply with `git apply`.
- **Generated outputs (never hand-edited by agents)**: `SKILLS-INDEX.md`, `agy-default.zsh` (both gitignored at repo root), and installed directories under `$HOME` (`~/.config/opencode/`, `~/.claude/`, `~/.codex/`, `~/.gemini/config/`, `~/.agents/skills/`).
- **Agent-editable config**: [`skills.yaml`](skills.yaml) for `/skills-index` updates.
- **Secret denylist**: agents never read, print, or pass contents of `.env*`, `*.pem`, `*.key`, `*credentials*`, `*secret*`, or token/vault outputs.

### Verification

Always pass `--home <tmpdir>` when agents run `./setup-agents.py` so live `$HOME`, `SKILLS-INDEX.md`, and `agy-default.zsh` remain untouched. Run these checks in order after changes:

```sh
python3 -m unittest discover -s tests -v
./setup-agents.py --home /tmp/test-home
./setup-agents.py --home /tmp/test-home --check
```

Remove `/tmp/test-home` after testing.
