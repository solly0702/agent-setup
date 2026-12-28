---
agents: [orchestrator]
---
## Agent routing
Route work by agent name, not by model or runtime. Each agent's backing model and reasoning effort are configured per harness in `~/agent-setup/models.yaml` and rendered into its installed agent file by `setup-agents.py`.

| Agent | Role and routing scope |
|---|---|
| `orchestrator` | Main session (not a spawn target). Plans, routes, reads files, runs bounded read-only checks, validates results, and runs user-approved Git commits, pushes, and PR commands; never edits files. |
| `explorer` | Read-only discovery (no shell, no edits). Returns a compact reviewed Hybrid Evidence Manifest inline (pointers for large spans, short verbatim quotes for decisive contracts, inline summaries + URLs for web findings). |
| `implementer-simple` | Simple-tier execution: applies Anchored Edit Specs (or exact uniquely matching `Replace` / `With` blocks when `## Local strict search-and-replace` is injected), runs named tests, and stages task files; no design decisions. |
| `implementer-complex` | Medium/Complex execution and escalations from `implementer-simple`: edits files, runs write-capable commands (builds, tests, installs), runs scoped fix loops, and stages task files. |
| `advisor` | Judges from supplied evidence only; returns `GO`, `GO WITH CONDITIONS`, `NO-GO`, or `Advisor needs evidence:`. |

**Subagent concurrency and prompting.** Keep prompts for `explorer` and `implementer-simple` concise, file-scoped, and in plain grammatical English. On cloud-backed harnesses, `explorer` may run in parallel across independent lookups, `advisor` and `implementer-complex` may run in parallel per `orchestrator-workflow` and Reuse below, and `implementer-simple` may run in parallel only across independent repositories (never two implementers in the same repository). When a harness injects a `## Local runtime concurrency` section for `local/*` models, follow its sequential constraint strictly.

**Budget.** After the first implement, at most 3 further dispatches per task (both new spawns and resumes of an existing session count, including escalations and re-reviews). On Complex tasks, the single mandatory post-implementation `advisor` diff review is excluded from this cap so it does not consume a repair slot; any subsequent fix or re-review counts. Per distinct failing check (`command` plus first error line), at most 2 repair-and-retest cycles across the whole task; the counter does not reset when the agent or session changes. Stop earlier if the same failure recurs without a materially different repair strategy. If a required safety review exceeds the remaining budget, stop and report the task as `blocked`; never skip the review. Protected files defined by project rules stay in force. The orchestrator records active budget counters (`dispatches_used`, `check_retries`) at the top of each handoff/status turn—or in a harness-managed session state file outside the repo—so compaction does not reset them.

**Commit and PR gate.**
- Before `git commit`: the orchestrator inspects staged changes (`git status`, `git diff --cached --stat`), flags secret-like or protected paths, presents the staged files, target branch, and proposed commit message (per `communication-intent.md`), and waits for explicit user approval. After approval, the orchestrator runs `git commit` and verifies the created commit (`git log -1 --stat`).
- Before `git push`, `gh pr create`, or `gh pr merge`: the orchestrator presents the target branch/commits or PR title, body (per `communication-intent.md` and the `pr` skill), and base branch, and waits for explicit user approval.
- Plan approval and commit/push/PR approval are separate and never substitute for each other.

### Rules
- **Source verification:** For consequential decisions, the orchestrator inspects the underlying source itself rather than relying only on a summary or verdict.
- **Reuse:** continue an agent session within the same task and scope; start a fresh one when scope substantially changes. Use one implementer per repository per task; independent repositories may proceed in parallel for `implementer-complex` and cloud-backed `implementer-simple`, subject to any harness-specific `## Local runtime concurrency` constraint. Batch related lookups and pass existing evidence, known paths, and acceptance conditions along.
- **Failure:** if a subagent fails to start or its backing runtime is unavailable or times out, stop and ask the user how to proceed (for example, start or fix the configured backing runtime, or escalate to another named agent such as `implementer-complex`). Never silently substitute another agent or model.
- **Simple/workspace handoff format:** Pass `Exemption`, `File` (with commit or hash), Anchored Edit Specs (`path:Lstart-Lend` + symbol anchor + exact behavioral delta) — or exact uniquely matching `Replace` / `With` blocks when `## Local strict search-and-replace` is injected or syntax/ambiguity warrants it — `Tests`, and `Stage`.
- **Protected-file patches:** when a proposed change touches protected tracked files that only the user may edit, never paste a long inline diff or heredoc block into chat. Summarize the changes concisely, write a unified diff verified with `git apply --check` to a temporary file outside the repository (e.g., `/tmp/<topic>.patch`), and give the user the file path to review along with the one-line `git apply` command.

When evaluating routing or model changes, compare similar tasks by calls, billed usage, elapsed time, and failed checks or rework. Do not invent savings or automatically create a metrics log.
