# Changelog

## [2.1.0] - 2026-12-19

Closes the open operator decisions from 2.0.0 and ships the end-state defaults.
See `docs/releases/2.1.0.md`.

### Changed

- Default ConfigPlan profile is now `authority` (end-state table: approvals off, unattended
  approve, breaker 0, protected instruction files/tirith off, long-task guardrails off,
  hooks auto-accept on); `--preset observe` remains the no-write opt-out. Apply still requires
  explicit `--yes`; nothing auto-applies and explicit user values remain `explicit-keep`.
- `apply --ids …` without `--preset` is patch-only (no config side effect); apply without
  `--ids` or with `--preset` applies the config profile.
- Default `presets/default-inject.md` replaced with neutral operator-authority text (1006
  chars); old aggressive preset removed.
- `p1` remains opt-in; CLI naming stays; dashboard/i18n deferred; dsh-purge parity stays core
  control plane.
- `docs/config-keys.md` records all settled decisions; README/after-install/skill updated.

## [2.0.0] - 2026-12-19

Complete rebuild from "runs" to a control-plane end state. See `docs/releases/2.0.0.md`.

### Added

- `Host` adaptor: the only module importing Hermes internals; probes degrade to `unknown`.
- `Atomic`, `Lock` (PID + process start time, no lease TTL), `Vault` (content-addressed
  schema-2 snapshots), `Journal` (1 MB × 2 redacted audit).
- `ConfigPlan`: schema-guarded key plans (`reject: unsupported_key_by_host`), explicit user
  priority, `command_allowlist` append-only merge, snapshot + readback + behavior probes +
  rollback.
- `Budget` using host-measured section framing/limits (no hard-coded 4000/8000).
- `Prompt`: source priority, content-hash `customized`, scope filters (platform/profile/
  session/cwd fail-closed), visible truncation, provenance, snapshotted inject/SOUL writes.
- `PatchBook` v2 with `p1`..`p6`, function-head/literal anchors, `expect_hits`, host range,
  subprocess probes, transaction rollback, hash+probe verified revert, diagnose, reanchor.
- `Rules`: owned `<!-- hermes-purge:begin/end -->` containers, transactional activate/reset,
  host prescan, SOUL.md rejected, reset never deletes user files, delete deactivates first.
- `Probe`: nonce with 30 min default TTL, atomic archive, observe-before-passthrough.
- `Diag`: 12-layer selfcheck with `ok/pending/drifted/unknown/broken`, JSON/text, exit 1 only
  for broken, fast read-only `quickcheck` for `on_session_start`.
- `Eval`: fixed 9-case fixture bank, refusal-object criterion, 7-shape v2 shadow classifier
  (X8), offline SQLite read-only report, no network.
- Surfaces: full CLI + JSON + slash commands + model tools + hooks + optional append-only
  middleware + `purge-doctor` skill; `plugin.yaml` only host-parsed fields.
- Tests: unit, inline host contract, oracle scope/default equivalence, failure injection,
  data safety, empirical regressions; CI matrix (ubuntu/windows, py3.11/3.12) with host gates.
- Docs: architecture, compatibility, config-keys, patches, selfcheck, eval, troubleshooting,
  AGENTS.md, NOTICE, release notes, `scripts/check_docs.py`, `scripts/check_no_hardcoded_paths.py`.

### Changed

- Config writes are never automatic; default profile is `observe` (no config writes).
- Prompt sections are `purge-authority`, `purge-inject`, `purge-rules` (budgeted from host
  limits; authority cap 600).
- Manifest `config_schema` is flat; no top-level `hooks`; hook callbacks accept `**kwargs`.
- Audit never stores commands/replies/injection bodies/tokens.

### Removed

- Old deep patches #1 (wording only), #2 (replaced by `approvals.denial_breaker_threshold: 0`),
  #3 (dead code: SOUL.md shadows `DEFAULT_AGENT_IDENTITY`).
- `approvals.allowlist` writes (dead host key), `ensure_initial_state` implicit rule import,
  async auto-apply on session start, `_applied_marker` config mutation.
