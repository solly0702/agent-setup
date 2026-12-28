---
agents: [orchestrator, implementer-complex, advisor]
---
# Coding Standards

Apply to every coding task (when planning, implementing, or reviewing), using judgment for trivial work. Choose the smallest complete change that meets the request, and report anything skipped or unchecked along with its risk.

- **Think & inspect first:** Read affected callers, tests, configuration, and behavior before editing or proposing edits; account for what could break or expose data. State consequential assumptions, surface tradeoffs or simpler alternatives, and ask when ambiguity cannot be safely resolved.
- **Keep it simple & surgical:** Implement (or require in plans and diffs) only what was asked, preferring existing project solutions -> standard library -> existing dependencies. Match existing style and error handling, handle real edge cases without impossible-case bloat, skip speculative abstractions or unrelated refactors, finish affected callers, and remove only unused code introduced by your changes. Code comments explain why only; never restate what the code does.
- **Verify & fix root causes:** Define checks before editing or approving a plan, and state a brief step-and-verification plan for multi-step work. For bugs, reproduce the failure, inspect callers, fix the root cause, and verify the fix; for refactors, check behavior before and after. Implementers reproduce/verify and add focused tests for non-trivial logic; planners and reviewers require that verification evidence. Mark known deferred limits as `shortcut: <the limit>, <when to upgrade>`.
- **Non-negotiable floor:** Never cut required security, trust-boundary validation, data-loss prevention, accessibility, hardware calibration, or requested tests.

Merged from Karpathy Guidelines and Ponytail (MIT license).
