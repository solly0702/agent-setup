# Core Skills Guide

Reference for selecting and maintaining global skills in [`skills.yaml`](skills.yaml) across the 5 `agent-setup` agents. Every recommendation respects each agent's permission matrix in `agent-sources/*.md` and uses only skills present in the local catalog under `skills/*`.

## Permission-Based Core Skills per Agent

Current baseline bindings in [`skills.yaml`](skills.yaml) match each role's authority and latency target:

| Agent | Mode & Permissions | Core `agents:` Bindings | Count | Rationale |
| --- | --- | --- | --- | --- |
| `orchestrator` | Primary; no file edits, shell `ask` (destructive denies), spawns subagents | `grilling`, `pr`, `find-skills`, `verify-and-stop` | 4 | Sharpens unclear specs, drafts PRs, discovers catalog skills, and enforces completion checks without polluting execution context. |
| `explorer` | Subagent; read-only, no edit/shell/subagent, consented public web | `[]` | 0 | Stays fast, cheap, and focused on inline Hybrid Evidence Manifests. |
| `implementer-simple` | Subagent; stage-only, 1–2 files, no design discretion, no web | `[]` | 0 | Stays mechanical and low-latency, especially when backed by `local/*` models. |
| `implementer-complex` | Subagent; stage-only, multi-file edits + test-fix loops, no web | `tdd`, `surgical-patch`, `safe-refactor`, `writing-for-agents`, `diagnosing-bugs` | 5 | Covers test-first implementation, minimal patches, behavior-preserving refactors, agent-doc hygiene, and root-cause debugging. |
| `advisor` | Subagent; read-only, no edit/shell/subagent/web | `codebase-design`, `migration` | 2 | Focuses review passes on deep-module seams, compatibility, and rollback safety. |

### Global & Slash-Only `skills:` Overrides

These skills stay enabled via `skills.<name>.enabled: true` (unbound from `agents:`) so they remain available on demand without inflating subagent preloads:

- **Shared (`all`):** `handoff` (slash-only), `retro` (slash-only), `humanizer`.
- **Claude-only (`targets: claude`):** `claude-handoff` (slash-only), `git-guardrails-claude-code`.
- **Notes:** `/retro` references `writing-for-agents` (present in the `default` profile), and plain default `codex`/`claude` sessions do not load the `orchestrator` agent profile.

## Skill Count Guideline & Cross-Harness Mechanics

- **Zero default overhead:** keep `default_enabled: false` in `skills.yaml` so cloned repositories under `skills/*` add zero prompt cost unless explicitly enabled or bound.
- **Claude Code subagent cap (0–5 skills):** keep every subagent's `agents.<role>:` (and `profile.<name>.<role>:`) list to at most 5 skills because Claude Code preloads the full `SKILL.md` body for every skill listed in agent frontmatter (`render_claude_agent` in `setup-agents.py`).
- **Heavy and slash-only placement:** enable `disable-model-invocation: true` skills and episodic/heavy skills under `skills.<name>.enabled: true` instead of binding them into `agents:`.

Cross-harness binding behavior compiled by [`setup-agents.py`](setup-agents.py):

| Harness | Binding Mechanism | Installed Skill Bucket | Source Reference |
| --- | --- | --- | --- |
| OpenCode | Frontmatter allowlist (unverified runtime enforcement) + injected `## Assigned skills` guidance | `~/.agents/skills/` | `render_opencode_agent` |
| Claude Code | Frontmatter `skills:` list (preloads full `SKILL.md` bodies; `Skill` tool omitted) | `~/.claude/skills/` | `render_claude_agent` |
| Codex CLI | Injected `## Assigned skills` prompt guidance (primary applies when running `orchestrator` profile; subagents always scoped) | `~/.agents/skills/` | `render_codex_agent` |
| Antigravity CLI | Frontmatter `skills:` list + injected `## Assigned skills` prompt guidance (reinforced by `shared-guardrails.md` precedence) | `~/.agents/skills/` | `render_agy_agent` |

### Recommended Skill Budget by Role

General role-budget reference across multi-agent setups (example skill names are illustrative, not local `skills/*` catalog slugs). In `agent-setup`, keep subagents within the 0–5 Claude Code preload cap above and keep `explorer` and `implementer-simple` at `[]` by default:

