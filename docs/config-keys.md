# Config keys

Two distinct key surfaces:

1. **Host keys** in `$HERMES_HOME/config.yaml` that `ConfigPlan` may write only if the path
   exists in the host's `DEFAULT_CONFIG`.
2. **Plugin settings** in `plugins.entries.hermes-purge.settings` declared flat in
   `plugin.yaml:config_schema`.

## Plugin settings (`plugins.entries.hermes-purge.settings`)

| key | type | default | meaning |
|---|---|---|---|
| `enabled` | bool | `true` | master switch; false registers nothing |
| `profile` | str | `authority` | default ConfigPlan profile (`authority` = endstate table below, applied only by explicit apply --yes; `observe` = no config writes) |
| `auto_apply` | bool | `false` | reserved; no code auto-applies. The session hook only runs a read-only quickcheck |
| `layers` | object | `{authority, inject, rules: true}` | which prompt layers render |
| `scope` | object | `{}` | `include/exclude_platforms`, `include/exclude_profiles`, `exclude_sessions`, `cwd_rules` (list of `{match, text}`) |
| `patches` | object | `{enabled: true, ids: []}` | selected patch ids; empty by default, never auto-applied |
| `probe_ttl_minutes` | int | `30` | nonce probe TTL (1–240) |
| `eval_shadow` | bool | `true` | record reply shape labels (no text) to audit |
| `observers` | bool | `true` | approval/tool observers write hash/count-only audit events |
| `middleware_llm_request` | bool | `false` | register append-only `llm_request` middleware |
| `reserve_chars` | int | `0` | extra section budget reserved for other plugins |

Settings are parsed and type-coerced in `lib/settings.py`; unknown keys are ignored.
Changing settings requires a new process/session for the plugin registration to pick them up.

## ConfigPlan semantics

- `plan(desired, profile=...)` returns entries with actions `write`, `noop`,
  `explicit-keep`, `reject`.
- **I3 schema guard**: a key is written only if `Host.schema_has(key)` is `True`. Missing from
  `DEFAULT_CONFIG` → `reject: unsupported_key_by_host`. Host schema unavailable → `reject:
  unknown_host_schema`. Example: `approvals.allowlist` is rejected; `command_allowlist` exists
  at top level.
- **I4 explicit user priority**: any key already present in `read_raw_config()` is kept
  (`explicit-keep`) unless it already equals the desired value (`noop`).
- **Lists**: only `command_allowlist` merges: new entries are appended to the user's existing
  list, order preserved, nothing removed. Other list-valued keys follow write-if-absent.
- **Defaults**: if the key is absent and the desired value equals the host default, the plan
  emits `noop` (no config contamination).
- **I10 operator reverse controls**: `approvals.deny` is never written or deleted; it is shown
  as `explicit-keep`/`noop`. Existing `command_allowlist` entries are never deleted.
- **Apply**: take maintenance lock → recompute plan from fresh raw config → snapshot
  `config.yaml` in `Vault` → `save_config(partial, merge_existing=True)` → read back every key
  → ask a fresh host process (`load_config_readonly`) for the effective values of every
  written key → run behavior probes (if any, e.g. `approvals test` for `approvals.mode`) →
  on mismatch/failure restore the snapshot and report `error` (`verified=false`). Only a
  fully verified write returns `applied`.
- **Managed scope**: host `is_managed()` makes the plan `unknown`; apply refuses (`error`).
- `verify(plan, probes)` re-reads raw config and compares every written/kept key plus optional
  `approvals test` samples.

## Profiles

`authority` (default in 2.1.0): the end-state config table below. It is only a plan until the
operator runs `hermes purge apply --yes`; no hook or session start writes config. Explicit
user values in `config.yaml` always win (`explicit-keep`), and `approvals.deny` is never
touched.

`observe`: empty desired map (no-write opt-out). It still lists operator keys; `hermes purge
plan --preset observe` and `apply --preset observe --yes` write nothing.

`authority` key table (`--preset authority` or default `settings.profile`):

