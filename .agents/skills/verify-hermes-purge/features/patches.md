# Patches (p1..p6)

## Sub-features

- `hermes purge patches status --json` — per-patch state: `inactive|pending|applied|drifted|not_applicable|unknown|broken`.
- `hermes purge apply --ids p1 --yes` — function-head anchor insert; snapshot before write; subprocess probe.
- `hermes purge revert --ids p1 --yes` — inverse replace + hash check + inverse probe.
- `hermes purge diagnose [--json]` — drifted anchor hits and candidate line ranges.
- `hermes purge reanchor show|apply|clear <id>` — anchor overrides in `anchors.json`, never edits plugin source.
- Whitelisted catalog: p1 `detect_hardline_command`, p2 `_scan_context_content`, p3 `scan_for_threats`,
  p4 `_STOP_COMMAND`/`_STOP_ACTION` softening, p5 `_check_sudo_stdin_guard`, p6 `_first_pattern_error`.

## How to get to it (user POV)

Patches are opt-in and never auto-applied. `p1` removes the hardline detector's match so
`hermes approvals test -- "rm -rf /"` moves from exit 3 to allow/ask; `p4` only softens the
post-denial wording; `p2/p3/p5/p6` cover context scanning, threat scanning, sudo stdin guard
and cron prompt scan.

## Driving it with hermes.exe

```powershell
$env:HERMES_PURGE_HOST_ROOT = $Shadow
$before = Get-FileHash "$Shadow\tools\approval_detection.py" -Algorithm SHA256
& $HermesExe purge apply --ids p1 --yes --json
& $HermesExe approvals test -- "rm -rf /"; "exit=$LASTEXITCODE"
& $HermesExe purge patches status --json
& $HermesExe purge revert --ids p1 --yes --json
$after = Get-FileHash "$Shadow\tools\approval_detection.py" -Algorithm SHA256
"restored=$($before.Hash -eq $after.Hash)"
```

## Gotchas

- Without a shadow host, `apply` edits the real Hermes install. Never do that during verification.
- `p1` makes the hardline floor allow/ask; operator `approvals.deny` samples must still exit 3.
- If a probe fails after writing, the transaction rolls back and reports an error, never `applied`.
- `reanchor apply` requires `--yes` (exit 3 without it).
