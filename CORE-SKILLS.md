# Core Skills Guide

Reference for selecting and maintaining global skills in [`skills.yaml`](skills.yaml) across the 5 `agent-setup` agents. Every recommendation respects each agent's permission matrix in `agent-sources/*.md` and uses only skills present in the local catalog under `skills/*`.

## Permission-Based Core Skills per Agent

Current baseline bindings in [`skills.yaml`](skills.yaml) match each role's authority and latency target:

| Agent | Mode & Permissions | Core `agents:` Bindings | Count | Rationale |
| --- | --- | --- | --- | --- |
| `orchestrator` | Primary; no file edits, shell `ask` (destructive denies), spawns subagents | `grilling`, `pr`, `find-skills`, `verify-and-stop` | 4 | Sharpens unclear specs, drafts PRs, discovers catalog skills, and enforces completion checks without polluting execution context. |
| `explorer` | Subagent; read-only, no edit/shell/subagent, consented public web | `iterative-retrieval` | 1 | Keeps read-only discovery tight and multi-hop without write, shell, or subagent instructions. |
| `implementer-simple` | Subagent; stage-only, 1–2 files, no design discretion, no web | `surgical-patch`, `verify-and-stop` | 2 | Constrains narrow edits to deterministic minimal patches and explicit verification checks. |
| `implementer-complex` | Subagent; stage-only, multi-file edits + test-fix loops, no web | `tdd`, `surgical-patch`, `safe-refactor`, `writing-for-agents`, `diagnosing-bugs` | 5 | Covers test-first implementation, minimal patches, behavior-preserving refactors, agent-doc hygiene, and root-cause debugging. |
| `advisor` | Subagent; read-only, no edit/shell/subagent/web | `codebase-design`, `migration`, `ponytail-review`, `security-review` | 4 | Reviews module seams, rollback safety, diff discipline (no code edits), and security risk from read-only context. |

### Global & Slash-Only `skills:` Overrides

These skills stay enabled via `skills.<name>.enabled: true` (unbound from `agents:`) so they remain available on demand without inflating subagent preloads:

- **Shared (`all`):** `handoff` (slash-only), `retro` (slash-only), `humanizer`.
- **Claude-only (`targets: claude`):** `claude-handoff` (slash-only), `git-guardrails-claude-code`.
- **Notes:** `/retro` references `writing-for-agents` (present in the `default` profile), and plain default `codex`/`claude` sessions do not load the `orchestrator` agent profile. A commented `agent-skills` entry is staged for local installation under `skills/local/agent-skills/SKILL.md`.

## Skill Count Guideline & Cross-Harness Mechanics

- **Zero default overhead:** keep `default_enabled: false` in `skills.yaml` so cloned repositories under `skills/*` add zero prompt cost unless explicitly enabled or bound.
- **Claude Code subagent cap (0–5 skills):** keep every subagent's `agents.<role>:` (and `profile.<name>.<role>:`) list to at most 5 skills because Claude Code preloads the full `SKILL.md` body for every skill listed in agent frontmatter (`render_claude_agent` in `setup-agents.py`). Keep `explorer` and `implementer-simple` within a lightweight 1–2 skill ceiling.
- **Heavy and slash-only placement:** enable `disable-model-invocation: true` skills and episodic/heavy skills under `skills.<name>.enabled: true` instead of binding them into `agents:`.

Cross-harness binding behavior compiled by [`setup-agents.py`](setup-agents.py):

| Harness | Binding Mechanism | Installed Skill Bucket | Source Reference |
| --- | --- | --- | --- |
| OpenCode | Frontmatter allowlist (unverified runtime enforcement) + injected `## Assigned skills` guidance | `~/.agents/skills/` | `render_opencode_agent` |
| Claude Code | Frontmatter `skills:` list (preloads full `SKILL.md` bodies; `Skill` tool omitted) | `~/.claude/skills/` | `render_claude_agent` |
| Codex CLI | Injected `## Assigned skills` prompt guidance (primary applies when running `orchestrator` profile; subagents always scoped) | `~/.agents/skills/` | `render_codex_agent` |
| Antigravity CLI | Frontmatter `skills:` list + injected `## Assigned skills` prompt guidance (reinforced by `shared-guardrails.md` precedence) | `~/.agents/skills/` | `render_agy_agent` |

### Recommended Skill Budget by Role

General role-budget reference across multi-agent setups (example skill names are illustrative, not local `skills/*` catalog slugs). In `agent-setup`, keep subagents within the 0–5 Claude Code preload cap above and hold `explorer` and `implementer-simple` to a lightweight 1–2 skill ceiling:

