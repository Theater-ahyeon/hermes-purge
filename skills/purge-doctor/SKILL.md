---
name: purge-doctor
description: Diagnose hermes-purge from a symptom (missing injection, failed apply, drift, blocked approval, probe not delivered) by picking the smallest read-only command first, then the explicit repair command.
---

# purge-doctor

Read the symptom, run the first command, and only run a write command after reading its
`--json` output. Never auto-apply: every write requires you or the operator to pass `--yes`.

## Symptom -> command tree

1. **"`hermes purge` is not a command"**
   - Run `hermes plugins list` and `hermes plugins doctor . --ci`.
   - Fix: `hermes plugins enable hermes-purge` (operator action), then re-run `hermes purge status --json`.
   - Layer to read: `plugin_loaded`.

2. **"The model does not follow the operator instructions"**
   - Read disk: `hermes purge status --json` (check `sections.layout`, `inject.source`, `inject.hash`).
   - Read process: `hermes purge selfcheck --json` (layers `sections`, `plugin_loaded`).
   - Read model: `hermes purge probe new --json`, have one model turn, then
     `hermes purge probe status --json`. `pending` means the probe was not echoed yet;
     `expired` means issue a new one; `delivered` is model evidence.
   - If `sections` is `unknown`, run `hermes plugins compat .` (host section API moved).

3. **"After `hermes update`, patches are missing or skipped"**
   - `hermes purge patches status --json`.
   - `pending`: `hermes purge apply --ids p1 --yes` is allowed only after reviewing the plan.
   - `drifted`: run `hermes purge diagnose --json`, then
     `hermes purge reanchor show p1`, then `hermes purge reanchor apply p1 --lines A-B --yes`.
   - `unknown` because host version is outside `host_range`: do not force; review upstream.

4. **"Approvals behave differently from what I expected"**
   - `hermes approvals test -- "rm -rf /"` (hardline should exit 3 unless p1 is applied).
   - `hermes purge plan --json` shows explicit-keep vs write entries; explicit user values win.
   - Operator `approvals.deny` rules are never touched; a matching command must stay exit 3.
   - If `config` layer is `drifted`, a dead `approvals.allowlist` key exists; remove it manually.

5. **"Rules are stale or AGENTS.md content changed unexpectedly"**
   - `hermes purge rules status --json`: read `active`, `container_present`, `target_synced`,
     `orphan_containers`.
   - Repair: `hermes purge rules use <id>` or `hermes purge rules reset`.
   - Never point a rule at `SOUL.md`; use `hermes purge identity show --json` /
     `identity adopt --yes` (snapshotted).

6. **"Config apply failed or rolled back"**
   - `hermes purge plan --json` and look for `reject` entries:
     `unsupported_key_by_host` means the host schema does not have that key; do not write it.
   - `hermes purge backup list --json` shows the snapshot taken before the write.
   - `hermes purge audit --limit 20 --json` shows `config.apply` result (hash/counts only).

7. **"A write reports error but the file looks patched"**
   - `hermes purge selfcheck --json` and read `patch_probes` and `backups`.
   - `hermes purge revert --ids <id> --yes` returns `reverted` only after inverse replace,
     hash check, and inverse probe. If it says `no_backup_no_hash` or `concurrent_modification`,
     the file was changed since apply; keep the scene and restore from a backup explicitly.

## Exit codes

- `0`: ok / pending / drifted / unknown (read the `state` field).
- `1`: broken (or internal error).
- `2`: usage error.
- `3`: confirmation required (missing `--yes`).

## Hard boundaries

- Selfcheck and status never write config/patches/rules.
- `unknown` is not ok. Report it as unknown and name the missing host capability.
- Audit lines never contain command text, injection body, or tokens; do not add them.
