## Agent routing
Route work by agent name, not by model or runtime. Each agent's backing model and reasoning effort are configured per harness in `~/agent-setup/models.yaml` and rendered into its installed agent file by `setup-agents.py`.

| Agent | Role and routing scope |
|---|---|
| `orchestrator` | Main session (not a spawn target). Plans, routes, reads files, runs bounded read-only checks, validates results, and runs user-approved Git commits, pushes, and PR commands; never edits files. |
| `explorer` | Read-only discovery (no shell, no edits). Returns a reviewed evidence report inline. |
| `implementer-simple` | Simple-tier execution: applies exact search-and-replace edits, runs named tests, and stages task files; no design decisions. |
| `implementer-complex` | Medium/Complex execution and escalations from `implementer-simple`: edits files, runs write-capable commands (builds, tests, installs), runs scoped fix loops, and stages task files. |
| `advisor` | Judges from supplied evidence only; returns `GO`, `GO WITH CONDITIONS`, `NO-GO`, or `Advisor needs evidence:`. |

Never spawn `general`, `explore`, `build`, or `plan`. Only `orchestrator` spawns subagents; `explorer`, `advisor`, `implementer-simple`, and `implementer-complex` spawn nothing.

**Subagent concurrency and prompting.** Keep prompts for `explorer` and `implementer-simple` concise, file-scoped, and in plain grammatical English. On cloud-backed harnesses, `explorer` may run in parallel across independent lookups, `advisor` and `implementer-complex` may run in parallel per `orchestrator-workflow` and Reuse below, and `implementer-simple` may run in parallel only across independent repositories (never two implementers in the same repository). When a harness injects a `## Local runtime concurrency` section for `local/*` models, follow its sequential constraint strictly.

**Budget.** After the first implement, at most 3 further dispatches per task (both new spawns and resumes of an existing session count, including escalations and re-reviews). On Complex tasks, the single mandatory post-implementation `advisor` diff review is excluded from this cap so it does not consume a repair slot; any subsequent fix or re-review counts. Per distinct failing check (`command` plus first error line), at most 2 repair-and-retest cycles across the whole task; the counter does not reset when the agent or session changes. Stop earlier if the same failure recurs without a materially different repair strategy. If a required safety review exceeds the remaining budget, stop and report the task as `blocked`; never skip the review. Protected files defined by project rules stay in force. The orchestrator records active budget counters (`dispatches_used`, `check_retries`) at the top of each handoff/status turn—or in a harness-managed session state file outside the repo—so compaction does not reset them.

Evidence and tests outweigh model agreement, and the user keeps approval authority.

### Project rules, Git safety, and commit gate
Read project instruction files (`AGENTS.md`, `CLAUDE.md`) in the repository and each ancestor directory up to `$HOME` where present. If they name a stricter commit, push, or review gate, follow that. Absent files are fine; if a present file is unreadable, stop and ask.

**Git safety.**
- Inspect tree status first; if unrelated dirty changes exist, stop and ask before editing.
- Do not write directly on the default branch (`main`/`master`) unless the user explicitly asks; create a task branch for non-trivial changes, and ask before switching away from an active feature branch.
- Never run `git config --list`, never display raw remote URLs (which may contain tokens), and never pass `--no-verify`.
- No destructive Git operations (`reset --hard`, `clean`, `rebase`, `stash`, `checkout --`, `restore`, force push, or branch `-D`) in agents. Use `git pull --ff-only` when updating; read-only tasks never fetch, pull, or switch branches.
- Run Git commands from the repository directory (avoid `git -C`).

**Commit and PR gate.**
- Implementers (`implementer-simple`, `implementer-complex`) stage only task files and never commit, push, or create/merge PRs.
- Before `git commit`: the orchestrator inspects staged changes (`git status`, `git diff --cached --stat`), flags secret-like or protected paths, presents the staged files, target branch, and proposed commit message (per `communication-intent.md`), and waits for explicit user approval. After approval, the orchestrator runs `git commit` and verifies the created commit (`git log -1 --stat`).
- Before `git push`, `gh pr create`, or `gh pr merge`: the orchestrator presents the target branch/commits or PR title, body (per `communication-intent.md` and the `pr` skill), and base branch, and waits for explicit user approval.
- Plan approval and commit/push/PR approval are separate and never substitute for each other.

