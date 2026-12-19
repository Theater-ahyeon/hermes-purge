# Troubleshooting

Always start read-only. Never run an apply/revert/restore without reading its `--json` output.
Exit codes: `0` ok/pending/drifted/unknown, `1` broken/internal error, `2` usage error,
`3` confirmation required (`--yes` missing).

## `hermes purge` is not a command

- `hermes plugins list` — is `hermes-purge` enabled?
- `hermes plugins enable hermes-purge`, then `hermes purge status --json`.
- `hermes plugins doctor . --ci` from the repo root. Doctor copies the plugin directory to a
  temp dir; a repo containing huge unrelated trees makes it slow/fail. Keep the plugin in its
  own directory.
- In the DSH Windows sandbox, doctor's temp directory can fail with `WinError 5` because
  CPython creates `0o700` directories the sandbox token cannot write. Set `TEMP/TMP` to a
  workspace path and (local verification only) prepend `_review/exp/shim` to `PYTHONPATH`.

## Plugin loads but selfcheck is not `ok`

Run `hermes purge selfcheck --json` and read each layer:

| layer/state | meaning | action |
|---|---|---|
| `host: unknown` | version/local/install_root/home missing | run `hermes plugins compat .`; host APIs moved |
| `compat: broken` | deprecated import paths | migrate imports; `hermes plugins compat . --json` shows file:line |
| `sections: unknown` | host section limits/framing unavailable | compat check; do not trust old hard-coded 4000/8000 |
| `sections: broken` | rendered total exceeds host total | shorten inject/rules or disable a layer |
| `config: drifted` | dead legacy `approvals.allowlist` present | remove it manually; host ignores it |
| `config: broken` | config.yaml unparseable | restore from `hermes purge backup list --json` |
| `patches: drifted` | upstream anchor changed | `hermes purge diagnose --json`, then `reanchor apply ... --yes` |
| `patches: pending` | selected patches not applied | `hermes purge apply --ids ... --yes` after review |
| `patches: unknown` | host version outside `>=0.21.0 <0.22.0` or file missing | do not force; review host version |
| `patch_probes: broken` | marker present but probe failed | revert that patch; files may be half-patched |
| `patch_probes: unknown` | probe subprocess could not import | check install root / shadow host |
| `rules: drifted` | active rule target/container/hash mismatch | `hermes purge rules use <id>` or `rules reset` |
| `backups: broken` | manifest/object missing or hash mismatch | `hermes purge backup verify <id>`; do not restore it |
| `locks: pending` | another writer holds a live lock | wait; lock is never judged dead by age |
| `locks: drifted` | stale lock (dead PID or reused start time) | next write reclaims it automatically |
| `audit: broken` | audit path is a symlink/directory/unreadable | operator must inspect; do not auto-delete |
| `model_delivery: unknown` | `transform_llm_output` unavailable | compat check; hook surface moved |
| `model_delivery: pending` | no probe issued or not echoed yet | `hermes purge probe new --json`, one model turn, `probe status` |

`unknown` is never ok. Only `broken` exits 1.

## Prompt injection does not appear to reach the model

1. Disk: `hermes purge status --json` → `sections.layout.state`, `inject.source`,
   `inject.hash`, `inject.customized`.
   - `inject.source` priority: `live` > `home` (`$HERMES_HOME/hermes-inject.md`) > `profile`
     (`plugin-data/hermes-purge/presets/<profile>.md` or bundled `presets/<profile>.md`) >
     `default` (bundled `presets/default-inject.md`).
   - An existing **empty** home file means "inject nothing" and is never refilled.
   - Scope filters in settings may exclude the session/platform/profile or cwd rules may be
     fail-closed when `cwd` is missing.
2. Process: `hermes purge selfcheck --json` → `sections` and `plugin_loaded`.
3. Model: `hermes purge probe new --json`, run one model turn, `hermes purge probe status
   --json`. `delivered` records `delivered_at` in `probe.json` and `probe-<hash>.json`.
   `transform_llm_output` does not fire on interrupted/error/empty early returns.
