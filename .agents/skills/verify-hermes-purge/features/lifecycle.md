# Lifecycle

Operators inspect plugin state, preview a config plan, apply an explicit profile or patches,
revert patches, and review backups and the audit trail. Every write requires `--yes` and is
reported only after verification.

## Sub-features

- `lifecycle-status` prints host fingerprint, rendered sections, inject source, rules, patches, and probe state.
- `lifecycle-plan` previews config keys with `write` / `noop` / `explicit-keep` / `reject` actions.
- `lifecycle-apply` applies a config preset and/or patch ids with snapshot + readback + probe.
- `lifecycle-revert` inverse-replaces patches with hash and probe verification.
- `lifecycle-backup` lists or verifies content-addressed snapshots.
- `lifecycle-audit` tails hash/count-only audit events.

## How to get to it (user POV)

- Run `hermes purge status --json` from any session with the plugin enabled.
- Run `hermes purge plan --preset observe|authority --json` and review the entries before writing.
- Run `hermes purge apply [--dry-run] [--ids p1,p5] [--preset …] --yes` only after reviewing.
- Run `hermes purge revert --ids … --yes`, `hermes purge backup list --json`, `hermes purge audit --limit 20 --json`.

## Driving it with hermes.exe

Preconditions:

- `$HomeDir`, `$Ev`, `$HermesExe`, and environment variables are set as in Launch.
- For apply/revert of `p1`, a shadow host is prepared and `$env:HERMES_PURGE_HOST_ROOT=$Shadow` plus `$env:PYTHONPATH="$Shadow;$env:PYTHONPATH"` are set.
- No patch is currently applied to the target file.

- **Status.** Confirm the plugin loaded. Run `& $HermesExe purge status --json`. Exit code `0`; JSON `plugin.loaded` is `true`; `host` shows `Hermes Agent v0.21.0`.
- **Preview plan.** See what authority would change. Run `& $HermesExe purge plan --preset authority --json`. Exit `0`; `entries` include `write` keys and `approvals.deny` as `explicit-keep` (or `noop` when absent).
- **Dry run changes nothing.** Hash config, run dry-run, hash again. Run `(Get-FileHash "$HomeDir\config.yaml" -Algorithm SHA256).Hash`, then `& $HermesExe purge apply --preset authority --dry-run --json`, then the hash again. JSON `status` is `dry_run`; both hashes match.
- **Apply requires confirmation.** Run `& $HermesExe purge apply --ids p1 --json` without `--yes`. Exit code `3`; JSON `status` is `confirmation_required`; target file unchanged.
- **Apply p1.** Run `& $HermesExe purge apply --ids p1 --yes --json`. Exit `0`; JSON `status` is `applied`; `patches.results[0].probe.ok` is `true`; `snapshot` is non-empty.
- **Revert p1.** Run `& $HermesExe purge revert --ids p1 --yes --json`. Exit `0`; JSON `status` is `reverted`; `results[0].reference` is `pre_sha`; target sha256 matches the pre-apply hash.
- **Backups.** Run `& $HermesExe purge backup list --json`. Exit `0`; `backups` contains the snapshot id from apply; `usage.total_bytes` > 0.
- **Audit trail.** Run `& $HermesExe purge audit --limit 20 --json`. Exit `0`; events include `patch.apply` and `patch.revert`; no raw command text or patch source appears in the file.
- **Proof.** Save each command with `Invoke-Capture` into `$Ev` (`status.txt`, `plan.txt`, `apply-dry-run.txt`, `apply-p1.txt`, `revert-p1.txt`, `backup-list.txt`, `audit.txt`) and keep `$Ev` after cleanup.

## Gotchas

- The host reserves `--profile` globally; use `--preset` for the config plan profile.
- `apply`, `revert`, `backup restore`, `backup prune`, `identity adopt`, `uninstall`, and `reanchor apply` exit `3` without `--yes`.
- Never run patch apply against the real host install; use a shadow host prepared by `prepare_home.py`.
- `revert` refuses with `concurrent_modification` if the target changed since apply; inspect rather than forcing.
- Audit never stores raw commands, injection bodies, or tokens; only hashes and counts.
