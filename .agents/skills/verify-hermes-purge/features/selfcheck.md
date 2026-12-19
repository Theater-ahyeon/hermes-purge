# Selfcheck

## Sub-features

- `hermes purge selfcheck --json` — 12 layers: host, plugin_loaded, compat, sections, config,
  patches, patch_probes, rules, backups, locks, audit, model_delivery.
- Every layer carries `{id, title, state, applied, required, detail, hint}`; `unknown` is never
  folded into `ok`.
- Exit code is 1 only when the aggregate state is `broken`; `ok|pending|drifted|unknown` exit 0.
- `hermes purge doctor` is the compact verdict view.

## How to get to it (user POV)

Run `hermes purge selfcheck` from any session. On a fresh isolated home with no probe yet,
`model_delivery` is `pending`, not `ok`; aggregate state is `pending` and exit code 0.

## Driving it with hermes.exe

```powershell
& $HermesExe purge selfcheck --json | Out-File "$Ev\selfcheck-fresh.json"
# ok: issue a probe and deliver it (unit/observation hook or mock turn), then:
& $HermesExe purge probe new --json
& $HermesExe purge selfcheck --json
```

Triggers used for state tests:

- `ok`: all layers ok, probe delivered.
- `pending`: default fresh home, or an applied-patch selection not yet applied.
- `drifted`: break a shadow-host anchor (`def detect_hardline_command`) so anchor hits = 0.
- `broken`: make a probe fail (e.g. force `patches` required and corrupt marker) or make
  `plugin_compat` find an old import.
- `unknown`: remove the host capability that `model_delivery` needs (fixture host) so the
  layer reports `unknown`.

## Gotchas

- `unknown` never exits 1 but also never counts as ok.
- A host-managed config or unreadable file turns config/patches layers into `unknown`/`broken`
  rather than crashing the CLI.
- Patch state is computed from file bytes, marker presence, anchor hits, host version range,
  and a subprocess probe; do not infer `applied` from only the marker.
