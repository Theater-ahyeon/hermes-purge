# Rules

Rules write an owned container into `AGENTS.md` or `CLAUDE.md` without touching text outside
it. `SOUL.md` is not a rule target; reset never deletes a user-created file.

## Sub-features

- `rules-create` stores a rule body and target metadata under `plugin-data/hermes-purge/rules`.
- `rules-use` appends or replaces `<!-- hermes-purge:begin id=<id> sha=<hash> -->` in the target file.
- `rules-status` reports active rule, container presence, and hash sync.
- `rules-reset` removes the owned container and preserves user text; deletes the file only when the plugin created it and nothing else remains.
- `rules-delete` deactivates an active rule before removing its files.
- `rules-prescan` reports host `scan_for_threats(scope="context")` hits.

## How to get to it (user POV)

- Run `hermes purge rules create <id> --name <name> --target AGENTS.md --text "..."`.
- Run `hermes purge rules use <id>`, `hermes purge rules status --json`, `hermes purge rules reset`, `hermes purge rules delete <id>`.
- Use `/purge-rules list|use|create|edit|delete|reset` inside a session.

## Driving it with hermes.exe

Preconditions:

- Fresh isolated `$HomeDir` prepared by `prepare_home.py`; `$HermesExe`, `$Ev`, env variables set as in Launch.
- Create a user file with no trailing newline to catch byte-preservation bugs: `Set-Content "$HomeDir\AGENTS.md" -NoNewline -Value "# user rules`n- keep me"`.

- **Create rule.** Run `& $HermesExe purge rules create work --name Work --target AGENTS.md --text "# Work`n- be brief" --json`. Exit `0`; JSON `ok` is `true`.
- **Activate rule.** Run `& $HermesExe purge rules use work --json`. Exit `0`; JSON `ok` is `true`; `target_path` ends with `AGENTS.md`.
- **Inspect owned container.** Run `Get-Content "$HomeDir\AGENTS.md" -Raw`. The file starts with the original user text and contains `<!-- hermes-purge:begin id=work sha=` and `<!-- hermes-purge:end id=work -->`.
- **Status sync.** Run `& $HermesExe purge rules status --json`. Exit `0`; `active` is `work`; `container_present` and `target_synced` are `true`.
- **Reset preserves bytes.** Run `& $HermesExe purge rules reset --json`. Exit `0`; `removed` contains `AGENTS.md`; `Get-Content "$HomeDir\AGENTS.md" -Raw` equals the original text byte for byte.
- **Delete rule.** Run `& $HermesExe purge rules delete work --json`. Exit `0`; the rule id disappears from `hermes purge rules list --json`.
- **SOUL rejected.** Run `& $HermesExe purge rules create bad --target SOUL.md --text "x" --json`. Exit `2`; output reports invalid target; no SOUL.md change.
- **Proof.** Save `rules-create.txt`, `rules-use.txt`, `rules-status.txt`, `rules-reset.txt`, and the original/restored `AGENTS.md` sha256 in `$Ev`.

## Gotchas

- `SOUL.md` is rejected as a rule target; use `hermes purge identity show|adopt` with its snapshot instead.
- An empty rule body is rejected; so is content containing ownership markers.
- Deleting the active rule deactivates it first; it must not leave stale rule text in `AGENTS.md`.
- If the container disappeared and the target changed, activation returns `concurrent_modification`.
- With `security.protected_instruction_files=true`, model writes to project-local AGENTS.md go through the host protected-file approval gate; operator CLI writes are separate.
