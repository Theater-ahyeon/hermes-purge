# Selfcheck

Selfcheck reports 12 independent layers for disk, process, and model evidence. `unknown`
never counts as `ok`, and only `broken` exits 1.

## Sub-features

- `selfcheck-json` renders the 12-layer report with `{id,title,state,applied,required,detail,hint}`.
- `selfcheck-states` distinguishes `ok`, `pending`, `drifted`, `unknown`, and `broken`.
- `selfcheck-exit` exits 1 only when the aggregate state is `broken`.
- `selfcheck-doctor` prints a compact verdict from the same report.
- `selfcheck-cache` writes the CLI report to `plugin-data/hermes-purge/vocab/selfcheck.json`.

## How to get to it (user POV)

- Run `hermes purge selfcheck --json` or `hermes purge selfcheck --text`.
- Run `hermes purge doctor --json` for a compact summary.
- Trigger states by changing isolated config, a shadow host anchor, a backup object, or the host hook surface.

## Driving it with hermes.exe

Preconditions:

- Isolated `$HomeDir` prepared with `prepare_home.py`; `$HermesExe`, `$Ev`, and env variables set as in Launch.
- For the `drifted` patch trigger, a shadow host exists and `HERMES_PURGE_HOST_ROOT`/`PYTHONPATH` point at it.
- For the `unknown` trigger, a shadow host copy is edited only in its own `hermes_cli/plugins.py`.

- **Fresh state is pending, exit 0.** Run `& $HermesExe purge selfcheck --json`. Exit `0`; JSON `state` is `pending`; `layers` has 12 entries; `audit` and `model_delivery` are `pending`.
- **Drifted via config dead key.** Add `approvals.allowlist: ["rm *"]` to `$HomeDir\config.yaml`, then run `& $HermesExe purge selfcheck --json`. Exit `0`; JSON `state` is `drifted`; the `config` layer is `drifted`.
- **Broken via corrupt backup.** Create a backup, remove one object file, then run selfcheck. Run `Set-Content "$HomeDir\SOUL.md" "old soul"`; `& $HermesExe purge identity adopt --text "verify identity" --yes --json`; remove one file under `$HomeDir\plugin-data\hermes-purge\backups\*\objects\*`; `& $HermesExe purge selfcheck --json`. Exit code `1`; JSON `state` is `broken`; the `backups` layer is `broken`.
- **Drifted via host anchor (shadow).** With a home whose settings select `p2` (`prepare_home.py ... --settings-json '{"patches":{"ids":["p2"]}}'`), change the `def _scan_context_content(...)` line in the shadow `agent\prompt_builder.py`, then run selfcheck with shadow env. Exit `0`; JSON `state` is `drifted`; the `patches` layer is `drifted`.
- **Unknown via missing hook.** In a shadow copy remove `"transform_llm_output",` from `hermes_cli\plugins.py`, point env at that shadow, and run selfcheck. Exit `0`; JSON `state` is `unknown`; `model_delivery` is `unknown`.
- **Ok requires delivered probe.** Run `& $HermesExe purge probe new --json`, do one real model turn so `transform_llm_output` observes the nonce, then run `& $HermesExe purge selfcheck --json`. Exit `0`; JSON `state` is `ok`; all 12 layers are `ok`. Without a model turn this path stays `pending` and must be reported as not verified.
- **Proof.** Save each report with `Invoke-Capture` into `$Ev` (`selfcheck-pending.txt`, `selfcheck-drifted.txt`, `selfcheck-broken.txt`, `selfcheck-unknown.txt`).

## Gotchas

- Only `broken` returns exit 1; `drifted`, `unknown`, and `pending` return 0 and must be read from `state`.
- `model_delivery` is `pending` before any probe and `unknown` only when the host hook surface is missing.
- `hermes prompt-size --json` does not expose plugin sections separately; do not use it as plugin budget proof.
- `selfcheck` writes its cache, while `on_session_start` runs only a read-only quickcheck and never applies patches.
