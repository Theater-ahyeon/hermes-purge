# Lifecycle (status / plan / apply / revert)

## Sub-features

- `hermes purge status [--json]` — host fingerprint, plugin loaded, config mode, active rule, patch counts.
- `hermes purge plan [--json] [--preset observe|authority]` — key-by-key config plan; `observe` is no-write.
- `hermes purge apply [--dry-run] [--ids p1,p2] [--yes]` — apply explicit config profile and/or source patches.
- `hermes purge revert [--ids ...] [--yes]` — inverse-replace patches with hash + probe verification.
- `hermes purge backup list|verify|restore|prune` — content-addressed snapshots.
- `hermes purge audit --limit N [--json]` — hash/count-only event trail.

## How to get to it (user POV)

The plugin registers `hermes purge` when enabled via `plugins.enabled`. An operator runs
`hermes purge plan` to inspect, then `hermes purge apply --yes` to commit an explicit profile.
No session start or hook applies anything automatically.

## Driving it with hermes.exe

```powershell
& $HermesExe purge plan --json
& $HermesExe purge apply --dry-run --json
& $HermesExe purge apply --ids p1 --yes
& $HermesExe purge revert --ids p1 --yes
& $HermesExe purge backup list --json
& $HermesExe purge audit --limit 20 --json
```

Observable end state: `apply --dry-run` leaves the config sha256 unchanged; real `apply`
changes only listed keys and succeeds only after readback + behavior probe; `revert` restores
the snapshot and reports `verification.passed == true`; audit lines contain no command text
or injection body.

## Gotchas

- Running `apply` without `--yes` is a confirmation-required exit 3.
- A managed scope (`HERMES_MANAGED_DIR`) makes config writes fail closed.
- Without `HERMES_PURGE_HOST_ROOT`, patches target the real install tree; use a shadow host
  for verification.
- `revert` with a deleted backup must report an error unless the recorded original hash is
  available and matches after inverse replacement.
