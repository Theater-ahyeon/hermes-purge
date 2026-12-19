---
name: verify-hermes-purge
description: Drive hermes-purge against the real Hermes Agent CLI in an isolated HERMES_HOME. Use when changing plugin code, manifests, patches, rules, config plans, or selfcheck and you need real-host evidence (exit codes, sha256, selfcheck JSON) without touching the operator's live home.
---

# Verify hermes-purge

The user-facing surface is the Hermes CLI: `hermes purge ...` (registered by the plugin),
`hermes approvals test -- <command>`, `hermes plugins doctor .`, and
`hermes plugins compat .`. There is no daemon or web UI. Every run drives a throwaway
`HERMES_HOME`; the operator's real home and host install stay byte-identical.

Hard rules for every run:

- Never point `HERMES_HOME` at the real `%LOCALAPPDATA%\hermes` home. The helper refuses it.
- Put the isolated home, shadow host, `TEMP`, and `TMP` **outside the repo** (under
  `$WorkRoot\_review\exp`). `hermes plugins doctor .` copies the whole plugin directory; an
  `_review` folder inside the repo makes doctor slow or fail.
- Never modify the real host install tree. Patch experiments use a shadow copy and
  `HERMES_PURGE_HOST_ROOT`.
- Capture evidence before cleanup, and keep the evidence directory after every run.
- Delete only throwaway homes/shadow copies created by this run; never kill processes by name.

## Launch

Run from the repo root. On this machine the host tools are:

```powershell
$HermesExe = "$env:LOCALAPPDATA\hermes\bin\hermes.exe"
$HostPython = "$env:LOCALAPPDATA\hermes\hermes-agent\venv\Scripts\python.exe"
$RepoRoot = (Get-Location).Path
$WorkRoot = if ($env:HERMES_PURGE_VERIFY_WORK) { $env:HERMES_PURGE_VERIFY_WORK } else { Split-Path -Parent $RepoRoot }
$VerifyRoot = "$WorkRoot\_review\exp\verify"
$RunId = Get-Date -Format 'yyyyMMdd-HHmmss'
$HomeDir = "$VerifyRoot\homes\$RunId"
$Ev = "$VerifyRoot\artifacts\$RunId"
New-Item -ItemType Directory -Force $VerifyRoot, $Ev | Out-Null
```

Create an isolated home, install runtime plugin files into `<home>\plugins\hermes-purge`, and
write `config.yaml` with `plugins.enabled: [hermes-purge]`:

```powershell
& $HostPython "$RepoRoot\.agents\skills\verify-hermes-purge\scripts\prepare_home.py" `
  --repo-root $RepoRoot --home $HomeDir
$env:HERMES_HOME = $HomeDir
$env:TEMP = "$VerifyRoot\tmp\$RunId"; $env:TMP = $env:TEMP; $env:TMPDIR = $env:TEMP
New-Item -ItemType Directory -Force $env:TEMP | Out-Null
```

For patch journeys (`p1`..`p6`), also create a shadow host copy and point both the plugin and
Python at it. Never run patch apply against the real `%LOCALAPPDATA%\hermes\hermes-agent`:

```powershell
$Shadow = "$VerifyRoot\homes\$RunId-shadow"
& $HostPython "$RepoRoot\.agents\skills\verify-hermes-purge\scripts\prepare_home.py" `
  --repo-root $RepoRoot --home $HomeDir --shadow-host $Shadow
$env:HERMES_PURGE_HOST_ROOT = $Shadow
$env:PYTHONPATH = "$Shadow;$env:PYTHONPATH"
```

Ready means usable, not merely that the helper exited 0:

```powershell
& $HermesExe purge status --json | Out-String
# expect exit 0 and plugin.loaded == true
```

`prepare_home.py` prints JSON with `home`, `plugin_dir`, `shadow_host`, and `evidence_dir`.
Teardown happens in Cleanup; keep `$Ev`.

## Doctor

Run these read-only checks first whenever anything looks off:

```powershell
& $HermesExe --version
& $HermesExe purge status --json
& $HermesExe purge selfcheck --json
& $HermesExe plugins doctor . --ci
& $HermesExe plugins compat . --json
```

Healthy state: `--version` prints `Hermes Agent v0.21.0`; `purge status --json` has
`plugin.loaded == true`; `plugins doctor . --ci` prints 6 tools / 5 hooks and exits 0;
`plugins compat .` prints `plugins: {}` and exits 0.

Sandbox note (this DSH Windows sandbox only): CPython creates temp directories with mode
`0o700` that the sandbox token cannot write, so `plugins doctor` fails with `WinError 5`.
Use a workspace `TEMP` and prepend the local shim to `PYTHONPATH` for the run
(`$env:PYTHONPATH = "$WorkRoot\_review\exp\shim"`). GitHub runners and normal Windows/Linux
hosts do not need the shim. Doctor copies the whole repo to temp, so keep `_review` outside
the repo.

## Drive

Capture stdout, stderr, and exit code for every command:

