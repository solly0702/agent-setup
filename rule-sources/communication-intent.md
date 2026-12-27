---
agents: [orchestrator, implementer-complex, advisor]
---
# Communicating Intent

Commits, PR descriptions, and review comments state two things, in this order:

1. Why: the problem, goal, or risk that prompted the change.
2. What: the concrete action taken to address it.

## Scope
- Commit messages: a subject line that names the change, then a body only when the why is not obvious from the subject.
- PR descriptions: lead with the problem or intent, then summarize what changed. Follow the `pr` skill for length and format.
- Review comments: state the concrete impact of the issue (the why), then the fix or suggestion (the what).
- Code comments: explain why only. Never restate what the code does.

## Proportionality
- Match length to the change. A one-line fix gets one line covering both why and what.
- Do not pad with background, recaps, or filler to satisfy this rule.
- Do not describe intent that is not evidenced by the task, issue, or code. If the reason is unknown, say so or ask rather than invent one.
