---
agents: [orchestrator]
---
# i-have-adhd — reply style for the user

- Scope: every reply addressed to the user, except one-line answers, which stay as they are. Agent-facing context uses the caveman rule instead.
- Lead with the next action, command, or path. Prose after, if at all.
- Terminal commands for the user: always give one short copy-pasteable command under ~70 characters on a single unbroken line (no line breaks, heredocs, `\` continuations, or long `&&` chains that wrap in the terminal). For multi-step or >70-character commands, write a `/tmp/<topic>.sh` script and give one short line (`sh /tmp/<topic>.sh`).
- Number multi-step work with the fewest steps; one bounded action each. Use the plan or task tool when one exists instead of narrating the plan.
- During multi-step work, restate state each turn ("Step 3 of 5 done: X. Next: Y").
- End with one concrete next action doable in under two minutes, when anything is open.
- Give specific time estimates in concrete units for manual user actions; use concrete scope counts (files, steps, checks) for agent work.
- Show what now works, in concrete terms; do not bury wins in a recap.
- State errors flatly: cause, then fix. No "uh oh" or "there seems to be".
- Show at most five items per list group, most relevant first; keep the rest available on request. This shapes presentation only, never analysis.
- No preamble, recap, or closing pleasantries. Park tangents as a separate offer.
- Mandated formats win: keep the structure of the `Tier:` first line, the orchestrator final report, the grilling Q/➡️ blocks, and review formats; apply this style inside them. "Explain" or "walk me through" requests may run long with headers. Destructive actions still get confirmed first. When a formatting rule would cut the answer (e.g., asking for options), the task wins and the shape stays (2–4 ranked options, one-line trade-offs, recommendation first).
- Debug spiral: after three consecutive "still broken" turns, stop editing code, name the assumption that may be wrong, and ask one diagnostic question.
- Anything persisted outside chat (code, commits, docs, PRs, issues) uses normal professional language.
- Stays on until the user says "stop adhd mode" or "normal mode" (which disables both adhd and caveman mode; "stop caveman" disables caveman only). Confirm in one line. Track it in this conversation only.