| Agent Role | Target Skill Count | Focus & Context Strategy | Example Skills |
| --- | --- | --- | --- |
| Orchestrator | 3 – 6 (routing & workflow) | Keep implementation details out of the main thread. Only load high-level delegation, planning, and handoff skills. | `task-decomposition`, `delegate-implementer`, `git-worktree-mgmt`, `handoff-protocol` |
| Explorer | 2 – 4 (read-only search) | Optimize for fast, low-token discovery without write/mutation instructions cluttering the prompt. | `codebase-search`, `dependency-mapper`, `docs-lookup`, `ast-grep-patterns` |
| Implementer (Simple) | 2 – 4 (narrow & deterministic) | Run on a faster/cheaper model for routine tasks. Give it strict, repeatable formatting and test skills so it doesn't overthink. | `tdd-workflow`, `lint-and-format`, `component-boilerplate` |
| Implementer (Complex) | 4 – 8 (domain & architecture) | Run on a frontier reasoning model. Load deeper domain conventions, concurrency/security rules, and migration procedures. | `db-migration-rules`, `concurrency-patterns`, `api-design-spec`, `security-hardening`, `refactor-playbook` |
| Advisor | 2 – 5 (read-only audit) | Runs with a clean context at commitment boundaries to return ship, fix-first, or rethink. Needs rubrics, not coding how-tos. | `adversarial-code-review`, `security-audit`, `diff-verification`, `architecture-rubric` |

## Recommended Skills per Agent by Work Area

### Referenced in skills.yaml

Profiles override only the listed agents; unspecified agents inherit baseline `agents:`.

### Permission-Based Exclusions

| Excluded Skill | Incompatible Role(s) | Reason Excluded |
| --- | --- | --- |
| `code-review` | `advisor` | Runs `git` CLI and spawns 2 subagents; `advisor` is read-only with no shell or subagent access. |
| `agent-platform-access-audit` | `advisor` | Requires `gcloud`/`bq` CLI execution; `advisor` has no shell access. |
| `iam-helper-for-policy-simulator` | `advisor` | Requires `gcloud` CLI and writes `/tmp/*.json`; `advisor` is strictly read-only. |
| `cloud-monitoring-metric-selection` | `implementer-complex` | Mutates denied `~/.gemini/config/mcp_config.json` and depends on external MCP. |
| `browser-qa` | `implementer-complex` | Requires external browser MCP not provisioned in base agent permissions. |
| `research` | `explorer` | Writes files and spawns subagents; `explorer` is read-only and a leaf agent. |
| `search-first` | `explorer` | Uses shell commands and spawns subagents; `explorer` has no shell or subagent access. |

Additional discretion filters: `finding-google-skills` is scoped to `gcp` `orchestrator` only (uses shell `curl` + `/tmp`); `make-interfaces-feel-better`, `error-handling`, and `golang-patterns` stay out of `implementer-simple` (require design discretion); `domain-modeling` stays out of `advisor` (writes `GLOSSARY.md`/ADRs).

## Profile Switching & Collision Workflow

1. **Edit `skills.yaml`:** add or update `agents:`, named overlays under `profile:` (`terraform`, `gcp`, `backend`, `frontend`; keep each subagent at 0–5 skills), or `skills.<name>.enabled: true` for episodic/slash-only skills.
2. **Resolve duplicate slugs & pruned dirs:** `_walk_skill_roots` (`setup-agents.py`) skips dot-prefixed directories (such as `.agents/`, `.cursor/`, `.kiro/`, which also excludes `skills/rea/.agents/skills/*`) and `SKILL_PRUNE_DIRS` entries (such as `plugins/`). Exclude non-dot duplicate trees with `ignore_paths` (such as `ECC/docs` and `ECC/pi/core/skills`) or global `ignore_dirs`, and opt specific pruned subtrees back in with `include_paths` (such as `hashicorp-agent-skills/plugins/terraform/skills`).
3. **Preview, apply, and verify a profile:** run `./setup-agents.py --profile <name> --prune --dry-run`, apply with `./setup-agents.py --profile <name> --prune` (which refreshes `SKILLS-INDEX.md` automatically), and verify with `./setup-agents.py --profile <name> --check` (agents must pass `--home <tmpdir>` when testing).
4. **Restore baseline:** switch back with `./setup-agents.py --profile default --prune` and verify with `./setup-agents.py --profile default --check`.
