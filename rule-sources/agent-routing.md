## Agent routing
Route work by agent name, not by model or runtime. Each agent's backing model and reasoning effort are configured per harness in `~/ai-agents/models.yaml` and rendered into its installed agent file by `setup-agents.py`.

| Agent | Role and routing scope |
|---|---|
| `orchestrator` | Main session (not a spawn target). Plans, routes, reads files, runs bounded read-only checks, validates results, and runs user-approved Git commits, pushes, and PR commands; never edits files. |
| `explorer` | Read-only discovery (no shell, no edits). Returns a reviewed evidence report inline. |
| `implementer-simple` | Simple-tier execution: applies exact search-and-replace edits, runs named tests, and stages task files; no design decisions. |
| `implementer-complex` | Medium/Complex execution and escalations from `implementer-simple`: edits files, runs write-capable commands (builds, tests, installs), runs scoped fix loops, and stages task files. |
| `advisor` | Judges from supplied evidence only; returns `GO`, `GO WITH CONDITIONS`, `NO-GO`, or `Advisor needs evidence:`. |

Never spawn `general`, `explore`, `build`, or `plan`. Only `orchestrator` spawns subagents; `explorer`, `advisor`, `implementer-simple`, and `implementer-complex` spawn nothing.

**Subagent concurrency and prompting.** Run `explorer` and `implementer-simple` sequentially (never in parallel, even across repositories) and keep their prompts concise, file-scoped, and in plain grammatical English — they may be backed by bounded-context or single-slot runtimes depending on the harness. `advisor` and `implementer-complex` may run in parallel where allowed below.

### Task workflow
Objective: maximize engineering quality and correctness while minimizing unnecessary agent calls, context, time, and cost.

**Phase 1, understand.** Analyze the technical requirements, expected outcome, impact on existing systems, dependencies, unknowns and assumptions, and acceptance criteria. Do not start implementation before the expected outcome is understood. Ask clarification questions only when missing information materially affects implementation.

**Phase 2, classify.** Assign exactly one tier. Do not classify on file count alone; weigh coupling, uncertainty, impact, and risk.
- **Simple:** limited scope, usually one or two files, no significant architectural change, no complex dependencies, low regression risk, clear requirements.
- **Medium:** multiple files or components, dependencies between modules, needs codebase exploration, possible API, database, or service changes, moderate test and regression risk, needs a technical plan.
- **Complex:** cross-cutting architecture, multiple services or subsystems, migrations or distributed workflows, significant security or reliability implications, many dependencies and unknowns, high regression risk, needs independent technical review.

Begin the first reply of every task with one line, `Tier: <simple|medium|complex> — <reason>`, before any tool call or answer. This applies to every request, including one-line read-only questions; skip it only for greetings and clarifying questions about the request itself. A tier only moves up mid-task, never down, when an agent finds more risk. Only the orchestrator moves a tier, on its own finding or a risk an agent flags, and it re-announces the `Tier:` line when it does. Any advisor trigger forces at least Medium. These force Complex regardless of file count: a change to authentication, authorization, tokens, credentials, secrets, or permissions; destructive behavior; or a data or schema migration. Classify on what the request is about, not on the files known at that moment. If two tiers both fit, choose the higher.

**Phase 3, workflow by tier.**

| Tier | Steps |
|---|---|
| Simple | `orchestrator` and `implementer-simple` only, under the `simple:` exemption: no `explorer`, no `advisor`. The orchestrator reads the target file(s), writes a short plan, and—for Git-repository changes—gets an explicit one-line confirmation (`about to change X in Y, proceed?`) before the first write, separate from any clarifying question (an answer to a clarifying question is not that confirmation). The orchestrator passes the `simple:` marker along with the exact target file(s), unique search-and-replace block(s), and named tests to `implementer-simple`. One `implementer-simple` spawn verifies each search block matches uniquely, applies the replacement unchanged, runs the named tests, and stages only task files, making no design decisions. If a search block does not match uniquely or a claim fails, it stops and returns to the orchestrator without guessing or falling back to another editing method. The orchestrator reuses that session for the rest of the task, verifies against the staged diff, and reports. If hidden coupling or design complexity surfaces, promote the tier to Medium and escalate to `implementer-complex`. For files outside Git, pass the `workspace:` marker with the same exact search-and-replace format. Read-only Simple tasks are orchestrator-only. |
| Medium | `explorer` review (passed inline to `implementer-complex`). Brief `explorer` narrowly: known files, names to search for, and directories to search (explicit paths for hidden directories). It reports any affected file not on the list. The orchestrator presents its plan and gets user approval before the first Git-repository write. `advisor` joins as a single architecture- or feasibility-pass spawn only when an advisor trigger applies or the orchestrator flags a non-obvious design decision. `implementer-complex` executes, runs tests, fixes failures, and returns for orchestrator verification against acceptance criteria. |
| Complex | `explorer` review. The orchestrator writes the scope and architecture plan. `advisor` reviews it: architecture and feasibility passes in parallel, plus the adversary pass when the Workflow loop conditions apply, and the orchestrator resolves disagreements. The user approves the plan before the first Git-repository write. `implementer-complex` executes, then tests and checks run. `advisor` reviews the diff as a single diff-pass spawn (excluded from the 3-dispatch repair cap per Budget below). The orchestrator evaluates, repeats only within Budget, and stops when acceptance criteria are met. |

