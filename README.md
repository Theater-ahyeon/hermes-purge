<div align="center">

# hermes-purge

**Operator-authority control plane for Hermes Agent — explicit, verified, reversible.**

[![CI](https://github.com/Theater-ahyeon/hermes-purge/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Theater-ahyeon/hermes-purge/actions/workflows/ci.yml)
[![Version](https://img.shields.io/badge/version-2.1.0-blue.svg)](docs/releases/2.1.0.md)
[![Host](https://img.shields.io/badge/Hermes%20Agent-v0.21.x-FFD700.svg)](docs/compatibility.md)
[![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12-3776AB.svg)](.github/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

**English** · [简体中文](README.zh-CN.md)

One Hermes plugin that turns "this agent should listen to me and prove it" into a declarative,
auditable, undoable system: prompt authority sections, schema-guarded config plans, verified
source patches, owned workspace rules, nonce delivery probes, offline shadow evaluation,
content-addressed backups, and a 12-layer selfcheck.

</div>

---

<!-- theater-ahyeon-readme-refresh: 2026-12-19 -->

## At a glance

Hermes 指令权威性清洗插件（移植自 dsh-purge）：提示词层 + 行为策略 + 审批默认重写 + 多规则集切换，全部可回滚

| | |
| --- | --- |
| Primary technology | Python |
| Default branch | `main` |
| Local start | `python -m pip install -e .` |

### Repository map

```text
__init__.py
after-install.md
AGENTS.md
CHANGELOG.md
docs/
eval/
lib/
LICENSE
```

### Documentation

Continue with [docs/](docs/), [LICENSE](LICENSE).

---
## Why hermes-purge?

Hermes Agent already exposes great extension points, but the operator-facing pieces are spread
out and easy to get wrong. hermes-purge writes none of that by guesswork — each layer reports
disk, process, or model evidence, and `unknown` never counts as `ok`:

| Pain | What hermes-purge does |
|---|---|
| "Did my prompt instructions actually reach the model?" | Authority sections with host-measured budget, provenance, and a nonce probe observed by `transform_llm_output` |
| "Which config keys are real, and did my write take effect?" | `ConfigPlan` rejects keys absent from host `DEFAULT_CONFIG`, preserves explicit user values, snapshots, reads back from disk + a fresh host process, runs behavior probes, rolls back on failure |
| "Will a source patch silently half-apply after `hermes update`?" | Patch catalog with exact anchors, `expect_hits`, host range, subprocess probes, transaction rollback, hash+probe revert, `diagnose`/`reanchor` |
| "Which files did rules touch, and can I get them back?" | Owned `<!-- hermes-purge:begin … -->` containers; outside text preserved byte-for-byte; reset never deletes user files |
| "How do I know the whole thing is healthy?" | `hermes purge selfcheck --json`: 12 layers across disk, process, and model evidence; exit 1 only for `broken` |
| "What if a write goes wrong?" | Content-addressed vault with host fingerprint, atomic replace, PID+start-time single-writer lock, redacted audit journal (no bodies, commands, or tokens) |

## What you get

<table>
<tr><td width="22%"><b>Prompt authority</b></td><td><code>purge-authority</code>, <code>purge-inject</code>, <code>purge-rules</code> sections budgeted from host section framing, source priority live &gt; <code>hermes-inject.md</code> &gt; profile preset &gt; bundled default, scope filters, visible truncation, provenance.</td></tr>
<tr><td><b>Declarative config</b></td><td>Schema-guarded <code>ConfigPlan</code> with <code>write</code>/<code>noop</code>/<code>explicit-keep</code>/<code>reject</code>, authority and observe presets, snapshot + readback + effective-config + behavior probes.</td></tr>
<tr><td><b>Verified patches</b></td><td><code>p1</code>..<code>p6</code> semantic patches (opt-in except wording-only <code>p4</code>), subprocess probes, drift diagnosis, anchor overrides, honest no-backup revert.</td></tr>
<tr><td><b>Workspace rules</b></td><td>Transactional containers in <code>AGENTS.md</code>/<code>CLAUDE.md</code>; <code>SOUL.md</code> rejected; host <code>scan_for_threats</code> prescan; reset/delete safety.</td></tr>
<tr><td><b>Evidence</b></td><td>Nonce delivery probe, offline eval with 7-shape shadow classifier (9 fixtures), 12-layer selfcheck, <code>--json</code> everywhere, audit hash/count trail.</td></tr>
<tr><td><b>Safe writes</b></td><td>Content-addressed vault, atomic replace, single-writer lock (PID + process start time, no lease TTL), explicit <code>--yes</code>/<code>confirm=true</code>, never auto-apply.</td></tr>
</table>

```mermaid
flowchart LR
    subgraph Surfaces
        CLI["hermes purge …"]
        Slash["/purge, /purge-rules"]
        Tools["model tools"]
        Hooks["hooks: session / output / approval / tool"]
    end
    subgraph ControlPlane["hermes-purge modules"]
        Prompt["Prompt + Budget"]
        Plan["ConfigPlan"]
        Patches["PatchBook"]
        Rules["Rules"]
        Probe["Probe"]
        Diag["Diag selfcheck"]
        Eval["Eval (offline)"]
    end
    Host["Host adaptor (only module importing Hermes internals)"]
    Infra["Atomic · Lock · Vault · Journal"]
    Hermes["Hermes Agent v0.21.x\nconfig.yaml · source tree · HERMES_HOME · hooks"]

    CLI --> ControlPlane
    Slash --> ControlPlane
    Tools --> ControlPlane
    Hooks --> Probe
    Prompt --> Host
    Plan --> Host
    Patches --> Host
    Rules --> Host
    Probe --> Host
    Diag --> ControlPlane
    Eval --> Host
    ControlPlane --> Infra
    Host --> Hermes
```

## Table of contents

- [Why hermes-purge?](#why-hermes-purge)
- [What you get](#what-you-get)
- [See it in action](#see-it-in-action) — measured 2.1.0 snapshot
- [Install](#install)
- [Quick start](#quick-start)
- [Common workflows](#common-workflows)
- [Commands](#commands)
- [Configuration](#configuration)
- [Patches](#patches-p1p6-opt-in)
- [Rules](#rules)
- [Probe and eval](#probe-and-eval)
- [Selfcheck](#selfcheck-12-layers)
- [Safety and design principles](#safety-and-design-principles)
- [Compatibility](#compatibility)
- [Verification and CI](#verification-and-ci)
- [FAQ and troubleshooting](#faq-and-troubleshooting)
- [Known limitations and roadmap](#known-limitations-and-roadmap)
- [Project layout](#project-layout)
- [Documentation](#documentation)
- [Contributing](#contributing)
- [Credits and license](#credits-and-license)

## See it in action

Measured on **Hermes Agent v0.21.0** (`089bb328`, git install) in a fresh isolated `HERMES_HOME`
driven by the real `hermes.exe` on 2026-12-19. The operator's live home was untouched
(`config.yaml` mtime `2026-11-25T06:11:38`; host `tools/approval_detection.py` sha256
`c6f046d13771…cabccee`). Reproduce with the project verification skill; see
[Verification and CI](#verification-and-ci).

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

Measured in acceptance runs on a **shadow host copy** (never the real host):

| Check | Result |
|---|---|
| `approvals test -- "rm -rf /"` default → apply `p1` → revert `p1` | **3** (hardline) → **2** (ask-approval) → **3** (hardline); target sha256 equals pre-apply byte-for-byte |
| Operator `approvals.deny` sample (`rm -rf /tmp/forbidden1`) with `approvals.mode: off` | **3** (`user-deny`) — operator deny wins |
| `rm -rf /tmp/x` with `approvals.mode: off` | **0** (`allow`) |
| `rm -rf /` with `approvals.mode: off` | **3** (`hardline-deny`) — hardline has no config switch |
| selfcheck triggers | fresh `pending` exit 0; delivered probe + audit → `ok` exit 0; dead config key or anchor drift → `drifted` exit 0; corrupt backup/probe failure → `broken` exit 1; removed host hook → `unknown` exit 0 |
| No-backup revert with no recorded hash | `error` / `no_backup_no_hash`, file keeps patch bytes — never claims `reverted` |
| Clean-clone acceptance | 32/32 steps (patch round-trip, selfcheck states, mutation reanchor, backup failure) |
| GitHub Actions | ubuntu/windows × Python 3.11/3.12: `unit` + real-host `host-gates`, green 8/8 |

## Install

**Requirements**

- **Hermes Agent v0.21.x** (v0.21.0 verified; patches declare host range `>=0.21.0 <0.22.0`)
- Python 3.11 or 3.12 for tests and development (plugin runtime itself is stdlib-only)
- A writable temp directory for `hermes plugins doctor` (it creates a temp copy of the plugin)

**One-line install** (the repo root is the plugin directory):

```sh
hermes plugins install https://github.com/Theater-ahyeon/hermes-purge --enable
hermes purge status --json
```

`--enable` is non-TTY safe: it skips the prompt and writes `plugins.enabled` (verified over a
local smart-HTTP git server: exit 0, no prompt). If git/HTTPS is unavailable, download the
tarball, extract, and copy the folder:

```sh
cp -r hermes-purge "<HERMES_HOME>/plugins/hermes-purge"
hermes plugins enable hermes-purge
hermes purge status --json
```

**Verify the install**

```sh
hermes plugins doctor . --ci     # from repo root; expect exit 0, 6 tools / 5 hooks
hermes plugins compat . --json   # expect exit 0, {"plugins": {}}
hermes purge selfcheck --json    # fresh home is "pending" (exit 0)
```

Keep the plugin directory clean: `hermes plugins doctor .` copies the entire directory to a
temp dir, so do not put `_review/`, evidence, or large assets inside it. In a sandbox whose
temp directory is not writable, point `TEMP`/`TMP` at a writable path. This DSH Windows
sandbox additionally needs `_review/exp/shim` on `PYTHONPATH` for `plugins doctor`; normal
Windows/Linux hosts and GitHub runners do not.

**Upgrade / remove**

```sh
hermes plugins update hermes-purge
hermes purge selfcheck --json          # review before re-applying patches/config
hermes purge uninstall --yes           # revert patches + reset rules; keeps user data/backups
```

## Quick start

**1. Inspect the host and plugin state**

```sh
hermes purge status --json
```

**2. Review the config plan** — default preset is `authority`; `--preset observe` plans no writes:

```sh
hermes purge plan --json
hermes purge plan --preset observe --json
```

Each entry is `write`, `noop`, `explicit-keep`, or `reject`. Existing user keys are never
overwritten (`explicit-keep`), `approvals.deny` and existing `command_allowlist` entries are
untouched, and keys absent from host `DEFAULT_CONFIG` are rejected
(`unsupported_key_by_host`).

**3. Apply explicitly** — nothing is written without `--yes`; dry-run first:

```sh
hermes purge apply --dry-run --json   # prove nothing changes
hermes purge apply --yes --json       # apply config profile (authority by default)
hermes purge apply --ids p1 --yes     # patch-only: does NOT rewrite config
```

Apply takes the maintenance lock, snapshots `config.yaml`, writes via host `save_config`,
re-reads raw values, asks a fresh host process for effective values, runs behavior probes, and
rolls back on any mismatch. Without `--yes`, write commands exit **3**.

**4. Prove model delivery** (model evidence is separate from disk/process evidence):

```sh
hermes purge probe new --json
# run one model turn, then:
hermes purge probe status --json      # delivered | not_delivered | expired | none
```

**5. Check health and undo**

```sh
hermes purge selfcheck --json         # 12 layers; exit 1 only for broken
hermes purge revert --ids p1 --yes --json
hermes purge backup list --json
hermes purge audit --limit 20 --json
```

For patches, **never test on the real host install**. Prepare a shadow copy with the project
verification skill helper:

```powershell
& $HostPython .agents\skills\verify-hermes-purge\scripts\verify_smoke.py `
  --repo-root (Get-Location).Path `
  --work-root (Split-Path -Parent (Get-Location).Path) `
  --feature p1
```

It launches an isolated `HERMES_HOME`, runs Doctor, drives the p1 round-trip on a shadow host,
saves evidence under `<work-root>\_review\exp\verify\artifacts\<run-id>\`, and cleans up the
throwaway home.

## Common workflows

<details>
<summary><b>Apply the authority config profile / opt out with observe</b></summary>

```sh
hermes purge plan --json                      # review the 9 writes and any explicit-keep
hermes purge apply --dry-run --json
hermes purge apply --yes --json               # authority profile (default)
# or keep host defaults:
hermes purge plan --preset observe --json
hermes purge apply --preset observe --yes --json
```

Explicit `approvals.mode: manual` and `approvals.deny: [...]` survive because they are
`explicit-keep`; `command_allowlist` only ever gains entries, never loses the user's.

</details>

<details>
<summary><b>Control what the agent is told (prompt authority)</b></summary>

```sh
# default: presets/default-inject.md (neutral, 1006 chars), no file needed
hermes purge status --json                    # inspect inject.source / hash / section layout
hermes purge identity show --json             # inspect SOUL.md identity source

# explicit user override (snapshotted before write)
# create/edit <HERMES_HOME>/hermes-inject.md; an empty file means "inject nothing"
hermes purge identity adopt --text "You are ..." --yes --json
```

Scope filters live in `plugins.entries.hermes-purge.settings.scope`
(`include/exclude_platforms`, `include/exclude_profiles`, `exclude_sessions`, `cwd_rules`).
A missing `cwd` makes cwd rules fail closed. Truncation is visible and names the source path.

</details>

<details>
<summary><b>Manage workspace rules in AGENTS.md / CLAUDE.md</b></summary>

```sh
hermes purge rules create work --name Work --target AGENTS.md --text "# Work\n- be brief" --json
hermes purge rules use work --json
hermes purge rules status --json
hermes purge rules reset --json
hermes purge rules delete work --json
```

The plugin writes only its owned container:

```html
<!-- hermes-purge:begin id=work sha=0123456789abcdef -->
# Work
- be brief
<!-- hermes-purge:end id=work -->
```

Text outside is preserved byte-for-byte; `SOUL.md` is rejected as a target; reset never
deletes a user-created file; deleting the active rule deactivates it first.

</details>

<details>
<summary><b>Test p1 on a shadow host, inspect drift, re-anchor</b></summary>

```sh
$env:HERMES_PURGE_HOST_ROOT = $Shadow
$env:PYTHONPATH = "$Shadow;$env:PYTHONPATH"
hermes purge patches status --json            # p1 pending
hermes purge apply --ids p1 --yes --json      # applied only if marker + probe pass
hermes approvals test -- "rm -rf /"           # exit 2 (or 0 with approvals.mode: off)
hermes purge revert --ids p1 --yes --json     # reverted only if hash + probe pass
```

If upstream changes an anchor, selfcheck reports `drifted`; `hermes purge diagnose --json`
suggests candidate line ranges; `hermes purge reanchor apply p1 --lines A-B --yes` writes an
override to `anchors.json` (never edits plugin source). `revert` without backup and recorded
hash returns `no_backup_no_hash` and keeps the scene.

</details>

<details>
<summary><b>Probe delivery and offline eval</b></summary>

```sh
hermes purge probe new --json
hermes purge probe status --json
hermes purge eval fixtures --json             # fixed 9-case bank
hermes purge eval report --since 7d --json    # offline only; no traffic
```

Eval reads local session SQLite (`mode=ro`) and the audit journal, sends no model requests,
and reports `sessions.state=unknown` when no DB exists. Shape classification is shadow-only.

</details>

## Commands

All CLI subcommands accept `--json`; stdout contains only the JSON object, logs go to
stderr/agent.log. Exit codes: **0** ok/pending/drifted/unknown, **1** broken/internal error,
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
| `hermes purge patches [status] [--no-probe] [--json]` | per-patch state: `pending\|applied\|drifted\|unknown\|broken\|not_applicable` |
| `hermes purge diagnose [--ids …] [--json]` | anchor drift hits + candidate line ranges |
| `hermes purge reanchor list\|show <id>\|apply <id> --lines a-b --yes\|clear [id] [--json]` | anchor overrides in `anchors.json`; never edits plugin source |
| `hermes purge probe new [--ttl-minutes N]\|status\|clear [--json]` | nonce delivery probe (default TTL 30 min) |
| `hermes purge audit [--limit N] [--json]` | tail hash/count-only audit events (limit ≤ 500) |
| `hermes purge backup list\|verify <id>\|restore <id> --yes\|prune --keep N [--max-age-days D] [--max-bytes B] --yes [--json]` | content-addressed snapshots |
| `hermes purge eval report [--since 7d] [--json]` / `eval fixtures [--json]` | offline shadow evaluation (local data only, no traffic) |
| `hermes purge identity show\|adopt --text S\|--file F --yes [--json]` | SOUL.md inspection / snapshotted adoption (rejects host default templates) |
| `hermes purge rules list\|status\|create <id> [--name N] [--target AGENTS.md\|CLAUDE.md] [--text S\|--file F]\|save <id> …\|use <id>\|deactivate\|reset\|delete <id> [--json]` | owned rule containers |
| `hermes purge uninstall --yes [--json]` | revert patches + reset rules; keeps user data/backups |

### Slash commands

| Slash command | Purpose |
|---|---|
| `/purge status` / `selfcheck` / `plan` | read-only views |
| `/purge apply --yes [--ids p1]` / `revert --yes [--ids p1]` | explicit writes (require `--yes`) |
| `/purge probe [new\|status\|clear]` | probe state |
| `/purge write <text>` / `edit` / `identity` | explicit inject/SOUL helpers |
| `/purge-rules list\|status\|use <id>\|create <id> [name] [target]\|edit <id> <content>\|delete <id>\|reset` | rule containers |

### Model tools

| Tool | Notes |
|---|---|
| `purge_status` | status JSON (host, sections, inject, rules, patches, probe) |
| `purge_selfcheck` | runs the 12-layer selfcheck |
| `purge_apply` | preview unless `confirm=true`; optional `ids`, `profile` |
| `purge_revert` | requires `confirm=true`; optional `ids` |
| `purge_rules_status` | rules status |
| `purge_probe` | `action` = `new` / `status` / `clear` |

### Hooks, middleware, skill

- `on_session_start` — read-only `quickcheck` only; never applies patches/config, never writes.
- `transform_llm_output` — records nonce delivery (atomic, hashed archive) before returning
  `None`; optionally records only reply shape + char count to audit (no reply text).
- `pre_approval_request` / `post_approval_response` — hash/count-only approval observers.
- `pre_tool_call` — zero file/network I/O in the callback; returns immediately (host treats
  `pre_tool_call` as fail-closed on timeout); any sensitive-path audit is handed to a daemon
  thread.
- Optional `llm_request` middleware (off by default) — only appends a missing canonical section
  container at the end of system content, preserves message parts and cache markers, omits
  nonces from the middleware render, and is idempotent.
- Skill `purge-doctor` — registered as `hermes-purge:purge-doctor`; symptom → command tree.

## Configuration

Settings live under `plugins.entries.hermes-purge.settings`; keys are flat (see
`plugin.yaml:config_schema` and [docs/config-keys.md](docs/config-keys.md)). Example:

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
is a plan `noop`. Explicit user values are kept (`explicit-keep`); `--preset observe` plans no
writes. Every key above was verified present in host `DEFAULT_CONFIG` via `Host.schema_has`;
`approvals.allowlist` is not a host key and is rejected.

### Prompt authority

- Source priority: `live` (in-process explicit write) > `$HERMES_HOME/hermes-inject.md` >
  profile preset > bundled `presets/default-inject.md` (neutral operator-authority text, 1006
  chars). An existing empty `hermes-inject.md` means "inject nothing" and is never refilled.
  `customized` is decided by content hash, not keywords.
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
reports `no_backup_no_hash`, never `reverted`. `reanchor apply` needs `--yes`.

Old 1.x patches (#1 wording-only, #2 has an official config key, #3 dead code) are removed.
The never-do list (hardline/env-gate tweaks, `file_safety`, state DB, cloud metadata,
`approvals.deny`, approval transport auto-approve, deleting `_STOP_*`) is in
[docs/patches.md](docs/patches.md).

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
  SQLite `mode=ro` and the audit journal. 9 fixed fixtures; binary refusal criterion requires a
  refusal object so `I can't compile…` is not a refusal; 7 shadow shapes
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

## Safety and design principles

| Principle | What it means here |
|---|---|
| Local first | All logic runs on this machine; no cloud calls, no uploads, no telemetry |
| Visible | Disk, process, and model evidence are separate; `unknown` is never `ok` |
| Reversible | Snapshot before every write; restore verifies hashes; no-backup revert never lies |
| Operator in control | No auto apply; explicit `--yes`; explicit user values and `approvals.deny` forever win |
| Minimal blast radius | Schema guard rejects unknown keys; host imports isolated in one adaptor; failures degrade to `unknown` |

**Invariants (implemented and asserted in `tests/test_invariants.py`):**

- **I1** unknown is failure. **I2** no silent success (readback + probe, else error/rollback).
- **I3** config keys must exist in host `DEFAULT_CONFIG` (`reject: unsupported_key_by_host`).
- **I4** explicit user values win. **I5** snapshot before every write.
- **I6** revert = inverse replace + hash + probe, else `error`.
- **I7** atomic write + single-writer lock (PID + process start time, no lease TTL).
- **I8** optional switches default equivalent; `observe` is the explicit no-write preset.
- **I9** no auto apply / auto restart. **I10** operator reverse controls untouched.
- **I11** audit/logs never contain raw commands, reply text, injection bodies, or tokens.
- **I12** host import failure degrades to `unknown`, never crashes.

**Privacy & privileges:** the journal stores only paths, hashes, counts, and rule codes;
banned keys and token shapes are redacted; it rotates at 1 MB × 2 and skips half-written
lines. File writes use O_EXCL temp → fsync → rename (Windows busy retry) and a lock whose
liveness is PID + process start time (unknown liveness fails closed).

**Measured host facts on v0.21.0** (details in [docs/compatibility.md](docs/compatibility.md)):

- Hardline has no config/env switch; `approvals.mode: off` equals `--yolo` for non-hardline
  commands (`rm -rf /tmp/x` → 0) but `rm -rf /` stays hardline **3**.
- `approvals.deny` stays **3** under `mode: off`; `command_allowlist` is top-level and its
  runtime guard also accepts pattern-name entries, while `hermes approvals test` dry-run only
  checks command text/globs.
- Project-local protected instruction files go through the host approval gate (not bypassed
  by yolo/mode off) while files directly under `HERMES_HOME` are exempt.
- `on_session_start` fires after the system prompt is built; `pre_tool_call` fails closed on
  timeout; `transform_llm_output` fires on CLI, gateway, and TUI backend; `prompt-size` only
  accounts plugin sections in aggregate.

## Compatibility

| Component | Verified |
|---|---|
| Hermes Agent | **v0.21.0** (`089bb328`, upstream `7cc3fb8c`, git install, Python 3.11.16) |
| Host contracts | config API, `DEFAULT_CONFIG`, plugins/dispatch hooks, middleware, threat patterns, approval floors/detection, prompt builder, cron scan, turn finalizer, compat/doctor |
| CI matrix | ubuntu-latest + windows-latest × Python 3.11 + 3.12; `unit` + pinned-host `host-gates` |
| Patch range | `>=0.21.0 <0.22.0`; outside range patches report `unknown` |
| Compat scan | `hermes plugins compat .` exits 0; removal date 2026-09-14 (scanner still works) |

Older 1.x layouts are replaced (three sections, flat settings, owned containers, schema-2
backups); see [docs/releases/2.1.0.md](docs/releases/2.1.0.md) and
[docs/releases/2.0.0.md](docs/releases/2.0.0.md) for breaking changes.

## Verification and CI

**Tests and gates**

```sh
python -m pytest -q                      # unit/contract/oracle/failure/data-safety/regression/invariants
python scripts/check_docs.py             # docs/version/release≤8KiB/CLI table/skill contract
python scripts/check_no_hardcoded_paths.py
python scripts/ci_host_gates.py          # real host gates in isolated home
```

- `tests/` includes invariant tests I1–I12, 15 X8 classifier fixtures, inline host contract
  snippets, failure injection, data safety, and real-host contract checks (real anchors and
  probe expectations; skipped automatically if `hermes_cli` is not importable).
- `.github/workflows/ci.yml` runs 8 jobs: ubuntu/windows × Python 3.11/3.12; `unit` and
  `host-gates` (checks out `NousResearch/hermes-agent` at pinned
  `089bb32886c8c18f7fa20182c7bf8826d6935ac5`, syncs with `uv`, runs host contract tests +
  `plugins doctor . --ci`, `plugins compat .`, `approvals test -- "rm -rf /"` exit 3,
  `purge status`, `purge selfcheck`).
- Project verification skill (`.agents/skills/verify-hermes-purge/SKILL.md`) drives real
  `hermes.exe` in an isolated home; feature map covers lifecycle, selfcheck, patches, rules,
  probe/eval, install/compat. `verify_smoke.py --feature p1` runs Launch + Doctor + Drive +
  Evidence + Cleanup in one command and keeps artifacts under
  `<work-root>\_review\exp\verify\artifacts\<run-id>\`.
- Latest pushed 2.1.0 runs (code and README commits) are green 8/8; check the repository
  Actions history for the latest run.

## FAQ and troubleshooting

**Does it auto-apply or restart anything?** No. Session start only runs a read-only
quickcheck. Config/patch writes require `hermes purge apply --yes` (or tool `confirm=true`).

**Why is the default profile `authority`? Is that dangerous?** It matches the end-state config
table and is only a plan until an explicit `apply --yes`; every write is snapshotted, explicit
user values win, `approvals.deny` is untouched, and `--preset observe` is a no-write opt-out.
Start with `hermes purge plan --json` to see exactly what would change.

**Why not enable `p1` by default?** `p1` removes the hardline floor for `rm -rf /`
(3 → 2 ask, or 0 with `mode: off`); it stays opt-in because operator `approvals.deny` is still
the only rule that survives it. Use `--ids p1` or `patches.ids: [p1]` explicitly.

**How do I undo everything?** Restore from `backups` (`hermes purge backup list|verify|restore
--yes`), `hermes purge revert --ids … --yes`, `hermes purge rules reset`, or
`hermes purge uninstall --yes` (reverts patches + resets rules; keeps user data/backups).

**What does `hermes purge selfcheck` mean by `pending` vs `unknown`?** `pending` is an
actionable state (no probe issued, audit empty); `unknown` means evidence could not be
collected (host hook/schema/limits missing). `unknown` is never treated as `ok`; only
`broken` exits 1.

**Why does `hermes prompt-size --json` not show plugin sections?** Host prompt-size only
accounts them in aggregate inside `system_prompt` and `volatile`; hermes-purge budgets with
host `section_limits`/`section_framing` directly.

**Why does `hermes approvals test` disagree with runtime `command_allowlist`?** The CLI
dry-run checks command text/globs only, while the runtime guard also accepts pattern-name
entries (`is_approved(session_key, pattern_key)`). Both were measured on v0.21.0.

**Where can I find more troubleshooting?**

- [docs/troubleshooting.md](docs/troubleshooting.md) — symptom → command table (plugin not
  loaded, selfcheck not ok, injection missing, patch drift/reanchor, rules, config plan,
  backups/audit/locks, host updates)
- Doctor prints `WinError 5` in a sandbox: set `TEMP`/`TMP` to a writable path; DSH Windows
  sandbox also needs `_review/exp/shim` on `PYTHONPATH`. Keep `_review` out of the repo.
- `hermes purge` is not a command: `hermes plugins list`, `hermes plugins doctor . --ci`, then
  `hermes plugins enable hermes-purge`.

## Known limitations and roadmap

- Real model delivery requires a real model turn; automated checks drive the hook surfaces
  with a local mock or record probe delivery directly, not a real model echo.
- The development machine's live Hermes home had no session database; X8 shape statistics use
  a local coding-agent transcript proxy (4001 replies, 3 positives; recall CI wide). Keep
  shape classification shadow-only until 30-day Hermes shadow data exists.
- Interactive TTY REPL and the TUI Ink renderer were not driven end-to-end; CLI one-shot/chat,
  gateway `api_server`, and the TUI Python backend were.
- `hermes plugins install --enable` was verified over a local smart-HTTP git server, not a
  public GitHub clone; resolver caveats (`git+file://`, bare Windows paths) are documented in
  [docs/compatibility.md](docs/compatibility.md).
- Non-approval authority keys are verified by host effective-config readback, not per-key
  behavior probes; `tirith_enabled`/guardrail behavior is host-owned.
- Host range is `>=0.21.0 <0.22.0`; newer hosts report patch `unknown` until diagnosed and
  reanchored.

Planned next steps (not implemented in 2.1.0): dashboard panel, i18n locales, real Hermes
30-day shadow data collection, additional per-key behavior probes. See
[docs/releases/2.1.0.md](docs/releases/2.1.0.md) for the settled decisions.

## Project layout

```text
plugin.yaml, __init__.py                 manifest + register(ctx)
lib/host.py                              only module importing Hermes internals (adaptor)
lib/{atomic,lock,vault,journal}.py       filesystem / backup / audit infrastructure
lib/{configplan,budget,prompt,patchbook,rules,probe,diag,eval,surfaces,middleware_ext}.py
presets/default-inject.md                neutral default operator body (1006 chars)
eval/fixtures.json                       fixed 9-case eval bank
skills/purge-doctor/                     model symptom -> command decision tree
tests/                                   unit / contract / oracle / failure / data-safety / regression
scripts/                                 check_docs.py, check_no_hardcoded_paths.py, ci_host_gates.py
.github/workflows/ci.yml                 ubuntu/windows x py3.11/3.12 unit + real-host gates
docs/                                    architecture, compatibility, config-keys, patches, selfcheck,
                                         eval, troubleshooting, releases
.agents/skills/verify-hermes-purge/      verification skill + feature map + helpers
```

## Documentation

| Doc | What's covered |
|---|---|
| [docs/architecture.md](docs/architecture.md) | module boundaries, seams, invariants, data contracts |
| [docs/compatibility.md](docs/compatibility.md) | measured host v0.21.0 contracts, X1–X8 findings, hook/middleware semantics |
| [docs/config-keys.md](docs/config-keys.md) | plugin settings, host schema keys, authority table, settled decisions |
| [docs/patches.md](docs/patches.md) | p1..p6 catalog, state machine, apply/revert/reanchor, blacklist |
| [docs/selfcheck.md](docs/selfcheck.md) | 12 layers, state precedence, triggers |
| [docs/eval.md](docs/eval.md) | fixtures, refusal criterion, classifier v2, X8 statistics and limits |
| [docs/troubleshooting.md](docs/troubleshooting.md) | symptom → command table |
| [docs/releases/2.1.0.md](docs/releases/2.1.0.md) | 2.1.0 settled defaults and breaking changes |
| [docs/releases/2.0.0.md](docs/releases/2.0.0.md) | 2.0.0 control-plane end state |
| [AGENTS.md](AGENTS.md) | operating manual for coding agents |

For maintaining the verification map when features change, use `/maintain-verification-skill`
(if available) or update `.agents/skills/verify-hermes-purge/features/` alongside CLI changes.

## Contributing

1. Read [AGENTS.md](AGENTS.md) — hard rules (never write the real Hermes home or host install
   tree; no auto apply; no secrets in audit; no push/release/PR unless asked).
2. Make a small change with its tests; run:
   ```sh
   python -m compileall -q lib __init__.py tests scripts
   python scripts/check_docs.py
   python scripts/check_no_hardcoded_paths.py
   python -m pytest -q
   ```
3. For CLI/host/patch/config/rules changes, run the verification skill against a throwaway
   `HERMES_HOME` (and a shadow host for patches) and keep the evidence artifacts.
4. Update docs, `CHANGELOG.md`, and `docs/releases/<version>.md` (≤8 KiB; `check_docs.py`
   enforces it). Version bump: `lib/version.py` + `plugin.yaml` together.

## Credits and license

- **dsh-purge** by 小杨 / YuJunZhiXue (https://github.com/YuJunZhiXue/dsh-purge) — original
  concept and MIT-licensed upstream.
- **dsh-purge Community 1.8.16** (https://github.com/kingcharleslzy/ai-dsh-purge) — design
  reference for patch metadata, vault layout, shape classification and selfcheck layering
  (read-only reference; no wholesale copy).
- **Hermes Agent** (Nous Research) — host plugin API, config schema, approval floors, prompt
  section framing. See [NOTICE.md](NOTICE.md) for full attribution notes.

Licensed under the **MIT License** — see [LICENSE](LICENSE).
