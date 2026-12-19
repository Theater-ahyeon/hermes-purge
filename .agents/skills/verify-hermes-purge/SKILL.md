---
name: verify-hermes-purge
description: Drive hermes-purge against the real Hermes Agent CLI in an isolated HERMES_HOME. Use when changing plugin code, manifests, patches, rules, config plans, or selfcheck and you need real-host evidence (exit codes, sha256, selfcheck JSON) without touching the operator's live home.
---

# Verify hermes-purge

The user-facing surface is the Hermes CLI: `hermes purge ...` (registered by the plugin),
`hermes approvals test -- <command>`, `hermes plugins doctor .`, and
`hermes plugins compat .`. The plugin itself has no daemon or web UI. All verification runs
in a throwaway `HERMES_HOME` so the operator's real home and host install stay byte-identical.

Hard rules for every run:

- Never point `HERMES_HOME` at the real `%LOCALAPPDATA%\hermes` home. The helper refuses it.
- Set `TEMP`/`TMP` inside the workspace (`_review\exp\tmp\...`); the sandbox denies `C:\...\Temp`.
- Never modify the real host install tree. For patch experiments use a shadow copy
  (`--shadow-host` or an existing copy) and set `HERMES_PURGE_HOST_ROOT` to it.
- Keep the evidence directory after cleanup. Delete only the throwaway home.

## Launch

Prerequisites on this machine:

```powershell
$HermesExe = "$env:LOCALAPPDATA\hermes\bin\hermes.exe"
$HostPython = "$env:LOCALAPPDATA\hermes\hermes-agent\venv\Scripts\python.exe"
$RepoRoot = (Get-Location).Path   # run from the hermes-purge repo root
```

Create an isolated home and install the plugin into it. The helper copies only runtime
files (`plugin.yaml`, `__init__.py`, `lib/`, `presets/`, `skills/`, `eval/`) and writes
`plugins.enabled`, so the plugin loads through real host discovery:

```powershell
$HomeDir = "$RepoRoot\_review\exp\verify\home-01"
& $HostPython "$RepoRoot\.agents\skills\verify-hermes-purge\scripts\prepare_home.py" `
  --repo-root $RepoRoot --home $HomeDir
$env:HERMES_HOME = $HomeDir
$env:TEMP = "$RepoRoot\_review\exp\tmp\verify"; $env:TMP = $env:TEMP
New-Item -ItemType Directory -Force $env:TEMP | Out-Null
```

If you will apply source patches (`p1`..`p6`), also create/reuse a shadow host and point the
plugin at it. Never run patch apply against the real `%LOCALAPPDATA%\hermes\hermes-agent`:

```powershell
$Shadow = "$RepoRoot\_review\exp\verify\host-shadow"
& $HostPython "$RepoRoot\.agents\skills\verify-hermes-purge\scripts\prepare_home.py" `
  --repo-root $RepoRoot --home $HomeDir --shadow-host $Shadow
$env:HERMES_PURGE_HOST_ROOT = $Shadow
```

`prepare_home.py` prints a JSON object with `home`, `plugin_dir`, `shadow_host`, and
`evidence_dir`. Create `evidence_dir` once per run.

## Doctor

Run this read-only check before blaming the plugin:

```powershell
& $HermesExe --version
& $HermesExe purge status --json
& $HermesExe purge selfcheck --json
& $HermesExe plugins doctor . --ci
& $HermesExe plugins compat . --json
```

Healthy state: `--version` prints `Hermes Agent v0.21.0`; `purge status --json` returns a JSON
object with `plugin.loaded == true`; `plugins doctor . --ci` and `plugins compat .` exit 0.

## Drive

Always capture stdout, stderr, and `$LASTEXITCODE` into the evidence directory:

```powershell
$Ev = "$RepoRoot\_review\exp\verify\artifacts\run-01"
New-Item -ItemType Directory -Force $Ev | Out-Null
function Save-Evidence($name, $cmd) {
  $out = & pwsh -NoProfile -Command $cmd 2>&1 | Out-String
  $code = $LASTEXITCODE
  Set-Content -Path "$Ev\$name.txt" -Value ("exit=$code`n" + $out) -Encoding utf8
  Write-Host "$name exit=$code"
}
Save-Evidence "status" '& $env:HERMES_BIN purge status --json'
```

Set `HERMES_BIN=$HermesExe` for those subprocesses. Core journeys:

1. Approval guard and p1 round-trip:
   - `hermes approvals test -- "rm -rf /"` must exit 3 by default.
   - `hermes purge apply --ids p1 --yes` against the shadow host; repeat the test: exit 2 or 0.
   - `hermes purge revert --ids p1 --yes`; repeat: exit 3 again.
   - sha256 the shadow host files before apply, after apply, and after revert; after revert
     they must equal the pre-apply hashes byte for byte.
2. Selfcheck states: `hermes purge selfcheck --json` returns one of
   `ok|pending|drifted|unknown|broken`; only `broken` exits 1. Trigger each state as described
   in `features/selfcheck.md`.
3. Mutation drift: edit the shadow host fixture anchor (e.g. change
   `def detect_hardline_command` signature) and confirm selfcheck reports `drifted`, not
   `applied`. Restore from a fresh copy afterwards.
4. Doctor/compat: `hermes plugins doctor . --ci` and `hermes plugins compat .` both exit 0
   from the repo root.

## Evidence

A proof is a saved command line, its exit code, and its raw output, plus file hashes where a
write happened. Store it under `_review\exp\verify\artifacts\<run>\`. Minimum for any change:

- `approvals-default.txt`, `approvals-p1.txt`, `approvals-reverted.txt`
- `selfcheck-*.json`
- `doctor.txt`, `compat.txt`
- `sha256-before.txt`, `sha256-after-apply.txt`, `sha256-after-revert.txt`

Do not claim success from a unit test alone when the change touches CLI registration, host
imports, patch anchors, or config writes. Do not trust `applied` strings without re-reading
the file or running the behavior probe.

## Cleanup

Remove only the isolated home after copying evidence out; never remove `_review\exp\verify\artifacts`.
Do not kill processes by name. If a command times out, read its log in `evidence_dir` and
re-run with a fresh home name.

## Helpers

- `scripts/prepare_home.py --repo-root <repo> --home <dir> [--shadow-host <dir>]`:
  creates an isolated HERMES_HOME, copies runtime plugin files into `<home>\plugins\hermes-purge`,
  writes `config.yaml` with `plugins.enabled: [hermes-purge]`, optionally copies the host
  code-only tree (about 30 MB; excludes venv/.git/node_modules/tests) into a shadow host.
  Invoke it with the host venv python shown under Launch.
