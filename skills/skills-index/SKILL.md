---
name: skills-index
description: Regenerate ~/ai-agents/skills_index.md from ~/ai-agents/skills/* and help edit ~/ai-agents/skills.yaml. Invoke with /skills-index.
disable-model-invocation: true
---

# skills-index

Refresh the local skills catalog and edit `~/ai-agents/skills.yaml`.

## Steps

1. Refresh the index: run `~/ai-agents/setup-agents.py --skills-index`.
2. Read `~/ai-agents/skills_index.md` and `~/ai-agents/skills.yaml`.
3. Filter and select skills with the user, then update `~/ai-agents/skills.yaml` (`agents:` bindings and `skills:` overrides):
   - Set `targets: claude` on skills that only apply to Claude Code.
   - Keep each Claude Code subagent's `agents:` list to 0–5 skills, because Claude Code preloads full `SKILL.md` bodies for subagent `skills:`.
   - Enable slash-only (`disable-model-invocation: true`) or heavy on-demand skills via `skills.<name>.enabled: true` rather than `agents:`.
4. Preview changes with `~/ai-agents/setup-agents.py --prune --dry-run`.
5. Ask for user confirmation, then apply with `~/ai-agents/setup-agents.py --prune`.
