# agent-setup

Single-source compiler (`setup-agents.py`, Python 3.9.9 stdlib-only) that renders `agent-sources/*`, `rule-sources/*`, `skills/*`, `skills.yaml`, and `models.yaml` into OpenCode, Claude Code, Codex CLI, and Antigravity CLI configs.

## Governance

- **Tracked protected sources (user-applied patch only):** `agent-sources/*`, `rule-sources/*`, `setup-agents.py`, `models.yaml`, and `skills/*`.
- **Generated and installed outputs (never hand-edited by agents):** `/skills_index.md`, `/agy-default.zsh` (both gitignored at repo root), and installed harness directories under `$HOME` (`~/.config/opencode/`, `~/.claude/`, `~/.codex/`, `~/.gemini/config/`, `~/.agents/skills/`). The user regenerates them by running `./setup-agents.py`.
- **Agent-editable config:** `skills.yaml` stays editable for `/skills-index` updates.

## Agent Isolation

Always pass `--home <tmpdir>` when invoking `./setup-agents.py` so writes stay isolated inside a temporary directory and leave live `$HOME`, `skills_index.md`, and `agy-default.zsh` untouched.

## Verification

Run these commands in order after changes:

```sh
python3 -m unittest discover -s tests -v
./setup-agents.py --home /tmp/test-home
./setup-agents.py --home /tmp/test-home --check
```

Pass `--dry-run` with `--home /tmp/test-home` to preview planned writes without touching disk. Remove `/tmp/test-home` after testing.