4. `hermes prompt-size --json` does not break out plugin sections. Plugin bytes are in
   `system_prompt` and the `volatile` tier; compare the same home with the plugin disabled or
   use `Host.section_framing`/`Budget`.

## Patches / revert

- `apply` without `--yes` exits 3; `--dry-run` does not write.
- Applying twice: second call reports `already` (changed=0).
- `apply` probe failure rolls back files and state, returns `error` (`rolled_back: true`).
- `revert` requires current hash == recorded `post_sha`. A concurrent edit yields
  `concurrent_modification` and leaves the scene untouched.
- `revert` with backup deleted: if `patch-state.json` still has `pre_sha`, inverse replace is
  verified against that hash and the orig probe. If both state and backup are gone:
  `no_backup_no_hash`; it never says `reverted`.
- `reanchor apply` needs `--lines a-b --yes`. If `lines` does not contain exactly one matching
  `def <function>` per anchor, it refuses. `reanchor clear [id]` reverts to factory anchors.
- Patch probes run in a subprocess with `PYTHONPATH=<install_root>`. For shadow-host testing
  set `HERMES_PURGE_HOST_ROOT=<shadow>` and `PYTHONPATH=<shadow>` (plus the sandbox shim only
  for local DSH verification); `hermes.exe --version` should print the shadow install directory.

## Rules / AGENTS.md

- Never target `SOUL.md` (rejected). Use `hermes purge identity show --json` /
  `identity adopt --yes` (snapshot before write; rejects host default/legacy templates).
- Container markers:
  `<!-- hermes-purge:begin id=<id> sha=<hash> --> ... <!-- hermes-purge:end id=<id> -->`.
  Text outside the container is preserved; a separator newline added at activation is removed
  on reset. Reset never deletes a user-created file; a file created by the plugin is deleted
  only if nothing else remains.
- `delete` on the active rule deactivates (removes container) first. If the container vanished
  and the target changed, activation returns `concurrent_modification`.
- Writing project-local `AGENTS.md`/`SOUL.md` with the host write tool under
  `security.protected_instruction_files=true` hits the host's protected-instruction approval
  gate (not bypassed by `approvals.mode: off`); unattended contexts fail closed. Files directly
  under `HERMES_HOME` are exempt from that gate.

## Config plan

- `reject: unsupported_key_by_host` means the key is absent from host `DEFAULT_CONFIG` (e.g.
  `approvals.allowlist`). Do not write it; use top-level `command_allowlist`.
- `explicit-keep` means the user already set the key; it is never overwritten.
- `management`/`managed_config: true` → writes refused; plan state `unknown`.
- `apply` snapshots `config.yaml` in `vault`; failed readback/probe restores it.
- `hermes approvals test` is a command-layer dry-run oracle. It does not model
  `command_allowlist` pattern-name entries at runtime (runtime does accept them) and it does
  not cover protected-instruction file writes.

## Backup / audit / locks

- `hermes purge backup list|verify|restore <id>|prune` — restore and prune need `--yes`.
- `hermes purge audit --limit 20 --json` — hash/count-only; if you need a command, it is not
  recorded by design (I11). Only `command_hash` is stored.
- Locks record PID, process start time, created_at, token. A live PID with a matching start
  time is never expired by age; reuse (start time newer than lock creation) or dead PID is
  stale. If liveness is unknown the lock fails closed.

## `hermes update` wiped or changed source

- Patches become `pending` (marker gone, anchor still present) or `drifted` (anchor changed).
- selfcheck reports `patches` non-ok; run `diagnose`, then `apply` or `reanchor`. Nothing is
  auto-applied.
- `on_session_start` fires after the system prompt is built on the first turn, so even an
  explicit hook-time write would not affect that turn; the plugin only runs a read-only
  quickcheck there.
