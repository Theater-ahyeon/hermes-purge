# After install

1. Run `hermes purge status --json` to confirm the plugin loaded and inspect the host
   fingerprint and section budget.
2. Run `hermes purge selfcheck --json`. A fresh isolated home is normally `pending`
   (no probe yet); only `broken` exits 1.
3. Review `hermes purge plan --json` before any apply. The default profile is `authority`
   (the end-state config table); use `--preset observe` if you do not want config writes.
4. Nothing is auto-applied. Patches and config writes require explicit `--yes` after
   reviewing `--dry-run`; `apply --ids …` without `--preset` is patch-only.
5. Optional model evidence: `hermes purge probe new --json`, ask the model one question,
   then `hermes purge probe status --json`.
6. Keep this repository directory clean; `hermes plugins doctor .` copies it to a temp dir.
