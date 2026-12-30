# agent-setup

Single-source compiler (`setup-agents.py`, Python 3.9.9 stdlib-only) rendering shared agent roles, rules, skills, and model assignments into OpenCode, Claude Code, Codex CLI, and Antigravity CLI configs.

## Repository Map

| Path | Role |
| --- | --- |
| `agent-sources/*.md` | Global agent role prompts, modes, and permission matrices. |
| `rule-sources/*.md` | Global behavioral and routing rules compiled for each harness. |
| `skills/*` | Git-cloned external skill repos (gitignored) plus tracked `skills/skills-index/`. |
| `skills.yaml` | Agent-editable skill enablement, `agents:`/`profile:` bindings, targets, `ignore_paths`/`ignore_dirs`, and `include_paths`. |
| `models.yaml` | Per-harness `[provider/]<model>[#<effort>]` assignments. |
| `setup-agents.py` | Compiler generating harness configs, `SKILLS-INDEX.md`, and `agy-default.zsh`. |

### Read on Demand

- **Choosing or swapping skills, checking the 0–5 subagent cap, or picking work-area packs** (Terraform, GCP debugging, Go/backend/DB, frontend/QA, docs): read `CORE-SKILLS.md`.
- **Architecture diagrams, workflow/loop trade-offs, or full CLI flag reference**: read `README.md`.
- **Searching discovered skills under `skills/*`**: read `SKILLS-INDEX.md` (regenerate with `./setup-agents.py --skills-index`, or `--profile <name>` for a profile overlay).

## Harness Setup

Global harness settings (`opencode.json`, `config.toml`, `settings.json`) remain unmanaged. Audit cross-harness enforcement gaps with `./setup-agents.py --audit-permissions` or fail closed with `--strict-permissions`.

| Harness | Installed Outputs | Key Compilation Behavior |
| --- | --- | --- |
| OpenCode | `~/.config/opencode/agents/*.md`, `~/.config/opencode/AGENTS.md` (managed block), `~/.agents/skills/*` | Enforces `skill` allowlist (`*` deny + allows) and path/shell denies in frontmatter. |
| Claude Code | `~/.claude/agents/*.md`, `~/.claude/rules/*.md`, `~/.claude/skills/*` | Maps permissions to `tools`/`disallowedTools` and preloads subagent `skills:` bodies. |
| Codex CLI | `~/.codex/agents/*.toml`, `~/.codex/AGENTS.md` (managed block), `~/.agents/skills/*` | Maps edit deny to `sandbox_mode = "read-only"` and injects `## Assigned skills`. |
| Antigravity CLI | `~/.gemini/config/agents/*.md`, `~/.gemini/config/rules/*.md` (24,000-byte limit), `~/.agents/skills/*`, `agy-default.zsh` | Defaults to `--agy-model-mode tier`, emitting `## Antigravity subagent models` in `orchestrator`. |

## Global Agents & Role Control

Hub-and-spoke only: `orchestrator` is the sole spawner, spokes return directly to `orchestrator`, and built-in harness agents (`general`, `explore`, `build`, `plan`) stay denied.

| Agent | Mode | Responsibility & Boundaries |
| --- | --- | --- |
| `orchestrator` | Primary | Plan, classify, route, validate, run approved commit/PR; edit denied, shell `ask` with destructive denies. |
| `explorer` | Subagent | Local discovery + consented public web; inline Hybrid Evidence Manifest; read-only (no edit/shell/subagent). |
| `advisor` | Subagent | Evidence-only `architecture`, `feasibility`, `adversary`, and `diff` passes; read-only, no web. |
| `implementer-simple` | Subagent | `Simple` tier (1–2 files), Anchored Edit Specs (or strict `Replace`/`With` on `local/*`); stage-only, no protected files. |
| `implementer-complex` | Subagent | `Medium`/`Complex` + `scoped:`/`escalated:` multi-file edits and test-fix loops; stage-only, no protected files. |

To change roles, rules, or model tiers: agents write a `git apply --check`-verified `/tmp/<topic>.patch` against `agent-sources/*.md`, `rule-sources/*.md`, or `models.yaml` for the user to apply. After applying, the user runs `./setup-agents.py`; agents verify with `./setup-agents.py --home /tmp/test-home --check`.

## Local & Global Skill Maintenance

- **Global catalog:** clone skill repos into `skills/<repo>/`, regenerate `SKILLS-INDEX.md` via `./setup-agents.py --skills-index`, edit `skills.yaml` (`default_enabled: false`, `agents:` bindings at 0–5 per subagent, named `profile:` overlays such as `terraform`/`gcp`/`golang`, `skills:` overrides, `targets: claude`, `ignore_paths`/`ignore_dirs`, `include_paths`) or run `/skills-index`, preview with `./setup-agents.py [--profile <name>] --prune --dry-run`, and apply with `./setup-agents.py [--profile <name>] --prune` (`--profile default` restores baseline `agents:`; verify with `--check`). Installs into `~/.agents/skills/` and `~/.claude/skills/` with `.managed-by-ai-agents` markers.
- **Project-local skills:** keep repo-specific skills inside the target project's own skill/instruction directory so heavy single-repo skills stay out of global `skills.yaml`.

## Governance

- **Tracked protected sources (user-applied patch only):** `agent-sources/*`, `rule-sources/*`, `setup-agents.py`, `models.yaml`, and `skills/*`.
- **Generated and installed outputs (never hand-edited by agents):** `/SKILLS-INDEX.md`, `/agy-default.zsh` (both gitignored at repo root), and installed harness directories under `$HOME` (`~/.config/opencode/`, `~/.claude/`, `~/.codex/`, `~/.gemini/config/`, `~/.agents/skills/`). The user regenerates them by running `./setup-agents.py`.
- **Agent-editable config:** `skills.yaml` stays editable for `/skills-index` updates.

## Agent Isolation

Pass `--home <tmpdir>` during agent testing so writes stay isolated inside a temporary directory and leave live `$HOME`, `SKILLS-INDEX.md`, and `agy-default.zsh` untouched. Live `/skills-index` applies run only after explicit user confirmation (or directly by the user).

## Verification

Run these commands in order after changes:

```sh
python3 -m unittest discover -s tests -v
./setup-agents.py --home /tmp/test-home
./setup-agents.py --home /tmp/test-home --check
```

Pass `--dry-run` with `--home /tmp/test-home` to preview planned writes without touching disk. Remove `/tmp/test-home` after testing.
