# AGENTS.md — operating manual for coding agents

This repository is the **hermes-purge 2.0** Hermes plugin: a control plane for operator
authority over Hermes Agent v0.21.x. Read `docs/architecture.md` before changing module
boundaries or data contracts.

## Hard rules (never violate)

1. **Never write the real Hermes home.** `C:\Users\<user>\AppData\Local\hermes` is read-only.
   Every write/apply/test runs in an isolated `HERMES_HOME` (e.g. `..\_review\exp\...` or
   pytest `tmp_path`). Always set `HERMES_HOME`, `TEMP`, `TMP` explicitly for child processes.
2. **Never modify the real host install tree** (`...\hermes-agent`). Patch tests use fixture
   copies or a shadow host copy (`HERMES_PURGE_HOST_ROOT` + `PYTHONPATH`).
3. **No auto apply / no auto restart.** `on_session_start` only runs a read-only quickcheck.
   Writes require explicit commands with `--yes` (or explicit tool `confirm=true`).
4. **Never touch operator reverse controls**: `approvals.deny`, explicit user config values,
   user `command_allowlist` entries.
5. **No secrets/raw text in audit or logs**: only paths, hashes, counts, rule codes.
   `command_hash`/`session_hash` are allowed; raw commands, replies, injection bodies, tokens
   are not.
6. **No push, no release, no PR** unless the operator explicitly asks.
7. Do not add blacklisted patches or host internals outside `lib/host.py`.

## Layout

```
plugin.yaml            manifest (only fields host parses; flat config_schema)
__init__.py            register(ctx): sections, commands, tools, CLI, hooks, optional middleware, skill
lib/host.py            ONLY module importing Hermes internals; Host, HostFacts, ConfigApi
lib/atomic.py          atomic write/copy/remove primitives
lib/lock.py            PID + process-start-time single-writer lock
lib/vault.py           content-addressed snapshots (schema 2)
lib/journal.py         audit.jsonl 1MB x 2 with redaction
lib/configplan.py      schema-guarded declarative config plan/apply/verify
lib/budget.py          host-measured section allocation
lib/prompt.py          source priority, scope, truncation, provenance, inject/SOUL writes
lib/patchbook.py       p1..p6 catalog, apply/revert/diagnose/reanchor, probes
lib/rules.py           owned containers in AGENTS.md/CLAUDE.md
lib/probe.py           nonce TTL probe
lib/eval.py            fixtures, v2 classifier, offline report
lib/diag.py            12-layer selfcheck
lib/surfaces.py        CLI/slash/tools/hooks
lib/middleware_ext.py  optional append-only llm_request middleware
lib/settings.py        plugin settings defaults/coercion
lib/runtime.py         composition root
tests/                 unit/contract/oracle/failure/data-safety/regression
docs/                  architecture, compatibility, config-keys, patches, selfcheck, eval, troubleshooting
scripts/               check_docs.py, check_no_hardcoded_paths.py, ci_host_gates.py
.agents/skills/verify-hermes-purge/   verification skill (isolated home driver)
skills/purge-doctor/   model-facing symptom -> command decision tree
```

## Invariants to preserve (tests enforce them)

I1 unknown is failure (`unknown` never folded into `ok`; non-ok layer carries a hint).
I2 no silent success (write → readback + probe, else error/rollback).
I3 config keys must exist in host `DEFAULT_CONFIG` (`reject: unsupported_key_by_host`).
I4 explicit user values win forever.
I5 snapshot before every write (content-addressed + hashes + host fingerprint).
I6 revert = inverse replace + hash + probe, else `error` / `no_backup_no_hash`.
I7 atomic write + single-writer lock (PID alive + start time, no lease TTL).
I8 new optional switches default equivalent (oracle scope tests).
I9 no auto apply / auto restart.
I10 operator reverse controls untouched.
I11 no body/command/token in audit or logs.
I12 host import failures degrade to `unknown`.

If you add a switch, add an oracle/default-equivalence test. If you add a host import, route it
through `Host` and make its failure a probe/path that returns `unknown`.

## Build and test

Pure unit tests (no host install needed; Python 3.11/3.12 + pytest + PyYAML):

```powershell
python -m compileall -q lib __init__.py tests
python scripts/check_docs.py
python scripts/check_no_hardcoded_paths.py
python -m pytest -q
```

On Windows in the DSH sandbox, CPython `tempfile` creates `0o700` directories the sandbox
token cannot clean up. Local workaround (not shipped in CI): prepend the workspace shim to
`PYTHONPATH` (`TEMP/TMP` inside the workspace) and use `-p no:cacheprovider`. GitHub runners
do not need this.

Real-host contract tests (`tests/test_host_contract.py`) run when `hermes_cli` is importable
(host venv or CI host-gates job). They only read the host tree and use isolated env/homes.

## Verification skill (must be used for CLI/host changes)

See `.agents/skills/verify-hermes-purge/SKILL.md`. It drives `hermes.exe` in an isolated
`HERMES_HOME`, uses a shadow host for patches, and records evidence (exit codes, raw output,
sha256 before/after). Never use the real home or real host for patch experiments.

Minimum acceptance after changes touching patches/config/rules/CLI:

1. `hermes approvals test -- "rm -rf /"` default → exit 3; apply p1 on shadow → 2 (or 0 with
   `mode: off`); revert → exit 3 and sha256 restored.
2. `hermes purge selfcheck --json` produces `ok/pending/drifted/broken` with exit 1 only for
   `broken`.
3. Break a shadow host anchor → selfcheck says `drifted`.
4. `hermes plugins doctor . --ci` and `hermes plugins compat .` exit 0.
5. Re-run the verification skill once after every release.

## Changing versions / docs

- Bump `lib/version.py` (`PLUGIN_VERSION`) and `plugin.yaml` (`version`) together.
- Add a `CHANGELOG.md` entry and `docs/releases/<version>.md` (≤8 KiB; `check_docs.py`
  enforces the size).
- `scripts/check_docs.py` generates the CLI subcommand list from `lib.surfaces.setup_cli` and
  checks every command appears in `README.md`, plus required boundary sentences and version
  consistency.
- Keep hard-coded absolute paths out of source/docs/tests (`check_no_hardcoded_paths.py`).

## Commit / review style

- Small, verifiable units; each commit leaves tests and `check_docs.py` green.
- Report evidence (commands + outputs) rather than claims. Label anything not run as unverified.
- Do not delete the user's data in tests or cleanup; only remove temp homes created by the run.
