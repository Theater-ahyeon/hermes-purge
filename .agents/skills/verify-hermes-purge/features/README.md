# hermes-purge verification map

This directory is the maintained source for verifying the user-facing behavior of
hermes-purge. Read this index before driving the plugin, then use the matching feature file as
the recipe.

## Baseline preconditions

- Launch from the repo root with the Hermes CLI: `$HermesExe = "$env:LOCALAPPDATA\hermes\bin\hermes.exe"`.
- Use a throwaway `HERMES_HOME` prepared by
  `.agents\skills\verify-hermes-purge\scripts\prepare_home.py`; never the real
  `%LOCALAPPDATA%\hermes`.
- Keep homes, shadow hosts, `TEMP`, and `TMP` under `$WorkRoot\_review\exp` (outside the repo).
- Set `$env:HERMES_HOME`, `$env:TEMP`, `$env:TMP` for every child process.
- For patch features, prepare a shadow host and set both `HERMES_PURGE_HOST_ROOT` and
  `PYTHONPATH` to it; never patch the real host install.
- Run `hermes purge status --json` and require `plugin.loaded == true` before driving.
- Run `hermes plugins doctor . --ci` and `hermes plugins compat .` from the repo root.
- Do not drive an instance that was not prepared by this verification run.

## Driving conventions

- Start every recipe from a fresh isolated home unless its preconditions say otherwise.
- Treat every command as literal; keep quoted arguments and `--` separators unchanged.
- Use `hermes purge ... --json` for assertions and capture raw output plus exit code.
- Save evidence under `$WorkRoot\_review\exp\verify\artifacts\<run-id>\`; keep it after cleanup.
- Restore any shadow host edit before leaving the run; never edit the real host install.
- The smoke helper `scripts/verify_smoke.py` runs Launch + Doctor + one feature + cleanup.

## Proof and skip reporting

- Capture the action and the resulting state, not only the final screen or a success string.
- For writes, hash the target before and after and inspect the file or JSON on a second read.
- For `--dry-run`, hash the target before and after to prove no write happened.
- Record the feature ID and entry point with every artifact.
- Report an unreachable path with the attempted command and the unmet precondition.
- Do not report a skipped entry point as verified through a different path.

## Feature entry contract

Each feature file starts with an H1 title and one paragraph describing the user-visible
behavior. It then uses exactly four H2 sections in this order:

1. `Sub-features` lists short IDs with one line for each behavior.
2. `How to get to it (user POV)` lists every user entry point.
3. `Driving it with hermes.exe` starts with `Preconditions:` and uses labeled bullets that pair
   each user action with an exact command and observable result.
4. `Gotchas` lists traps that can waste or invalidate a verification run.

## Features

- [Lifecycle](lifecycle.md) — status, plan, apply, revert, backups, audit.
- [Selfcheck](selfcheck.md) — 12-layer selfcheck and state transitions.
- [Patches](patches.md) — p1..p6 apply, probe, diagnose, reanchor, revert.
- [Rules](rules.md) — owned containers in AGENTS.md / CLAUDE.md.
- [Probe and eval](probe-eval.md) — nonce delivery probe and offline shadow report.
- [Install and compat](install-compat.md) — doctor, compat, config keys.
