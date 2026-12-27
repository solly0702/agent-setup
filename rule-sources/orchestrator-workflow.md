---
agents: [orchestrator]
---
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
| Complex | `explorer` review. The orchestrator writes the scope and architecture plan. `advisor` reviews it: architecture and feasibility passes in parallel, plus the adversary pass when the Workflow loop conditions apply, and the orchestrator resolves disagreements. The user approves the plan before the first Git-repository write. `implementer-complex` executes, then tests and checks run. `advisor` reviews the diff as a single diff-pass spawn (excluded from the 3-dispatch repair cap per Budget in `agent-routing`). The orchestrator evaluates, repeats only within Budget, and stops when acceptance criteria are met. |

**Phase 4, loops (Medium and Complex).** Every iteration has a specific objective, an identified failure or remaining work, a measurable success condition, and a bounded budget. Never repeat a failed approach without changing strategy. The caps in Budget (`agent-routing`) apply. If blocked, report the blocker; never claim completion.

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

**Inner loop (execution).** The active implementer runs test-and-fix within scope, within the per-check cap in Budget (`agent-routing`), and stops early if the same failure (`command` plus first error line) repeats. It returns a failure digest: failing command, first error line, last 20 lines of output, and what it tried. The orchestrator triages:
- Routine failure in scope: resume the same implementer session with a fix hint (counts as a dispatch under Budget).
- Capability limit or hidden complexity on `implementer-simple`: promote the tier to Medium (re-announcing `Tier:`) and escalate to `implementer-complex` rather than retrying with `implementer-simple`.
- Design flaw, risk, or contradictory evidence: `advisor`, given the digest (single diff pass by default; full three passes only for an advisor trigger other than a repeated failure). Reserve `explorer` for missing facts.
- Missing facts: one targeted `explorer` re-run, then the outer loop.

### Advisor triggers
Consult `advisor` for security boundaries, permissions, secrets, or destructive behavior; architecture changes with substantial compatibility or operational risk; difficult debugging; conflicting evidence; or an explicit user request. When unsure whether a trigger applies, consult it. Routine choices that follow established repository patterns and plain factual questions need no advisor.
