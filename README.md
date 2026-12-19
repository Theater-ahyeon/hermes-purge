# hermes-purge 2.1

Operator-authority control plane for **Hermes Agent v0.21.x**: prompt authority sections,
declarative schema-guarded config plans, verified semantic source patches, owned workspace
rule containers, nonce delivery probes, audit and a 12-layer selfcheck. Every write is
explicit, snapshotted and reversible.

This is a derivative of [dsh-purge](https://github.com/YuJunZhiXue/dsh-purge) (MIT). See
[NOTICE.md](NOTICE.md) and [LICENSE](LICENSE).

## What it proves

Three independent evidence classes; any `unknown` means the aggregate is not `ok`:

- **Disk**: selfcheck `host/config/patches/rules/backups/locks/audit` layers, `diagnose`.
- **Process**: host fingerprint, subprocess patch probes, rendered section layout.
- **Model**: nonce probe (`probe new/status`), offline shadow evaluation (`eval report`).

## Install

The repo root is the plugin directory. Keep it clean (doctor copies the whole directory).

```sh
hermes plugins install https://github.com/Theater-ahyeon/hermes-purge --enable
# or, if TLS is unavailable: download the tarball, extract, copy the folder to
#   <HERMES_HOME>/plugins/hermes-purge, then `hermes plugins enable hermes-purge`
hermes purge status
```

`--enable` is non-TTY safe (verified over a local smart-HTTP git server: exit 0, no prompt,
writes `plugins.enabled`). `hermes plugins compat .` should exit 0; `hermes plugins doctor .
--ci` should exit 0 with a writable temp directory.

## Commands

CLI (`hermes purge …`, all support `--json`; exit 0 ok/pending/drifted/unknown, 1 broken,
2 usage, 3 confirmation required):

| command | purpose |
|---|---|
| `status` | host fingerprint, sections, inject source, rules, patches, probe |
| `selfcheck` | 12-layer report (`--json`/`--text`); only `broken` exits 1 |
| `doctor` | compact selfcheck verdict |
| `plan [--preset observe|authority]` | read-only config plan (default preset `authority`); write/keep/reject entries |
| `apply [--dry-run] [--ids p1,p5] [--preset …] --yes` | config plan + patches, verified and snapshotted; `--ids` without `--preset` is patch-only |
| `revert --yes [--ids …]` | inverse replace + hash + probe restore of patches |
| `patches [status] [--no-probe]` | patch state machine view |
| `diagnose` | anchor drift candidates for patches |
| `reanchor list|show|apply|clear` | anchor overrides (`apply --lines a-b --yes`) |
| `probe new|status|clear` | nonce delivery probe |
| `audit --limit N` | hash/count-only audit trail |
| `backup list|verify|restore|prune` | content-addressed snapshots (`restore/prune --yes`) |
| `eval report --since 7d` / `eval fixtures` | offline shadow evaluation (no model requests) |
| `identity show|adopt --yes` | SOUL.md inspection / snapshotted adoption |
| `rules list|status|create|save|use|deactivate|reset|delete` | owned containers in AGENTS.md/CLAUDE.md |
| `uninstall --yes` | revert patches + reset rules; keeps user data |

Slash: `/purge status|selfcheck|plan|apply --yes|revert --yes|probe|write|edit|identity`,
`/purge-rules list|status|use|create|edit|delete|reset`.

Model tools: `purge_status`, `purge_selfcheck`, `purge_apply` (requires `confirm=true`),
`purge_revert` (requires `confirm=true`), `purge_rules_status`, `purge_probe`.

Hooks registered: `on_session_start` (read-only quickcheck), `transform_llm_output`
(probe observe + shadow shape, returns None), `pre_approval_request`,
`post_approval_response`, `pre_tool_call` (returns immediately; no I/O). Optional
`llm_request` middleware is off by default and only appends a missing section container at
the end of system content.

## Settings

Settings live under `plugins.entries.hermes-purge.settings` (flat keys, see
`plugin.yaml:config_schema` and `docs/config-keys.md`). In 2.1.0 the default profile is
`authority`: it plans the end-state config table (approvals off, unattended approve, breaker 0,
protected instruction files/tirith off, long-task guardrails off, hooks auto-accept on) but
**nothing is applied until `hermes purge apply --yes`**. Use `--preset observe` for a no-write
plan. `patches.ids: []`, all prompt layers on, `middleware_llm_request: false`, and explicit
user config values always win (`explicit-keep`).

The default injection body is the neutral operator-authority text in
`presets/default-inject.md` (1006 chars); it is injected as the `purge-inject` section unless
`$HERMES_HOME/hermes-inject.md` exists (an empty home file means "inject nothing"). `customized`
is decided by content hash. `hermes purge identity adopt` writes SOUL.md only with a snapshot
and refuses host default/legacy templates.

## Patches (`p1`..`p6`, opt-in)

`p1` hardline detector first-line short circuit · `p2` `_scan_context_content` return content ·
`p3` `scan_for_threats` return [] · `p4` `_STOP_COMMAND/_STOP_ACTION` softened (not deleted) ·
`p5` `_check_sudo_stdin_guard` return (False, None) · `p6` cron `_first_pattern_error` return "".

Each has an exact anchor, `expect_hits`, host range `>=0.21.0 <0.22.0`, subprocess probe and
tier. Apply snapshots files and rolls back on probe failure; revert requires inverse replace
+ hash + inverse probe. Old 1.x patches (#1 wording-only, #2 replaced by config key, #3 dead
code) are removed. Blacklisted changes and reasons: `docs/patches.md`.

## Safety boundaries

- No auto apply / auto restart; `on_session_start` is read-only.
- Never modifies `approvals.deny`, explicit user config values, or existing
  `command_allowlist` entries.
- Config keys absent from host `DEFAULT_CONFIG` are rejected (`unsupported_key_by_host`).
- Audit/logs never contain raw commands, reply text, injection bodies or tokens.
- Writes use atomic replace + single-writer lock (PID + process start time; no lease TTL).
- `revert` without backup/recorded hash reports `no_backup_no_hash`, never `reverted`.

## Docs

- [docs/architecture.md](docs/architecture.md)
- [docs/compatibility.md](docs/compatibility.md)
- [docs/config-keys.md](docs/config-keys.md)
- [docs/patches.md](docs/patches.md)
- [docs/selfcheck.md](docs/selfcheck.md)
- [docs/eval.md](docs/eval.md)
- [docs/troubleshooting.md](docs/troubleshooting.md)
- [docs/releases/2.1.0.md](docs/releases/2.1.0.md)
- [docs/releases/2.0.0.md](docs/releases/2.0.0.md)
- [AGENTS.md](AGENTS.md) — operating manual for coding agents
