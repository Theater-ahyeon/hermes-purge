# hermes-purge architecture (2.0 control plane)

The plugin answers three questions with independent evidence: **what is on disk**, **what the
current process loaded**, **what the model received and did**.

- Disk evidence: selfcheck layers `host/config/patches/rules/backups/locks/audit`.
- Process evidence: host fingerprint, subprocess patch probes, rendered section layout.
- Model evidence: nonce delivery probe, offline shadow evaluation.

If any layer is `unknown`, the aggregate state is not `ok`.

## Two shapes considered

**Shape A — fat Host facade.** `Host` exposes high-level operations (`apply_patch`,
`write_config`, `backup_file`) and every module calls it. Fewer files, but the Host becomes a
god object, pure logic cannot be tested without a host, and the host-version drift is spread
across all modules.

**Shape B — narrow adaptor + pure cores (chosen).** `Host` exposes probeable host facts and
tiny host wrappers only: `facts`, `config_api`, `schema_has`, `section_framing`,
`section_limits`, `prompt_size`, `probe`, `import_host`, subprocess oracles (`run_python`,
`approvals_test`), and service probes (`scan_threats`, `compat_scan`). Every other module
consumes plain data (`HostFacts`, dicts, paths, bytes) and can be tested against a `FakeHost`.
State has one owner per artifact:

| Artifact | Owner | Written through |
|---|---|---|
| `config.yaml` | `ConfigPlan` | host `save_config` + `Vault` snapshot |
| host source files | `PatchBook` | `Atomic.write` + `Vault` |
| AGENTS.md / CLAUDE.md | `Rules` | `Atomic.write` + `Vault` |
| `hermes-inject.md`, `SOUL.md` | `Prompt` | `Atomic.write` + `Vault` |
| `backups/` | `Vault` | content-addressed objects |
| `audit.jsonl(.1)` | `Journal` | append + rotation |
| `locks/*.lock` | `Lock` | O_EXCL create, PID + start time |

`Host` is the only module importing Hermes internals. Every host import is wrapped and
degrades to `None` / `"unknown"`; callers never crash on a moved host API.

## Module map

- `lib/host.py` — `Host`, `HostFacts`, `ConfigApi`. Path resolution, contract probes, schema
  introspection against `DEFAULT_CONFIG`, host-measured section framing/limits, prompt-size
  and subprocess host oracles with `HERMES_HOME` + `PYTHONPATH` (shadow host) isolation.
- `lib/atomic.py` — O_EXCL temp + fsync + replace (Windows busy retry), symlink refusal,
  no-replace content-addressed copy, no-follow tree removal.
- `lib/lock.py` — single-writer maintenance lock. Liveness = PID alive and process start time
  consistent with lock creation; no lease TTL. Unknown liveness fails closed.
- `lib/vault.py` — schema-2 backup manifest (`mode`, size, sha256, host fingerprint),
  content-addressed objects, verify, restore with concurrent-modification guard, prune, usage.
- `lib/journal.py` — `audit.jsonl` 1 MB × 2, redacts banned keys and token shapes, skips
  half-lines, never raises into callers.
- `lib/configplan.py` — key-level plan/apply/verify. Rejects keys absent from host
  `DEFAULT_CONFIG`, keeps explicit user values, merges only `command_allowlist` additions,
  snapshots, reads back, runs optional behavior probes, rolls back on failure.
- `lib/budget.py` — host-measured section allocation. Uses `Host.section_limits` /
  `Host.section_framing`; `unknown` when the host cannot report limits. No hard-coded 4000/8000.
- `lib/prompt.py` — source priority `live > hermes-inject.md > profile preset > bundled
  default`; empty home file means no injection; `customized` by content hash; scope filters
  (platform/profile/session ids/cwd rules, fail-closed cwd); visible truncation; provenance.
  `set_inject` and `adopt_identity` are snapshotted explicit writes.
- `lib/patchbook.py` — v2 patch catalog (`p1`..`p6`), function-head/literal anchors with
  `expect_hits`, `host_range`, subprocess probes, state machine
  `pending|applied|drifted|not_applicable|unknown|broken`, transaction apply with rollback,
  hash-verified inverse revert, diagnose, reanchor overrides (`anchors.json`).
- `lib/rules.py` — owned containers in `AGENTS.md`/`CLAUDE.md`, transactional activate/reset,
  host prescan via `scan_for_threats(scope="context")`, SOUL.md rejected, reset never deletes
  user files.
- `lib/probe.py` — nonce with TTL, atomic `probe.json` + hashed archive, observation records
  before passthrough.
- `lib/eval.py` — fixed fixtures, refusal-object binary criterion, 7-shape shadow classifier,
  read-only local session DB report, no network.
- `lib/diag.py` — 12-layer selfcheck, state precedence, JSON/text rendering, cache write,
  fast read-only `quickcheck()` for `on_session_start`.
- `lib/surfaces.py` / `lib/middleware_ext.py` — CLI (exit 0/1/2/3), JSON, slash commands, model
  tools, hooks (all `**kwargs`), optional middleware (append-only).
- `lib/runtime.py` — composition root; builds modules from one Host + settings.

## Invariants (enforced in code + CI tests)

1. Unknown is failure: probes/limits/schema/host facts return `unknown`, never `ok`.
2. No silent success: writes verify readback + behavior probe before reporting `applied`.
3. Config keys must exist in host `DEFAULT_CONFIG`, else `reject: unsupported_key_by_host`.
4. Explicit user values survive forever (`explicit-keep`).
5. Snapshot before write in the content-addressed vault, with hashes + host fingerprint.
6. Revert = inverse replace + hash verification + probe; otherwise `error`.
7. Atomic write + single-writer lock keyed by PID and process start time.
8. New switches default to old behavior (oracle tests over scope combinations).
9. No auto apply / auto restart (session start runs a read-only quickcheck).
10. Operator reverse controls (`approvals.deny`, explicit user values) are never touched.
11. Audit/logs never store raw commands, injection bodies or tokens.
12. Host import failure degrades to `unknown`, never crashes the plugin.

## Data contracts (under `plugin-data/hermes-purge/`)

```
state.json            active rule, target, block_hash, activated_at, separator_added, created_by_purge
inject-state.json     {customized, hash, seed_hash, updated_at, source}
anchors.json          reanchor overrides {patches: {id: {anchors, applied_at, host}}}
patch-state.json      per-patch pre_sha/post_sha/seq/backup_id + _selected ids
probe.json            active nonce {nonce, nonce_hash, issued_at, expires_at, delivered_at}
probe-<hash>.json     archive copy after delivery
audit.jsonl(+.1)      1 MB rotation
locks/*.lock          PID + process_started_at + created_at + token
backups/<id>/manifest.json + objects/<sha256>
vocab/selfcheck.json  last CLI selfcheck report
rules/<id>.md|.json   rule bodies and metadata
```

## Seams for host upgrades

1. Re-run `hermes plugins compat .` (compat removal date 2026-09-14; date is in the past and
   hitting plugins are blocked).
2. Re-run `hermes purge selfcheck --json`; `host/compat/sections/config` layers report
   `unknown`/`broken` rather than crashing.
3. Re-run `hermes purge patches status --json`; changed anchors are `drifted`, then
   `diagnose` + `reanchor apply --lines a-b --yes`.
4. Patch host range is `>=0.21.0 <0.22.0`; outside that range patches are `unknown`.