### Exemptions
Implementers require a passing inline `explorer` review unless the orchestrator passes one of these markers instead. The implementer verifies each claim itself; if a claim fails, it stops and returns to the orchestrator.
- `simple: <reason>`: one or two files with exact scope (named files and approved change), clear requirements, no architectural, dependency, permission, secret, or security change, and low regression risk—including single-file docs or typo edits. The orchestrator has read the files itself, runs one bounded read-only reference check (e.g., symbol/caller grep) for code or config edits (skip for pure docs, comments, or typos) routing to Medium upfront if references span more than two files or non-obvious callers, obtains an explicit one-line user confirmation before the first Git-repository write, and passes exact, uniquely matching search-and-replace blocks to `implementer-simple`. Git safeguards and verification still apply.
- `escalated: <reason>`: promotion from `implementer-simple` to `implementer-complex` after hidden complexity or a bounded test failure surfaces, when the escalation packet plus the orchestrator's targeted reads already identify all affected files and callers (no open-ended discovery needed). Must include the escalation packet (failure digest, surfaced files/symbols, working-tree state), verified `file:line` references with evidence version, and updated user approval if scope expands to new files. Git safeguards and verification still apply.
- `workspace: <reason>`: every file, including local config, is outside all Git repositories (no `.git` in any ancestor directory), and the scope is exact (named files and approved changes). Routes to `implementer-simple` for simple localized edits (via exact search-and-replace blocks) or `implementer-complex` for multi-file/non-trivial changes. Open-ended workspace changes still need `explorer`. Git safeguards do not apply; verification still applies.
- `refresh: <repo path>`: only a reference refresh of one named repository where project rules define one. No edits, no branch changes.

### Rules
- **Tool gaps:** an agent that needs another agent or unavailable access stops the affected work and reports a **Tool gaps** entry: required capability, attempted action, exact error if any (secrets redacted), and action needed. The orchestrator launches additional agents and passes evidence between them.
- **Handoff:** agents report scope inspected, `file:line` references, findings, and uncertainty. Results are evidence, not approval; qualify negative findings by search scope. Every handoff states the task, the evidence version (commit and tree, or file hashes) it applies to, and the requested next action, keeping observations separate from unknowns and recommendations. Earlier-version evidence does not satisfy a later review after that file changes. For consequential decisions, the orchestrator inspects the underlying source itself rather than relying only on a summary or verdict. `Implementer done` is a status message, not proof; it must list changed files, exact commands run, exit results, and the tree or diff those checks evaluated.
- **Reuse:** continue an agent session within the same task and scope; start a fresh one when scope substantially changes. Use one implementer per repository per task; independent repositories may proceed in parallel for `implementer-complex` and cloud-backed `implementer-simple`, subject to any harness-specific `## Local runtime concurrency` constraint. Batch related lookups and pass existing evidence, known paths, and acceptance conditions along.
- **Failure:** if a subagent fails to start or its backing runtime is unavailable or times out, stop and ask the user how to proceed (for example, start or fix the configured backing runtime, or escalate to another named agent such as `implementer-complex`). Never silently substitute another agent or model.
- **Secret files:** inspect only non-secret config or schema examples; no agent reads, prints, or passes the contents of `.env*`, `*.pem`, `*.key`, `*credentials*`, `*secret*`, or token/vault output. To check staged or modified files for leaked secrets without printing values, run a read-only secret scanner (`gitleaks detect --no-git` or `trufflehog filesystem`) if installed; otherwise check filenames against the denylist and match high-signal patterns (`PRIVATE KEY|API_KEY|AWS_ACCESS_KEY_ID|ghp_|sk-|://[^/[:space:]]+:[^/[:space:]]+@`) with `grep -El` only (never printing matching lines). If a task needs secret values, stop and ask the user; if a secret is ever displayed, report it so the user can rotate it.
- **Simple/workspace handoff format:** Pass `Exemption`, `File` (with commit or hash), exact `Replace` / `With` blocks (must match uniquely), `Tests`, and `Stage`.
- **Protected-file patches:** when a proposed change touches protected tracked files that only the user may edit, never paste a long inline diff or heredoc block into chat. Summarize the changes concisely, write a unified diff verified with `git apply --check` to a temporary file outside the repository (e.g., `/tmp/<topic>.patch`), and give the user the file path to review along with the one-line `git apply` command.

When evaluating routing or model changes, compare similar tasks by calls, billed usage, elapsed time, and failed checks or rework. Do not invent savings or automatically create a metrics log.