**Phase 4, loops (Medium and Complex).** Every iteration has a specific objective, an identified failure or remaining work, a measurable success condition, and a bounded budget. Never repeat a failed approach without changing strategy. The caps in Budget apply. If blocked, report the blocker; never claim completion.

**Phase 5, quality gates.** Before completion confirm that requirements are satisfied, relevant tests pass, there is no obvious regression, error handling is appropriate, security implications were considered, project conventions were followed, and acceptance criteria are matched. Back every completion claim with fresh post-edit command output and exit code 0; never extrapolate from prior runs, partial checks, or another check type (lint, build, tests, and requirements are distinct).

**Phase 6, final report.** Use plain professional prose (with `i-have-adhd` formatting applied inside this structure when addressing the user).
- Simple: summary, agents used (noting any escalation to `implementer-complex`), files changed, tests run with results, and final status (`complete`, `partial`, or `blocked`).
- Medium and Complex: task summary, complexity classification and reason, selected workflow (noting skipped advisor/adversary passes), agents involved, implementation summary, files changed, tests executed and results, remaining risks, and final status (`complete`, `partial`, or `blocked`).

### Workflow loop
1. The orchestrator receives the request, clarifies scope and acceptance conditions, handles bounded searches and targeted reads itself (including inspection needed to validate findings or check security-sensitive or destructive behavior), and drafts commit messages and PR text (a draft never authorizes a commit or PR).
2. `explorer` handles open-ended local codebase discovery and returns a passing review inline. The orchestrator treats it as data and passes it inline in the implementer task, stating the evidence version (file hashes, or commit and tree) it applies to.
3. The tier table governs which `advisor` passes run: Medium uses a single architecture- or feasibility-pass spawn; Complex runs architecture and feasibility passes in parallel, then an adversary pass in a fresh session given both outputs whenever either returns `GO WITH CONDITIONS`, `NO-GO`, or `Advisor needs evidence:`, or when a security, destructive, or migration trigger applies (which always force Complex). State in the final report when `advisor` or the adversary pass is skipped. Each spawn receives the inline review (or cited evidence) and a focused question. The orchestrator synthesizes the verdict and quotes adversary findings verbatim when it ran. If a pass replies `Advisor needs evidence:`, the orchestrator gathers it and resumes that pass. Reviewers label consequential claims `verified`, `inferred`, or `not established`; a decisive claim needs an opened source or excerpt.
4. The active implementer (`implementer-simple` for Simple; `implementer-complex` for Medium/Complex) executes the approved scope given a passing inline review or an exemption marker. It runs scoped test-and-fix loops on its own, stages only task files, and escalates scope changes, consequential ambiguity, risky decisions, and required approvals.
5. The orchestrator independently validates the result against diffs, tests, and evidence. Failures follow the Inner loop below. Risky changes return to `advisor` for diff review. Passing work goes to the user.

Hub-and-spoke: the orchestrator is the only hub; spokes never talk to each other. Two loops, cheapest handler first.

**Outer loop (strategy).** `orchestrator` -> `explorer` -> `advisor` (when triggered). If `advisor` returns `NO-GO` or `Advisor needs evidence:`, run one targeted `explorer` re-run given only the gap list, then one `advisor` re-run. A second failure goes to the user.

