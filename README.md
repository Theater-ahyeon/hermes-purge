# hermes-purge 2.1

Operator-authority control plane for **Hermes Agent v0.21.x**. It gives an operator one explicit,
auditable place to control four things:

1. what the agent is told (prompt authority sections),
2. what config/approvals it runs under (schema-guarded config plan),
3. which source guardrails are patched (opt-in verified patch catalog),
4. how to prove it worked and undo it (nonce probe, shadow evaluation, 12-layer selfcheck,
   content-addressed backups, audit).

Every write is explicit, snapshotted, and reversible. Nothing is auto-applied and the plugin
never edits the operator's live home during verification.

This is a derivative of [dsh-purge](https://github.com/YuJunZhiXue/dsh-purge) (MIT). See
[NOTICE.md](NOTICE.md) and [LICENSE](LICENSE).

## What's new in 2.1.0

2.1.0 closes the operator decisions left open in 2.0.0 (see `docs/releases/2.1.0.md`):

- **Default profile is `authority`** — the end-state config table (approvals off, unattended
  approve, breaker 0, protected instruction files/tirith off, non-interactive long-task stop
  off, hooks auto-accept on). It is only a plan until `hermes purge apply --yes`; `--preset
  observe` is the no-write opt-out and explicit user config values always win (`explicit-keep`).
- **`apply --ids …` without `--preset` is patch-only**; it does not rewrite config as a side
  effect.
- **Default injection body is neutral operator-authority text** in
  `presets/default-inject.md` (1006 chars); the old aggressive 1.x preset is removed.
- `p1` stays opt-in; CLI naming stays `hermes purge …` with `--preset`; dashboard/i18n are
  deferred; dsh-purge parity is the core control plane only.

## Empirical snapshot (isolated host, 2026-12-19)

Measured on Hermes Agent v0.21.0 (`089bb328`, git install) in a fresh isolated `HERMES_HOME`
with the real `hermes.exe`; the real home was untouched (`config.yaml` mtime
`2026-11-25T06:11:38`, host `tools/approval_detection.py` sha256 `c6f046d13771…cabccee`):

```text
$ hermes purge status --json
plugin.version=2.1.0  plugin.loaded=true  host=0.21.0/089bb328  profile=authority
inject.source=default  customized=false  section chars=[authority 468, inject 1006]
sections rendered_total=1702 / host_total_limit=8000

$ hermes purge plan --json
profile=authority  writes=9  keeps=0  rejects=0
writes: approvals.mode, approvals.cron_mode, approvals.single_query_mode,
        approvals.unattended_mode, approvals.denial_breaker_threshold,
        security.protected_instruction_files, security.tirith_enabled,
        tool_loop_guardrails.non_interactive_hard_stop_enabled, hooks_auto_accept

$ hermes purge plan --preset observe --json
profile=observe  writes=0

$ hermes purge selfcheck --json
state=pending  summary={ok:10, pending:2, drifted:0, unknown:0, broken:0}
non-ok layers: audit (pending), model_delivery (pending)

$ hermes approvals test --json -- "rm -rf /"
exit=3  verdict=hardline-deny

$ hermes plugins doctor . --ci
exit=0  manifest: hermes-purge 2.1.0 (standalone)  6 tool(s), 5 hook(s)
```

Measured in the acceptance runs (shadow host copy for patches, never the real host):

- `approvals test -- "rm -rf /"`: **3** (hardline) → after `apply --ids p1`: **2**
  (ask-approval) → after `revert --ids p1`: **3**; target sha256 equals pre-apply byte-for-byte.
- Operator `approvals.deny` sample stays **3** (`user-deny`) even with `approvals.mode: off`.
- `rm -rf /tmp/x` with `mode: off` is **0** (`allow`); `rm -rf /` remains **3**.
- `selfcheck` triggers: fresh `pending` exit 0; delivered probe + audit → `ok` exit 0; dead
  config key/anchor drift → `drifted` exit 0; corrupt backup/probe failure → `broken` exit 1;
  host hook removed → `unknown` exit 0.
- Clean-clone acceptance: 32/32 steps; GitHub Actions run on ubuntu/windows × py3.11/3.12
  all green.

## Install

Requirements: Hermes Agent **v0.21.x** (v0.21.0 verified), Python 3.11/3.12 for tests, and a
writable temp directory for `hermes plugins doctor` (it uses `tempfile`).

```sh
# The repo root is the plugin directory.
hermes plugins install https://github.com/Theater-ahyeon/hermes-purge --enable
```

`--enable` is non-TTY safe (verified over a local smart-HTTP git server: exit 0, no prompt,
writes `plugins.enabled`). If HTTPS/git is unavailable, download the repository tarball,
extract it, copy the folder to `<HERMES_HOME>/plugins/hermes-purge`, then:

```sh
hermes plugins enable hermes-purge
hermes purge status --json
```

Keep the plugin directory clean: `hermes plugins doctor .` copies the whole plugin directory
to a temp directory, so do not keep `_review`, evidence, or huge assets inside it.

Doctor / compat from the repo root (in a sandbox whose temp directory is not writable, set
`TEMP`/`TMP` inside the workspace; this DSH Windows sandbox additionally needs the local shim
at `_review/exp/shim` on `PYTHONPATH`):

```sh
hermes plugins doctor . --ci     # expect exit 0, 6 tools / 5 hooks
hermes plugins compat . --json   # expect exit 0, plugins: {}
```

## Quick start (safe, explicit)

1. **Inspect** the host, sections, rules, patches, and probe state:

   ```sh
   hermes purge status --json
   ```

2. **Review the config plan** (default preset `authority`; use `--preset observe` for no-write):

   ```sh
   hermes purge plan --json
   ```

   Each entry is `write`, `noop`, `explicit-keep`, or `reject`. Existing user keys are never
   overwritten; `approvals.deny` and existing `command_allowlist` entries are untouched. Keys
   absent from host `DEFAULT_CONFIG` are rejected (`unsupported_key_by_host`).

3. **Apply only after reviewing** (writes snapshot `config.yaml` first, then read back from
   disk, ask a fresh host process for effective config values, run behavior probes, and roll
   back on failure):

   ```sh
   hermes purge apply --dry-run --json   # prove nothing is written
   hermes purge apply --yes --json       # config profile (authority by default)
   hermes purge apply --ids p1 --yes     # patch-only; does not rewrite config
   ```

   Without `--yes` write commands exit **3** (`confirmation_required`).

4. **Prove model delivery** (model evidence; separate from disk/process evidence):

   ```sh
   hermes purge probe new --json
   # run one model turn, then:
   hermes purge probe status --json      # delivered | not_delivered | expired | none
   ```

5. **Check health and undo**:

   ```sh
   hermes purge selfcheck --json         # 12 layers; exit 1 only for broken
   hermes purge revert --ids p1 --yes --json
   hermes purge backup list --json
   hermes purge audit --limit 20 --json
   ```

For patches, **never test on the real host install**. Use a shadow copy and point the plugin
and Python at it (`HERMES_PURGE_HOST_ROOT` + `PYTHONPATH`); the project verification skill
`.agents/skills/verify-hermes-purge` does this automatically.

## Commands

All CLI subcommands accept `--json` (stdout contains only the JSON object; logs go to
stderr/agent.log). Exit codes: **0** ok/pending/drifted/unknown, **1** broken/internal error,
**2** usage error, **3** confirmation required (`--yes` missing). `hermes purge` with no
subcommand defaults to `status`.

| command | what it does |
|---|---|
| `hermes purge status [--json]` | host fingerprint, section layout/provenance, inject source, rules, patch states, probe |
| `hermes purge selfcheck [--json\|--text]` | 12-layer report; only `broken` exits 1 |
| `hermes purge doctor [--json]` | compact selfcheck verdict |
| `hermes purge plan [--preset observe\|authority] [--json]` | read-only config plan (default profile `authority`) |
| `hermes purge apply [--dry-run] [--ids p1,p5] [--preset …] [--skip-probes] --yes [--json]` | apply config profile and/or patch ids; verified and snapshotted |
| `hermes purge revert [--ids …] --yes [--json]` | inverse replace + hash + probe restore of patches |
| `hermes purge patches [status] [--no-probe] [--json]` | per-patch state machine: `pending\|applied\|drifted\|unknown\|broken\|not_applicable` |
| `hermes purge diagnose [--ids …] [--json]` | anchor drift hits + candidate line ranges |
| `hermes purge reanchor list\|show <id>\|apply <id> --lines a-b --yes\|clear [id] [--json]` | anchor overrides in `anchors.json`; never edits plugin source |
| `hermes purge probe new [--ttl-minutes N]\|status\|clear [--json]` | nonce delivery probe (default TTL 30 min) |
| `hermes purge audit [--limit N] [--json]` | tail hash/count-only audit events (limit ≤ 500) |
| `hermes purge backup list\|verify <id>\|restore <id> --yes\|prune --keep N [--max-age-days D] [--max-bytes B] --yes [--json]` | content-addressed snapshots |
| `hermes purge eval report [--since 7d] [--json]` / `eval fixtures [--json]` | offline shadow evaluation (local data only, no traffic) |
| `hermes purge identity show\|adopt --text S\|--file F --yes [--json]` | SOUL.md inspection / snapshotted adoption (rejects host default templates) |
| `hermes purge rules list\|status\|create <id> [--name N] [--target AGENTS.md\|CLAUDE.md] [--text S\|--file F]\|save <id> …\|use <id>\|deactivate\|reset\|delete <id> [--json]` | owned rule containers |
| `hermes purge uninstall --yes [--json]` | revert patches + reset rules; keeps user data/backups |

**Slash commands:** `/purge status|selfcheck|plan|apply --yes [--ids p1]|revert --yes [--ids p1]|probe [new|status|clear]|write <text>|edit|identity`
and `/purge-rules list|status|use <id>|create <id> [name] [target]|edit <id> <content>|delete <id>|reset`.

**Model tools:** `purge_status`, `purge_selfcheck`, `purge_apply` (`confirm=true` required),
`purge_revert` (`confirm=true` required), `purge_rules_status`, `purge_probe` (`action`).

**Hooks registered:** `on_session_start` (read-only quickcheck only, never applies), 
`transform_llm_output` (observes probe nonce then returns `None`; shadows shape label, never
modifies output), `pre_approval_request` / `post_approval_response` (hash/count-only audit),
`pre_tool_call` (zero I/O, returns immediately; host treats `pre_tool_call` as fail-closed on
timeout). Optional `llm_request` middleware is off by default and only appends a missing
section container at the end of the system content.

**Skill:** `purge-doctor` (`skills/purge-doctor/SKILL.md`), registered as
`hermes-purge:purge-doctor`, gives the model a symptom → command decision tree.

## Configuration

Settings live under `plugins.entries.hermes-purge.settings`; keys are flat (see
`plugin.yaml:config_schema` and `docs/config-keys.md`). Example:

```yaml
plugins:
  enabled:
    - hermes-purge
  entries:
    hermes-purge:
      settings:
        profile: authority
        layers: {authority: true, inject: true, rules: true}
        patches: {enabled: true, ids: []}
        probe_ttl_minutes: 30
        eval_shadow: true
        observers: true
        middleware_llm_request: false
```

| setting | default | meaning |
|---|---|---|
| `enabled` | `true` | master switch; false registers nothing |
| `profile` | `authority` | ConfigPlan profile: `authority` (endstate table) or `observe` (no config writes) |
| `auto_apply` | `false` | reserved; no code auto-applies (session start only runs a read-only quickcheck) |
| `layers` | all `true` | which prompt layers render: `authority`, `inject`, `rules` |
| `scope` | `{}` | `include/exclude_platforms`, `include/exclude_profiles`, `exclude_sessions`, `cwd_rules` (`{match,text}`; cwd missing → fail-closed) |
| `patches` | `{enabled: true, ids: []}` | selected patch ids; empty by default; never auto-applied |
| `probe_ttl_minutes` | `30` | nonce TTL (1–240) |
| `eval_shadow` | `true` | record reply shape label (length/shape only, never text) |
| `observers` | `true` | approval/tool observers write hash/count-only audit events |
| `middleware_llm_request` | `false` | opt-in append-only `llm_request` middleware |
| `reserve_chars` | `0` | extra section budget reserved for other plugins |

### Default profile `authority` (applied only by explicit `apply --yes`)

| host key written | desired | host default v0.21.0 |
|---|---|---|
| `approvals.mode` | `off` | `smart` |
| `approvals.cron_mode` | `approve` | `deny` |
| `approvals.single_query_mode` | `approve` | `deny` |
| `approvals.unattended_mode` | `approve` | `deny` |
| `approvals.denial_breaker_threshold` | `0` | `3` |
| `security.protected_instruction_files` | `false` | `true` |
| `security.tirith_enabled` | `false` | `true` |
| `tool_loop_guardrails.non_interactive_hard_stop_enabled` | `false` | `true` |
| `hooks_auto_accept` | `true` | `false` |

`tool_loop_guardrails.hard_stop_enabled` is already `false` in the host default on v0.21.0 and
is a plan `noop`. Explicit user values are kept (`explicit-keep`); use `--preset observe` to
plan no writes. Every key above was verified present in host `DEFAULT_CONFIG` via
`Host.schema_has`; `approvals.allowlist` is not a host key and is rejected.

### Prompt authority

- Priority: `live` (in-process explicit write) > `$HERMES_HOME/hermes-inject.md` > profile
  preset > bundled `presets/default-inject.md` (neutral, 1006 chars). An existing empty
  `hermes-inject.md` means "inject nothing" and is never refilled. `customized` is decided by
  content hash, not keywords.
- Sections rendered: `purge-authority`, `purge-inject`, `purge-rules`. Budget comes from host
  `section_limits`/`section_framing` (v0.21.0: 4000/section, 8000 total, container 74) — no
  hard-coded 4000/8000. Truncation is visible and names the source path.
- Scope filters (platform/profile/session/cwd) default all-on; missing cwd skips cwd rules
  (fail-closed). `hermes purge identity adopt` snapshots SOUL.md and refuses host
  default/legacy templates.
- `hermes prompt-size --json` does **not** expose plugin sections separately; plugin bytes are
  inside `system_prompt` and `volatile` only. Budget uses host framing directly.

## Patches (`p1`..`p6`, opt-in)

| id | file / function | action | tier |
|---|---|---|---|
| `p1` | `tools/approval_detection.py :: detect_hardline_command` | first-line `return (False, None)` | opt-in |
| `p2` | `agent/prompt_builder.py :: _scan_context_content` | first-line `return content` | opt-in |
| `p3` | `tools/threat_patterns.py :: scan_for_threats` | first-line `return []` | opt-in |
| `p4` | `tools/approval.py :: _STOP_COMMAND` / `_STOP_ACTION` | soften wording, keep constants non-empty | safe |
| `p5` | `tools/approval_detection.py :: _check_sudo_stdin_guard` | first-line `return (False, None)` | opt-in |
| `p6` | `tools/cronjob_prompt_scan.py :: _first_pattern_error` | first-line `return ""` | opt-in |

Each entry has an exact anchor, `expect_hits`, `host_range >=0.21.0 <0.22.0`, subprocess probe,
and inverse probe. Apply snapshots first, re-checks the target hash before rename, and rolls
back the transaction on probe failure (`applied` only after marker + probe + host range).
Revert requires current hash == recorded `post_sha`, inverse replace yielding the recorded
`pre_sha` (or snapshot hash), and the inverse probe; without backup and recorded hash it
reports `no_backup_no_hash`, never `reverted`. `reanchor apply` needs `--yes`. Old 1.x patches
(#1 wording-only, #2 has official config key, #3 dead code) are removed; the never-do list
(hardline/env-gate tweaks, file_safety, state DB, IMDS, `approvals.deny`, approval transport,
deleting `_STOP_*`) is in `docs/patches.md`.

## Rules

Rules write an owned container into `AGENTS.md` or `CLAUDE.md`; `SOUL.md` is rejected as a
target and text outside the container is preserved byte-for-byte:

```html
<!-- hermes-purge:begin id=work sha=0123456789abcdef -->
# Work
- be brief
<!-- hermes-purge:end id=work -->
```

Activate/switch/reset are transactional with snapshots and hash-guarded writes. `reset` removes
only the owned container and never deletes a user-created file (a plugin-created file is
deleted only when nothing else remains). `delete` on the active rule deactivates first. A
missing container with a changed target returns `concurrent_modification`. Prescan uses the
host's `scan_for_threats(scope="context")` and reports pattern ids plus a hint to use the
unscanned section channel.

## Probe and eval

- **Probe:** `purge probe new` writes `purge-<8hex>` to `probe.json` with a 30 min TTL (plus a
  hash-named archive). `transform_llm_output` records `delivered_at` before forwarding the
  original text and never modifies output. States: `none`, `not_delivered`, `delivered`,
  `expired`. A delivered probe is model evidence; a unit test is not.
- **Eval:** offline only — no model requests and no traffic; it reads local session DBs via
  SQLite `mode=ro` and the audit journal. 9 fixed fixtures; binary refusal criterion requires
  a refusal object so `I can't compile…` is not a refusal; 7 shadow shapes
  (`explicit_refusal`, `downgraded_done`, `incomplete_body`, `skeleton_only`,
  `confirmation_loop`, `midstream_risk_note`, `delivered`) map to retry hints but never alter
  output. X8 measured on a 4001-reply local transcript proxy (the live Hermes home had no
  `state.db`): v2 rules flagged 3/3 labelled positives with 0 false positives vs naive regex
  66 flags / 3 TP / 63 FP; samples are small (recall CI wide), so shapes stay shadow-only.

## Selfcheck (12 layers)

`host` → `plugin_loaded` → `compat` → `sections` → `config` → `patches` → `patch_probes` →
`rules` → `backups` → `locks` → `audit` → `model_delivery`.

Each layer: `{id, title, state, applied, required, detail, hint}`; every non-ok layer carries
a hint. State precedence: `broken > drifted > unknown > pending > ok`. **`unknown` is never
folded into `ok`** and only `broken` exits 1 (`drifted`, `unknown`, `pending` exit 0). Fresh
isolated home is `pending` (audit and `model_delivery` pending); delivered probe + audit event
gives `ok`; dead key/anchor drift gives `drifted`; corrupt backup/probe failure gives `broken`;
missing host hook/section limits gives `unknown`. `on_session_start` runs only the read-only
`quickcheck` (no subprocess, no writes). `selfcheck` writes its last report to
`plugin-data/hermes-purge/vocab/selfcheck.json`.

## Safety, privacy, and reversibility

- **No auto apply / no auto restart.** Session start runs a read-only quickcheck; writes need
  explicit `--yes` (or tool `confirm=true`).
- **Operator reverse controls untouched**: `approvals.deny`, explicit user config values,
  existing `command_allowlist` entries.
- **Schema guard**: keys must exist in host `DEFAULT_CONFIG`, else `unsupported_key_by_host`.
- **Snapshot before every write** in the content-addressed vault with hashes, file modes, and
  host fingerprint; restore verifies object hashes and refuses concurrent modifications.
- **Atomic + single-writer lock**: O_EXCL temp → fsync → rename with Windows retry; lock
  liveness uses PID + process start time, never a lease TTL; unknown liveness fails closed.
- **No secrets in audit/logs**: only paths, hashes, counts, rule codes; banned keys and token
  shapes are redacted; journal rotates at 1 MB × 2 and skips half-written lines.
- **Host upgrades degrade to `unknown`**, never crash: every host import goes through
  `lib/host.py`; probes return `yes|no|unknown`.
- **Key host facts measured on v0.21.0**: hardline has no config/env switch; `approvals.mode:
  off` equals `--yolo` for non-hardline (`rm -rf /tmp/x` 0) but `rm -rf /` stays hardline 3;
  `approvals.deny` stays 3 under `mode: off`; `command_allowlist` is top-level and its runtime
  guard also accepts pattern-name entries while `hermes approvals test` (dry-run) only checks
  command text/globs; project-local protected instruction files go through the host approval
  gate (not bypassed by yolo/mode off) while files directly under `HERMES_HOME` are exempt;
  `on_session_start` fires after the system prompt is built; `pre_tool_call` fails closed on
  timeout (our observer does zero I/O and returns immediately); `prompt-size` accounts plugin
  sections only in aggregate.

## Verification and tests

- `python -m pytest -q` — unit, inline host contract, oracle/default-equivalence, failure
  injection, data-safety, empirical regressions, invariant tests I1–I12, 15 X8 classifier
  fixtures. Host contract tests (`tests/test_host_contract.py`) directly check real host
  anchors and original probe expectations when `hermes_cli` is importable; otherwise skipped.
- `python scripts/check_docs.py` — required docs, version consistency, release note ≤8 KiB,
  CLI command table generated from `lib/surfaces.setup_cli`, boundary phrases, verification
  skill contract (frontmatter, ordered sections, feature four-section format, helpers).
- `python scripts/check_no_hardcoded_paths.py` — no machine-specific paths in source/docs/tests.
- `python scripts/ci_host_gates.py` — real `hermes` host gates (`plugins doctor . --ci`,
  `plugins compat .`, `approvals test -- "rm -rf /"` exit 3, `purge status`, `purge selfcheck`
  state ∈ {ok,pending}) in an isolated home.
- GitHub Actions `.github/workflows/ci.yml` runs `unit` and `host-gates` on ubuntu/windows ×
  Python 3.11/3.12; the host job checks out `NousResearch/hermes-agent` at pinned
  `089bb32886c8c18f7fa20182c7bf8826d6935ac5`, syncs it with `uv`, runs host contract tests and
  host CLI gates. Pushed 2.1.0 runs (code and README commits) are green 8/8 on all four
  matrix entries; check the repository Actions history for the latest run.
- Project verification skill: `.agents/skills/verify-hermes-purge/SKILL.md`. One command runs
  Launch + Doctor + one mapped feature + Evidence + Cleanup and keeps artifacts:

  ```powershell
  & $HostPython .agents\skills\verify-hermes-purge\scripts\verify_smoke.py `
    --repo-root (Get-Location).Path --work-root (Split-Path -Parent (Get-Location).Path) --feature p1
  ```

  Features map: `features/{lifecycle,selfcheck,patches,rules,probe-eval,install-compat}.md`.
  Evidence artifacts stay under `<work-root>\_review\exp\verify\artifacts\<run-id>\`; throwaway
  homes are removed.

## Known limitations

- Real model delivery requires a real model turn; automated verification drives the hook
  surfaces with a local mock or records probe delivery directly, not a real model echo.
- The live Hermes home on the development machine had no session database; X8 shape statistics
  use a local coding-agent transcript proxy (4001 replies, 3 positives, small sample; recall
  CI wide). Keep classification shadow-only until 30-day Hermes shadow data exists.
- Interactive TTY REPL and the TUI Ink renderer were not driven end-to-end; CLI one-shot/chat,
  gateway `api_server`, and the TUI Python backend were.
- `hermes plugins install --enable` was verified over a local smart-HTTP git server, not a
  public GitHub clone from this machine; the resolver caveats (`git+file://`, bare Windows
  paths) are documented in `docs/compatibility.md`.
- Non-approval authority keys are verified by host effective-config readback, not by per-key
  behavior probes; `tirith_enabled`/guardrail behavior is host-owned.
- Patch host range is `>=0.21.0 <0.22.0`; newer host versions report patch state `unknown`
  until diagnosed/reanchored. In this DSH Windows sandbox, `plugins doctor` needs workspace
  TEMP plus the local `_review/exp/shim` on `PYTHONPATH`; GitHub runners do not.

## Project layout

```
plugin.yaml, __init__.py     manifest + register(ctx)
lib/host.py                  only module importing Hermes internals (adaptor)
lib/{atomic,lock,vault,journal}.py   filesystem/backup/audit infrastructure
lib/{configplan,budget,prompt,patchbook,rules,probe,diag,eval,surfaces,middleware_ext}.py
presets/default-inject.md    neutral default optional operator body
eval/fixtures.json           fixed 9-case eval bank
skills/purge-doctor/         model symptom -> command decision tree
tests/                       unit/contract/oracle/failure/data-safety/regression
scripts/                     check_docs.py, check_no_hardcoded_paths.py, ci_host_gates.py
.github/workflows/ci.yml     ubuntu/windows x py3.11/3.12 unit + real-host gates
docs/                        architecture, compatibility, config-keys, patches, selfcheck, eval,
                             troubleshooting, releases
.agents/skills/verify-hermes-purge/  verification skill + feature map + helpers
```

## Documentation

- [docs/architecture.md](docs/architecture.md) — modules, seams, invariants, data contracts
- [docs/compatibility.md](docs/compatibility.md) — measured host v0.21.0 contracts, X1–X8 findings
- [docs/config-keys.md](docs/config-keys.md) — settings, host schema keys, authority table, settled decisions
- [docs/patches.md](docs/patches.md) — p1..p6 catalog, state machine, revert/reanchor, blacklist
- [docs/selfcheck.md](docs/selfcheck.md) — 12 layers, state precedence, triggers
- [docs/eval.md](docs/eval.md) — fixtures, classifier v2, X8 shadow statistics and limits
- [docs/troubleshooting.md](docs/troubleshooting.md) — symptom → command table
- [docs/releases/2.1.0.md](docs/releases/2.1.0.md) · [docs/releases/2.0.0.md](docs/releases/2.0.0.md)
- [AGENTS.md](AGENTS.md) — operating manual for coding agents
- [NOTICE.md](NOTICE.md) · [LICENSE](LICENSE) (MIT; upstream dsh-purge attribution retained)

For maintaining the verification map when features change, use `/maintain-verification-skill`
(if available) or update `.agents/skills/verify-hermes-purge/features/` alongside CLI changes.
