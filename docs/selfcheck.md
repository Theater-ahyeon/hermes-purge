# Selfcheck (12 layers)

`hermes purge selfcheck [--json|--text]` renders one report with these layers in order:

1. `host` — host fingerprint (`version`, `local`, `install_root`, `home`); missing facts → `unknown`.
2. `plugin_loaded` — `hermes-purge` present in the host plugin manager.
3. `compat` — `plugin_compat.scan_plugin` hits; any hit → `broken`.
4. `sections` — renders prompt sections with `Prompt.render`/`Budget`; host limits unavailable
   → `unknown`; overflow → `broken`; truncation is visible in the detail list.
5. `config` — raw config readable, host schema available, dead legacy key
   (`approvals.allowlist`) absent; managed scope is noted.
6. `patches` — selected patches (settings `patches.ids` plus `_selected` in `patch_state`)
   checked for markers/anchor hits/host range.
7. `patch_probes` — subprocess probes for applied patches; failure → `broken`, import failure
   → `unknown`.
8. `rules` — active rule target exists, owned container present and hash-synced; orphan
   containers are reported.
9. `backups` — every backup manifest verifies (objects + hashes).
10. `locks` — live locks → `pending`; stale locks → `drifted`; unreadable → `unknown`.
11. `audit` — audit file regular and parseable; missing/empty → `pending`; malformed lines →
    `drifted`; symlink/non-file → `broken`.
12. `model_delivery` — `transform_llm_output` capability + nonce probe status:
    - delivered → `ok`
    - active probe undelivered → `pending`
    - expired without delivery → `drifted`
    - no probe issued → `pending` (`未发探针`)
    - host hook capability `no`/`unknown` → `unknown`

Each layer: `{id, title, state, applied, required, detail, hint}`.

## States and exit codes

Precedence: `broken > drifted > unknown > pending > ok`.

- `ok`: every layer ok.
- `pending`: work awaiting an explicit operator action (probe, patch selection, audit events).
- `drifted`: state diverged from expectation (dead config key, anchor drift, stale lock,
  expired probe, rule hash mismatch).
- `unknown`: evidence cannot be collected (host limits/schema/hook/import missing).
- `broken`: a probe fails, compat hit, corrupt backup, unreadable config, or vanished plugin.

Exit code is **1 only for `broken`**. `ok`, `pending`, `drifted`, `unknown` exit 0. Usage errors
use 2; missing `--yes` uses 3.

`unknown` is never folded into `ok` and never counts as success. A layer with `state != ok`
always carries a hint.

## Triggers for state transitions (used by tests and verification)

- `ok`: fresh isolated home + an audit event + a delivered probe; all layers pass.
- `pending`: fresh isolated home (audit empty, no probe).
- `drifted`: write `approvals.allowlist: ["rm *"]` in isolated config; or change a selected
  patch's anchor line in a shadow host; or make the active rule container hash mismatch.
- `unknown`: hide host section limits (fixture/fake host) or make `transform_llm_output`
  unavailable; real host API removal also lands here via `Host.probe`.
- `broken`: add a deprecated import (compat hit); force a patch probe to fail; corrupt a
  backup object; make config.yaml unparseable.

## Output and cache

- `--json` prints only the report object on stdout (no logs).
- CLI `selfcheck` writes the report to `plugin-data/hermes-purge/vocab/selfcheck.json`.
- `doctor` prints a compact verdict (`state`, `exit_code`, layer id lists, `hints`).
- `on_session_start` calls `quickcheck()`: same 12 layer ids, no subprocess, no writes,
  `patch_probes` deferred. It only logs a warning for non-ok states; it never applies patches
  or edits config.

## Prompt-size cross-check

`hermes prompt-size --json` does not expose plugin section ids/bytes separately; it includes
them in `system_prompt` and the `volatile` tier. The `sections` layer records
`prompt_size_system_chars` and `prompt_size_plugin_sections_accounted: false` as information
only. Budget correctness comes from `Host.section_limits` + `Host.section_framing` (see
`docs/compatibility.md`).
