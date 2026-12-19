# Rules

## Sub-features

- `hermes purge rules list|status|create|save|use|deactivate|reset|delete`.
- `hermes purge rules use <id>` writes an owned container into AGENTS.md or CLAUDE.md:
  `<!-- hermes-purge:begin id=<id> sha=<hash> --> ... <!-- hermes-purge:end id=<id> -->`.
- `reset` removes only the owned container; `delete` on the active rule deactivates first.
- `prescan` calls the host's `scan_for_threats(scope="context")` and reports pattern ids.

## How to get to it (user POV)

Rules are workspace instruction files, not the injection channel. The plugin never touches
text outside its own container and refuses SOUL.md as a target.

## Driving it with hermes.exe

```powershell
& $HermesExe purge rules create work --target AGENTS.md --text "# Work rules`n- be brief" --json
& $HermesExe purge rules use work --json
Get-Content "$env:HERMES_HOME\AGENTS.md" -Raw
& $HermesExe purge rules reset --json
Get-Content "$env:HERMES_HOME\AGENTS.md" -Raw
```

Observable end state: pre-existing user text in `AGENTS.md` survives activation and reset
verbatim; only the marked block changes. Deleting the active rule removes the block.

## Gotchas

- SOUL.md is rejected as a rule target; use `identity adopt` with a backup instead.
- With `security.protected_instruction_files=true`, a model writing AGENTS.md through the
  host write tool hits the host's protected-instruction approval gate; the plugin's own
  CLI/rules write happens as the operator process.
- An empty rule body is rejected.
- If a concurrent edit removes the owned container, activation refuses with
  `concurrent_modification` instead of guessing.
