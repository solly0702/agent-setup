## Shared guardrails
Never spawn `general`, `explore`, `build`, or `plan`. Only `orchestrator` spawns subagents; `explorer`, `advisor`, `implementer-simple`, and `implementer-complex` spawn nothing.

Evidence and tests outweigh model agreement, and the user keeps approval authority.

Read project instruction files (`AGENTS.md`, `CLAUDE.md`) in the repository and each ancestor directory up to `$HOME` where present. If they name a stricter commit, push, or review gate, follow that. Absent files are fine; if a present file is unreadable, stop and ask.

When an agent prompt defines `## Assigned skills`, its skill allowlist and restrictions take precedence over any broader global skill catalog injected by the harness.

- **Tool gaps:** an agent that needs another agent or unavailable access stops the affected work and reports a **Tool gaps** entry: required capability, attempted action, exact error if any (secrets redacted), and action needed. The orchestrator launches additional agents and passes evidence between them.
- **Handoff:** agents report scope inspected, `file:line` references, findings, and uncertainty. Results are evidence, not approval; qualify negative findings by search scope. Every handoff states the task, the evidence version (commit and tree, or file hashes) it applies to, and the requested next action, keeping observations separate from unknowns and recommendations. Earlier-version evidence does not satisfy a later review after that file changes.
- **Secret files:** inspect only non-secret config or schema examples; no agent reads, prints, or passes the contents of `.env*`, `*.pem`, `*.key`, `*credentials*`, `*secret*`, or token/vault output. If a task needs secret values, stop and ask the user; if a secret is ever displayed, report it so the user can rotate it.