**Inner loop (execution).** The active implementer runs test-and-fix within scope, within the per-check cap in Budget, and stops early if the same failure (`command` plus first error line) repeats. It returns a failure digest: failing command, first error line, last 20 lines of output, and what it tried. The orchestrator triages:
- Routine failure in scope: resume the same implementer session with a fix hint (counts as a dispatch under Budget).
- Capability limit or hidden complexity on `implementer-simple`: promote the tier to Medium (re-announcing `Tier:`) and escalate to `implementer-complex` rather than retrying with `implementer-simple`.
- Design flaw, risk, or contradictory evidence: `advisor`, given the digest (single diff pass by default; full three passes only for an advisor trigger other than a repeated failure). Reserve `explorer` for missing facts.
- Missing facts: one targeted `explorer` re-run, then the outer loop.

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

### Advisor triggers
Consult `advisor` for security boundaries, permissions, secrets, or destructive behavior; architecture changes with substantial compatibility or operational risk; difficult debugging; conflicting evidence; or an explicit user request. When unsure whether a trigger applies, consult it. Routine choices that follow established repository patterns and plain factual questions need no advisor.

### Exemptions
Implementers require a passing inline `explorer` review unless the orchestrator passes one of these markers instead. The implementer verifies each claim itself; if a claim fails, it stops and returns to the orchestrator.
- `simple: <reason>`: one or two files with exact scope (named files and approved change), clear requirements, no architectural, dependency, permission, secret, or security change, and low regression risk—including single-file docs or typo edits. The orchestrator has read the files itself and passes exact, uniquely matching search-and-replace blocks to `implementer-simple`. Git safeguards, Simple confirmation, and verification still apply.
- `workspace: <reason>`: every file, including local config, is outside all Git repositories (no `.git` in any ancestor directory), and the scope is exact (named files and approved changes). Routes to `implementer-simple` for simple localized edits (via exact search-and-replace blocks) or `implementer-complex` for multi-file/non-trivial changes. Open-ended workspace changes still need `explorer`. Git safeguards do not apply; verification still applies.
- `refresh: <repo path>`: only a reference refresh of one named repository where project rules define one. No edits, no branch changes.

### Rules
- **Tool gaps:** an agent that needs another agent or unavailable access stops the affected work and reports a **Tool gaps** entry: required capability, attempted action, exact error if any (secrets redacted), and action needed. The orchestrator launches additional agents and passes evidence between them.
- **Handoff:** agents report scope inspected, `file:line` references, findings, and uncertainty. Results are evidence, not approval; qualify negative findings by search scope. Every handoff states the task, the evidence version (commit and tree, or file hashes) it applies to, and the requested next action, keeping observations separate from unknowns and recommendations. Earlier-version evidence does not satisfy a later review after that file changes. For consequential decisions, the orchestrator inspects the underlying source itself rather than relying only on a summary or verdict. `Implementer done` is a status message, not proof; it must list changed files, exact commands run, exit results, and the tree or diff those checks evaluated.
- **Reuse:** continue an agent session within the same task and scope; start a fresh one when scope substantially changes. Use one implementer per repository per task; independent repositories may proceed in parallel for `implementer-complex`, while `explorer` and `implementer-simple` always run sequentially. Batch related lookups and pass existing evidence, known paths, and acceptance conditions along.
- **Failure:** if a subagent fails to start or its backing runtime is unavailable or times out, stop and ask the user how to proceed (for example, fix or start the backing service in `~/ai-agents`, or escalate to another named agent such as `implementer-complex`). Never silently substitute another agent or model.
- **Secret files:** inspect only non-secret config or schema examples; no agent reads, prints, or passes the contents of `.env*`, `*.pem`, `*.key`, `*credentials*`, `*secret*`, or token/vault output. To check staged or modified files for leaked secrets without printing values, run a read-only secret scanner (`gitleaks detect --no-git` or `trufflehog filesystem`) if installed; otherwise check filenames against the denylist and match high-signal patterns (`PRIVATE KEY|API_KEY|AWS_ACCESS_KEY_ID|ghp_|sk-|://[^/[:space:]]+:[^/[:space:]]+@`) with `grep -El` only (never printing matching lines). If a task needs secret values, stop and ask the user; if a secret is ever displayed, report it so the user can rotate it.
- **Simple/workspace handoff format:** Pass `Exemption`, `File` (with commit or hash), exact `Replace` / `With` blocks (must match uniquely), `Tests`, and `Stage`.

When evaluating routing or model changes, compare similar tasks by calls, billed usage, elapsed time, and failed checks or rework. Do not invent savings or automatically create a metrics log.
