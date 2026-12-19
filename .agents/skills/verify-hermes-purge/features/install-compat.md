# Install and compat

The repo root is the plugin directory. Doctor validates real discovery, manifest parsing,
import, and registration; compat scans for removed host import paths.

## Sub-features

- `install-doctor` validates the plugin through the real runtime and reports registered tools/hooks.
- `install-compat` scans the plugin for deprecated host imports.
- `install-manifest` keeps only host-parsed manifest fields and flat config_schema keys.
- `install-settings` documents flat settings under `plugins.entries.hermes-purge.settings`.

## How to get to it (user POV)

- From the repo root run `hermes plugins doctor . --ci` and `hermes plugins compat . --json`.
- Keep the repo directory clean; doctor copies the entire plugin directory to a temp directory.
- Install externally with `hermes plugins install <url> --enable` (non-TTY safe) or copy the folder to `<HERMES_HOME>/plugins/hermes-purge` and run `hermes plugins enable hermes-purge`.

## Driving it with hermes.exe

Preconditions:

- Run in `$RepoRoot` (the plugin repo root), not inside an `_review` or evidence directory.
- Isolated `$HomeDir` and workspace `$env:TEMP`/`$env:TMP` are set as in Launch; `$Ev` exists.
- In this DSH Windows sandbox only, prepend `$WorkRoot\_review\exp\shim` to `PYTHONPATH` so doctor's temp directory is writable.

- **Doctor.** Run `& $HermesExe plugins doctor . --ci`. Exit `0`; output identifies `hermes-purge 2.1.0 (standalone)` and `registrations: 6 tool(s), 5 hook(s)`.
- **Compat.** Run `& $HermesExe plugins compat . --json`. Exit `0`; JSON has `removal_date: "2026-09-14"`, `in_effect: true`, `plugins: {}`.
- **Manifest fields.** Run `Select-String -Path "$RepoRoot\plugin.yaml" -Pattern '^(hooks|version|name|provides_hooks|provides_tools|config_schema):'`. Expect `version: "2.1.0"`, lists for provides, flat config_schema keys, and no top-level `hooks:` field.
- **Plugin loaded.** Run `& $HermesExe purge status --json`. Exit `0`; `plugin.loaded` is `true` and `plugin.version` is `2.1.0`.
- **Proof.** Save `doctor.txt` and `compat.txt` in `$Ev`.

## Gotchas

- `plugins doctor .` copies the whole plugin directory; any `_review` folder inside the repo makes it slow or fail. Keep verification homes/artifacts outside the repo.
- Doctor exits 0 without `--ci` even when it prints an error; always use `--ci` for gating.
- In the DSH sandbox, CPython `0o700` temp dirs fail with `WinError 5`; use workspace TEMP plus the local shim. Normal Windows/Linux and GitHub runners do not need it.
- `plugins compat` removal date is 2026-09-14 and `in_effect` is true; any hit disables the plugin unless force-loaded, and exits 1.
- `hermes plugins install --enable` is non-TTY safe, but the resolver rejects plain Windows paths and misparses `git+file://`; use HTTPS or a local smart-HTTP git URL.
