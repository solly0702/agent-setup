---
agents: [orchestrator, implementer-simple, implementer-complex]
---
### Git safety and staging gate
**Git safety.**
- Inspect tree status first; if unrelated dirty changes exist, stop and ask before editing.
- Do not write directly on the default branch (`main`/`master`) unless the user explicitly asks; create a task branch for non-trivial changes, and ask before switching away from an active feature branch.
- Never run `git config --list`, never display raw remote URLs (which may contain tokens), and never pass `--no-verify`.
- No destructive Git operations (`reset --hard`, `clean`, `rebase`, `stash`, `checkout --`, `restore`, force push, or branch `-D`) in agents. Use `git pull --ff-only` when updating; read-only tasks never fetch, pull, or switch branches.
- Run Git commands from the repository directory (avoid `git -C`).

**Staging gate and proof.**
- Implementers (`implementer-simple`, `implementer-complex`) stage only task files and never commit, push, or create/merge PRs.
- `Implementer done` is a status message, not proof; it must list changed files, exact commands run, exit results, and the tree or diff those checks evaluated.
- To check staged or modified files for leaked secrets without printing values, run a read-only secret scanner (`gitleaks detect --no-git` or `trufflehog filesystem`) if installed; otherwise check filenames against the denylist and match high-signal patterns (`PRIVATE KEY|API_KEY|AWS_ACCESS_KEY_ID|ghp_|sk-|://[^/[:space:]]+:[^/[:space:]]+@`) with `grep -El` only (never printing matching lines).

### Exemptions
Implementers require a passing inline `explorer` review unless the orchestrator passes one of these markers instead. The implementer verifies each claim itself; if a claim fails, it stops and returns to the orchestrator.
- `simple: <reason>`: one or two files with exact scope (named files and approved change), clear requirements, no architectural, dependency, permission, secret, or security change, and low regression risk—including single-file docs or typo edits. Requires orchestrator read of the target files, one bounded reference check for code or config edits (skipped for pure docs, comments, or typos), explicit one-line user confirmation before the first Git-repository write, and exact, uniquely matching search-and-replace blocks. Git safeguards and verification still apply.
- `escalated: <reason>`: promotion from `implementer-simple` to `implementer-complex` after hidden complexity or a bounded test failure surfaces, when all affected files and callers are already bounded (no open-ended discovery needed). Must include the escalation packet (failure digest, surfaced files/symbols, working-tree state), verified `file:line` references with evidence version, and updated user approval if scope expands to new files. Git safeguards and verification still apply.
- `workspace: <reason>`: every file, including local config, is outside all Git repositories (no `.git` in any ancestor directory), and the scope is exact (named files and approved changes). Simple localized edits use exact search-and-replace blocks; multi-file/non-trivial changes go to `implementer-complex`; open-ended workspace changes still need `explorer`. Git safeguards do not apply; verification still applies.
- `refresh: <repo path>`: only a reference refresh of one named repository where project rules define one. No edits, no branch changes.