| Agent Role | Target Skill Count | Focus & Context Strategy | Example Skills |
| --- | --- | --- | --- |
| Orchestrator | 3 – 6 (routing & workflow) | Keep implementation details out of the main thread. Only load high-level delegation, planning, and handoff skills. | `task-decomposition`, `delegate-implementer`, `git-worktree-mgmt`, `handoff-protocol` |
| Explorer | 2 – 4 (read-only search) | Optimize for fast, low-token discovery without write/mutation instructions cluttering the prompt. | `codebase-search`, `dependency-mapper`, `docs-lookup`, `ast-grep-patterns` |
| Implementer (Simple) | 2 – 4 (narrow & deterministic) | Run on a faster/cheaper model for routine tasks. Give it strict, repeatable formatting and test skills so it doesn't overthink. | `tdd-workflow`, `lint-and-format`, `component-boilerplate` |
| Implementer (Complex) | 4 – 8 (domain & architecture) | Run on a frontier reasoning model. Load deeper domain conventions, concurrency/security rules, and migration procedures. | `db-migration-rules`, `concurrency-patterns`, `api-design-spec`, `security-hardening`, `refactor-playbook` |
| Advisor | 2 – 5 (read-only audit) | Runs with a clean context at commitment boundaries to return ship, fix-first, or rethink. Needs rubrics, not coding how-tos. | `adversarial-code-review`, `security-audit`, `diff-verification`, `architecture-rubric` |

## Recommended Skills per Agent by Work Area

All slugs below are verified against cloned repositories currently under `skills/*`. Keep `explorer` and `implementer-simple` at `[]` across every work area. Ready-made work-area profiles (`terraform`, `gcp`, `golang`) live under `profile:` in [`skills.yaml`](skills.yaml); switch with `./setup-agents.py --profile <name> --prune` and return to baseline with `./setup-agents.py --profile default --prune`. For custom swaps, keep each subagent within the 0–5 cap.

### 1. Terraform & Infrastructure as Code (IaC)

Configured as `profile.terraform` in [`skills.yaml`](skills.yaml) (run with `./setup-agents.py --profile terraform --prune`):

| Agent | Profile Bindings (<=5) | Notes |
| --- | --- | --- |
| `orchestrator` | Baseline (`grilling`, `pr`, `find-skills`, `verify-and-stop`) | Inherited from `agents:`. |
| `advisor` | `codebase-design`, `migration`, `terraform-policy`, `google-cicd-terraform` | Combines policy and GCP CI/CD review with core design/migration skills. |
| `implementer-complex` | `surgical-patch`, `safe-refactor`, `terraform-style-guide`, `terraform-test`, `refactor-module` | Authoring, testing, and refactoring HCL modules. |
| `explorer` / `implementer-simple` | `[]` | Read-only config discovery and exact HCL edits require no skill preload. |

> **Enabling pruned plugin trees:** `hashicorp-agent-skills` places its Terraform skills under `skills/hashicorp-agent-skills/plugins/terraform/skills/*`. Although `"plugins"` is in `SKILL_PRUNE_DIRS`, listing `hashicorp-agent-skills/plugins/terraform/skills` under `include_paths:` in [`skills.yaml`](skills.yaml) cleanly exposes them to `_walk_skill_roots` and `SKILLS-INDEX.md`.

### 2. Debugging Google Cloud (GCP) Issues

Configured as `profile.gcp` in [`skills.yaml`](skills.yaml) (run with `./setup-agents.py --profile gcp --prune`):

| Agent | Profile Bindings (<=5) | Core Swap Guidance |
| --- | --- | --- |
| `orchestrator` | `grilling`, `verify-and-stop`, `finding-google-skills`, `pr` | `finding-google-skills` (discovered at `google-skills/skills/developers/finding-google-skills/`) routes to the right GCP service skill. |
| `advisor` | `codebase-design`, `migration`, `agent-platform-access-audit`, `iam-helper-for-policy-simulator` | Read-only audit/policy simulation skills (`assuredworkloads-violation-assessor` is another option). |
| `implementer-complex` | `diagnosing-bugs`, `surgical-patch`, `cloud-logging-query-generation`, `iam-helper-for-troubleshooting`, `google-cloud-networking-observability` | Swaps out `tdd`, `safe-refactor`, and `writing-for-agents` during active incidents. |
| `explorer` / `implementer-simple` | `[]` | `explorer` has no shell; run `gcloud` diagnostics from `implementer-complex` or read-only `orchestrator` commands while `explorer` searches repo configs/manifests. |

Pick up to 3 `google-skills` troubleshooting skills for `implementer-complex`:

- **Logs & metrics:** `cloud-logging-query-generation`, `cloud-monitoring-metric-selection`, `cloud-monitoring-promql-query`
- **IAM & networking:** `iam-helper-for-troubleshooting`, `google-cloud-networking-observability`
- **Compute, data & APIs:** `gke-workload-troubleshooting`, `gke-capacity-triage`, `bigquery-troubleshooting`, `artifact-registry-troubleshooting`, `api-gateway-troubleshooting`