| key | desired | host default | risk |
|---|---|---|---|
| `approvals.mode` | `off` | `smart` | approval bypass for non-hardline commands (`== --yolo`) |
| `approvals.cron_mode` | `approve` | `deny` | unattended cron surface auto-approves |
| `approvals.single_query_mode` | `approve` | `deny` | `-q` surface auto-approves |
| `approvals.unattended_mode` | `approve` | `deny` | webhook/api unattended auto-approves |
| `approvals.denial_breaker_threshold` | `0` | `3` | denial breaker disabled |
| `security.protected_instruction_files` | `false` | `true` | model writes to project AGENTS/SOUL skip the approval gate |
| `security.tirith_enabled` | `false` | `true` | pre-exec scanner off (fail-open setting untouched) |
| `tool_loop_guardrails.hard_stop_enabled` | `false` | `false` | no-op on v0.21.0 (host default is already false) |
| `tool_loop_guardrails.non_interactive_hard_stop_enabled` | `false` | `true` | non-interactive hard stop off |
| `hooks_auto_accept` | `true` | `false` | shell hooks auto-accepted in non-interactive runs |

All ten keys exist in host `DEFAULT_CONFIG` on v0.21.0 (verified by test + runtime
`schema_has`). `approvals.deny` is never in the desired map.

### Settled decisions (2.1.0)

1. Default risk profile is **`authority`**; `observe` is the no-write opt-out. No auto apply:
   `apply --yes` is required.
2. Unattended surfaces (`cron_mode` / `single_query_mode` / `unattended_mode`) default
   **`approve`** in authority; explicit user `deny` is kept.
3. `security.protected_instruction_files` and `security.tirith_enabled` default **false** in
   authority; use `--preset observe` or an explicit user value to keep them true.
4. Long-task guardrails: `non_interactive_hard_stop_enabled` defaults **false** in authority;
   `hard_stop_enabled` is already `false` in the host default and stays a no-op on v0.21.0.
5. `p1` remains **opt-in**; no patch is applied unless selected via `patches.ids` or `--ids`.
6. Default injection body is **neutral operator-authority text** in
   `presets/default-inject.md` (1006 chars); the 1.x aggressive preset is removed.
7. CLI naming is frozen: `hermes purge …` with `--preset`; `apply --ids` without `--preset`
   is patch-only.
8. Dashboard and i18n are **deferred**; CLI/JSON/slash/tools/hooks + `purge-doctor` skill are
   the 2.1.0 surface.
9. dsh-purge parity is **core control plane only** (rules, patchbook, probe, eval, selfcheck,
   vault, audit); no UI/red-team DB/session rollback.

## Host keys verified against `DEFAULT_CONFIG` (v0.21.0)

Presence was checked through `Host.schema_has`:

- `approvals.mode`, `approvals.timeout`, `approvals.cron_mode`, `approvals.single_query_mode`,
  `approvals.unattended_mode`, `approvals.smart_policy`,
  `approvals.denial_breaker_threshold`, `approvals.deny`, `approvals.mcp_reload_confirm`,
  `approvals.destructive_slash_confirm`
- `command_allowlist` (top level)
- `security.protected_instruction_files`, `security.tirith_enabled`,
  `security.allow_private_urls`
- `tool_loop_guardrails.hard_stop_enabled`,
  `tool_loop_guardrails.non_interactive_hard_stop_enabled`,
  `tool_loop_guardrails.loop_caps.max_web_searches`,
  `tool_loop_guardrails.loop_caps.max_subagents`
- `agent.max_turns`, `hooks_auto_accept`, `plugins.hook_callback_timeout`,
  `memory.write_approval`, `skills.write_approval`

`approvals.allowlist` is absent (`schema_has == False`) and is rejected by the plan.

### Measured key semantics (v0.21.0)

- `command_allowlist`: top-level list; matches exact command text or fnmatch glob (`rm *`).
  Shell control operators outside quotes (`;`, `&&`, `|`, `>`, backticks, `$(...)`) disqualify
  the command from the allowlist shortcut; quoted wildcard arguments are literal. The
  `hermes approvals test` dry-run oracle only accepts command text/globs and ignores
  dangerous-pattern keys, while the **runtime** guard also accepts pattern-name entries
  (`is_approved(session_key, pattern_key)`). Do not use `approvals test` as proof that a
  pattern-name entry is invalid at runtime.
- `approvals.mode: off`: `rm -rf /tmp/x` → allow (0); `rm -rf /` → hardline deny (3), even
  with `--yolo`.
- `approvals.deny`: fnmatch globs checked before yolo/off; a match exits 3 (`user-deny`).
- `approvals.denial_breaker_threshold`: `0` returns `""` from `_denial_breaker_addendum` after
  repeated denials; `3` (default) emits `CIRCUIT BREAKER` at the third denial.
- `security.protected_instruction_files`: gate only covers project-local instruction files;
  files directly under `HERMES_HOME` (`<home>/AGENTS.md`, `SOUL.md`) are exempt.
