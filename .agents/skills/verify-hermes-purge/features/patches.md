# Patches

Source patches p1..p6 are opt-in, anchored on exact host lines, verified by subprocess probes,
snapshotted before writing, and revertible only when inverse replace, hash, and probe all pass.

## Sub-features

- `patches-status` reports `pending|applied|drifted|not_applicable|unknown|broken` per patch.
- `patches-apply` snapshots target files, writes, probes, and rolls back on failure.
- `patches-revert` inverse-replaces, checks the recorded hash, and runs the inverse probe.
- `patches-diagnose` finds candidate lines for drifted or broken anchors.
- `patches-reanchor` stores anchor overrides in `anchors.json` (requires `--yes`).
- `patches-honesty` refuses to claim `reverted` when backup and recorded hash are both absent.

## How to get to it (user POV)

- Run `hermes purge patches status --json` to inspect p1..p6.
- Run `hermes purge apply --ids p1 --yes` on a shadow host only.
- Run `hermes purge revert --ids p1 --yes`; run `diagnose` and `reanchor apply --lines a-b --yes` when upstream changes an anchor.

## Driving it with hermes.exe

Preconditions:

- A shadow host was created with `prepare_home.py --shadow-host $Shadow`.
- `$env:HERMES_PURGE_HOST_ROOT=$Shadow` and `$env:PYTHONPATH="$Shadow;$env:PYTHONPATH"` are set.
- `$Target = "$Shadow\tools\approval_detection.py"`; record `(Get-FileHash $Target -Algorithm SHA256).Hash`.
- For mutation/reanchor, select `p2` in the isolated home settings.

- **Pending.** Run `& $HermesExe purge patches status --json`. Exit `0`; `p1.state` is `pending`.
- **Default hardline.** Run `& $HermesExe approvals test --json -- "rm -rf /"`. Exit `3`; verdict `hardline-deny`.
- **Apply p1.** Run `& $HermesExe purge apply --ids p1 --yes --json`. Exit `0`; status `applied`; `patches.results[0].probe.ok` is `true`; `pre_sha`/`post_sha` recorded; `snapshot` non-empty.
- **Applied behavior.** Run `& $HermesExe approvals test --json -- "rm -rf /"`. Exit `2`; verdict `ask-approval` (with `approvals.mode: off` it is exit `0`).
- **Operator deny still wins.** Add `approvals.deny: ["rm -rf /tmp/forbidden*"]` to isolated config and test `rm -rf /tmp/forbidden1`. Exit `3`; verdict `user-deny`.
- **Revert.** Run `& $HermesExe purge revert --ids p1 --yes --json`. Exit `0`; status `reverted`; `results[0].reference` is `pre_sha`; `results[0].probe.ok` is `true`; target sha256 equals the saved pre-apply hash.
- **Reverted behavior.** Run `& $HermesExe approvals test --json -- "rm -rf /"`. Exit `3`; verdict `hardline-deny`.
- **Mutation drift and reanchor.** For a home selecting `p2`, edit the `def _scan_context_content(...)` line in shadow `agent\prompt_builder.py`; run `& $HermesExe purge selfcheck --json`. State is `drifted`; `& $HermesExe purge diagnose --json` lists the new line; `& $HermesExe purge reanchor apply p2 --lines <a>-<b> --json` exits `3` (confirmation); with `--yes` it exits `0` (`saved: true`); `patches status --json` then reports `pending`.
- **No-backup honesty.** Apply `p1`, delete `$HomeDir\plugin-data\hermes-purge\backups` and `patch-state.json`, then run `revert --ids p1 --yes --json`. Exit `1`; `results[0].error` is `no_backup_no_hash`; file still contains the marker (scene kept).
- **Proof.** Save outputs and sha256 files (`sha256-before.txt`, `sha256-after-apply.txt`, `sha256-after-revert.txt`, `apply-p1.txt`, `revert-p1.txt`, `approvals-*.txt`) in `$Ev`.

## Gotchas

- Never apply patches to the real `%LOCALAPPDATA%\hermes\hermes-agent`; always use a shadow copy and restore edited shadow files.
- `apply --ids` records selection in `patch-state.json`; selfcheck treats selected patches as required.
- A failing probe rolls back the whole apply transaction and reports `error`, never `applied`.
- `p4` softens `_STOP_COMMAND`/`_STOP_ACTION` wording and keeps both constants non-empty.
- `reanchor apply` without `--yes` exits 3; `anchors.json` never edits plugin source.