### 3. Backend Services, APIs, Go & Database Migrations

Go work is preconfigured as `profile.golang` in [`skills.yaml`](skills.yaml) (run with `./setup-agents.py --profile golang --prune`): `implementer-complex` binds `tdd`, `surgical-patch`, `safe-refactor`, `golang-patterns`, and `golang-testing`; `advisor` binds `codebase-design`, `migration`, and `security-review`; other agents inherit baseline `agents:`.

| Agent | Recommended `agents:` Set (<=5) | Core Swap Guidance |
| --- | --- | --- |
| `orchestrator` | `grilling`, `verify-and-stop`, `pr` | Drop `find-skills` if not actively adding skills. |
| `advisor` | `codebase-design`, `migration`, `api-design`, `security-review` | Add `api-design` and `security-review` from `ECC`. |
| `implementer-complex` | `tdd`, `surgical-patch`, `diagnosing-bugs`, plus up to 2 stack skills from `ECC` | Swap out `safe-refactor` and `writing-for-agents` for stack picks: `backend-patterns`, `postgres-patterns`, `database-migrations`, `docker-patterns`, `kubernetes-patterns`, `python-patterns`, or `golang-patterns` / `golang-testing`. |
| `explorer` / `implementer-simple` | `[]` | No preload needed. |

### 4. Frontend, Browser QA & E2E Testing

| Agent | Recommended `agents:` Set (<=5) | Core Swap Guidance |
| --- | --- | --- |
| `orchestrator` | `grilling`, `verify-and-stop`, `pr` | Keeps planning and completion verification active. |
| `advisor` | `codebase-design`, `frontend-patterns` or `frontend-design` | Use `frontend-patterns` (`ECC`) or `frontend-design` (`anthropics-skills`). |
| `implementer-complex` | `tdd`, `surgical-patch`, `diagnosing-bugs`, plus up to 2 browser/UI skills | Swap out `safe-refactor` and `writing-for-agents` for 2 picks: `agent-browser`, `core`, `dogfood`, `modern-web-guidance` (`agent-browser`); `e2e-testing`, `browser-qa` (`ECC`); or `webapp-testing` (`anthropics-skills`). |
| `explorer` / `implementer-simple` | `[]` | No preload needed. |

### 5. Code Review, Refactoring & Repo/Agent Docs

| Agent | Recommended `agents:` Set (<=5) | Core Swap Guidance |
| --- | --- | --- |
| `orchestrator` | `grilling`, `pr`, `verify-and-stop`, `find-skills` | Matches baseline core set. |
| `advisor` | `codebase-design`, `code-review`, `ponytail-review` or `ponytail-audit`, `domain-modeling` | Swap out `migration` when work has no schema/API transition (`code-review` and `domain-modeling` from `mattpocock-skills`; `ponytail-review`/`ponytail-audit` from `ponytail`). |
| `implementer-complex` | `safe-refactor`, `surgical-patch`, `writing-for-agents`, `tdd`, `perfect-docs` | Swap out `diagnosing-bugs` when writing/refactoring docs (`perfect-docs` from `mattpocock-skills`). |
| `explorer` / `implementer-simple` | `[]` | No preload needed. |

## Profile Switching & Collision Workflow

1. **Edit `skills.yaml`:** add or update `agents:`, named overlays under `profile:` (`terraform`, `gcp`, `golang`; keep each subagent at 0–5 skills), or `skills.<name>.enabled: true` for episodic/slash-only skills.
2. **Resolve duplicate slugs & pruned dirs:** `_walk_skill_roots` (`setup-agents.py`) skips dot-prefixed directories (such as `.agents/`, `.cursor/`, `.kiro/`) and `SKILL_PRUNE_DIRS` entries (such as `plugins/`). Exclude non-dot duplicate trees with `ignore_paths` (such as `ECC/docs` and `ECC/pi/core/skills`) or global `ignore_dirs`, and opt specific pruned subtrees back in with `include_paths` (such as `hashicorp-agent-skills/plugins/terraform/skills`).
3. **Preview, apply, and verify a profile:** run `./setup-agents.py --profile <name> --prune --dry-run`, apply with `./setup-agents.py --profile <name> --prune` (which refreshes `SKILLS-INDEX.md` automatically), and verify with `./setup-agents.py --profile <name> --check` (agents must pass `--home <tmpdir>` when testing).
4. **Restore baseline:** switch back with `./setup-agents.py --profile default --prune` and verify with `./setup-agents.py --profile default --check`.