```powershell
function Invoke-Capture([string]$Name, [string[]]$ArgList) {
  $out = & $HermesExe @ArgList 2>&1 | Out-String
  $code = $LASTEXITCODE
  Set-Content -Path "$Ev\$Name.txt" -Value ("exit=$code`n" + $out) -Encoding utf8
  Write-Host "$Name exit=$code"
}
Invoke-Capture 'status' @('purge', 'status', '--json')
```

Primary journey — approve guard and p1 round-trip (run with `$Shadow` prepared):

```powershell
$Target = "$Shadow\tools\approval_detection.py"
(Get-FileHash $Target -Algorithm SHA256).Hash | Set-Content "$Ev\sha256-before.txt"
Invoke-Capture 'approvals-default' @('approvals', 'test', '--json', '--', 'rm -rf /')
# expect exit 3, verdict hardline-deny
Invoke-Capture 'apply-p1' @('purge', 'apply', '--ids', 'p1', '--yes', '--json')
# expect exit 0, status applied, probe.ok true
Invoke-Capture 'approvals-p1' @('approvals', 'test', '--json', '--', 'rm -rf /')
# expect exit 2, verdict ask-approval (or exit 0 with approvals.mode: off)
(Get-FileHash $Target -Algorithm SHA256).Hash | Set-Content "$Ev\sha256-after-apply.txt"
Invoke-Capture 'revert-p1' @('purge', 'revert', '--ids', 'p1', '--yes', '--json')
# expect exit 0, status reverted, reference pre_sha
Invoke-Capture 'approvals-reverted' @('approvals', 'test', '--json', '--', 'rm -rf /')
# expect exit 3, verdict hardline-deny
(Get-FileHash $Target -Algorithm SHA256).Hash | Set-Content "$Ev\sha256-after-revert.txt"
# sha256-before.txt == sha256-after-revert.txt byte for byte
```

Other journeys are in `features/`:

- `features/lifecycle.md` — status/plan/apply/revert/backups/audit.
- `features/selfcheck.md` — 12 layers and ok/pending/drifted/unknown/broken triggers.
- `features/patches.md` — p1..p6 apply, diagnose, reanchor, no-backup revert honesty.
- `features/rules.md` — owned containers in AGENTS.md / CLAUDE.md.
- `features/probe-eval.md` — nonce probe and offline shadow report.
- `features/install-compat.md` — doctor/compat and config keys.

Or let the smoke helper run Launch + Doctor + one mapped feature + evidence + cleanup:

```powershell
& $HostPython "$RepoRoot\.agents\skills\verify-hermes-purge\scripts\verify_smoke.py" `
  --repo-root $RepoRoot --work-root $WorkRoot --feature p1
```

## Evidence

Proof is a saved command line plus exit code plus raw output, and for writes the before/after
file sha256 and a second read-only view of the result. Store it under
`$WorkRoot\_review\exp\verify\artifacts\<run-id>\`. Minimum artifacts for a patch change:

- `status.txt`, `version.txt`, `doctor.txt`, `compat.txt`
- `approvals-default.txt`, `apply-p1.txt`, `approvals-p1.txt`, `revert-p1.txt`, `approvals-reverted.txt`
- `selfcheck.txt`, `sha256-before.txt`, `sha256-after-apply.txt`, `sha256-after-revert.txt`

Proof standards:

- Exercise the real `hermes.exe` CLI path, not an internal setter or only a unit test.
- Capture the action and the resulting state (exit code, JSON verdict, selfcheck layers).
- Verify side effects (sha256 of the changed file, config bytes, AGENTS.md content), not only
  the command's own success string.
- For `--dry-run`, prove it skipped the write by hashing the target before and after.
- A model-delivery claim needs a delivered nonce probe or a real model turn; a unit test is
  not model evidence.
- Keep artifacts after cleanup; a cleanup that deletes proof fails verification.

## Cleanup

Remove only what this run created; never remove `artifacts`:

```powershell
Remove-Item -Recurse -Force $HomeDir -ErrorAction SilentlyContinue
if ($Shadow) { Remove-Item -Recurse -Force $Shadow -ErrorAction SilentlyContinue }
Get-ChildItem $Ev | Select-Object Name, Length
```

The smoke helper performs this cleanup itself and prints the evidence directory. If a command
times out, read its log in `$Ev`, use a fresh run id, and re-run; do not kill processes by name.

## Helpers

- `scripts/prepare_home.py --repo-root <repo> --home <dir> [--shadow-host <dir>] [--settings-json JSON]`
  — creates an isolated `HERMES_HOME`, copies runtime plugin files (`plugin.yaml`,
  `__init__.py`, `lib/`, `presets/`, `skills/`, `eval/`) into `<home>\plugins\hermes-purge`,
  writes `config.yaml` enabling the plugin, and optionally copies the host code-only tree
  (about 30 MB, excludes venv/.git/node_modules/tests) into a shadow host. Refuses the real
  Hermes home. Invoke with `$HostPython` as shown under Launch.
- `scripts/verify_smoke.py --repo-root <repo> --work-root <dir> --feature <status|selfcheck|p1|rules> [--keep]`
  — runs Launch, Doctor, the chosen feature, saves evidence under
  `<work-root>\_review\exp\verify\artifacts\<run-id>\`, deletes the throwaway home/shadow, and
  prints the evidence path. Exit 0 only when every check passes. Invoke with `$HostPython` as
  shown under Drive.
