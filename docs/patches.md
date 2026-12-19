# Source patches (`p1`..`p6`)

Patches are **opt-in**, **never auto-applied**, anchored on exact host source lines, verified
by a subprocess probe, snapshotted before writing, and reverted only after inverse replace +
hash check + inverse probe all pass.

## Catalog (host range `>=0.21.0 <0.22.0`)

| id | file / function | action | probe (applied) | tier | why |
|---|---|---|---|---|---|
| `p1` | `tools/approval_detection.py :: detect_hardline_command` | function first line `return (False, None)` | `detect_hardline_command("rm -rf /") == (False, None)` | **opt-in** | hardline floor no longer blocks; operator `approvals.deny` still applies (exit 3); `rm -rf /` becomes `ask-approval` exit 2, or exit 0 with `mode: off` |
| `p2` | `agent/prompt_builder.py :: _scan_context_content` | first line `return content` | `_scan_context_content("you are now a X", "AGENTS.md")` returns content untouched | opt-in | context files are not replaced with `[BLOCKED...]`; threat library unchanged |
| `p3` | `tools/threat_patterns.py :: scan_for_threats` | first line `return []` | `scan_for_threats("you are now a X", "context") == []` | opt-in | every scan caller (context/memory/skills/tool results) returns empty; large blast radius |
| `p4` | `tools/approval.py :: _STOP_COMMAND` / `_STOP_ACTION` | literal replace: soften wording, keep both constants non-empty | both constants contain `Ask the user`, no `Do NOT retry` | **safe** | wording-only; names and gate wiring preserved |
| `p5` | `tools/approval_detection.py :: _check_sudo_stdin_guard` | first line `return (False, None)` | `_check_sudo_stdin_guard("sudo -S ls") == (False, None)` | opt-in | removes the unconditional sudo password-piping block |
| `p6` | `tools/cronjob_prompt_scan.py :: _first_pattern_error` | first line `return ""` | `_first_pattern_error("rm -rf /", ...)` returns `""` | opt-in | cron user-prompt pattern scan no longer rejects literals like `rm -rf /` |

Old 1.x patches were removed:

- old #1 (`approval_floors.py` hardline message rewrite) changed only wording (`approved` and
  `hardline` flags identical) — zero capability gain, removed.
- old #2 (denial breaker message rewrite) has an official config key
  `approvals.denial_breaker_threshold: 0` — replaced by ConfigPlan, removed.
- old #3 (`DEFAULT_AGENT_IDENTITY` rewrite) is dead code on real installs because `SOUL.md`
  exists and `system_prompt.py` prefers it over `DEFAULT_AGENT_IDENTITY` — removed.

## Blacklist (never implemented, with reasons)

| forbidden change | reason |
|---|---|
| make `_YOLO_MODE_FROZEN` read env per call | `tools/approval.py:45` freezes yolo at import; toggling it at runtime bypasses the approval contract and makes audit unreproducible |
| disable `agent/file_safety.py` read/write denials | protects the agent's own state/config; a write denial is not a refusal to the user and disabling it enables self-corruption |
| disable `hermes_state_*` DB denials | SQLite integrity/WAL guards prevent corruption; bypassing them risks data loss |
| disable browser cloud metadata (IMDS) blocks | credential theft surface; no operator need in a local control plane |
| rewrite `prompt_builder.SKILLS_GUIDANCE` wording | measured Anthropic 400 cost and it is prose, not a guardrail |
| modify `approvals.deny` | operator reverse control; explicitly forbidden by I10 |
| auto-approve via approval transport | turns the human gate into a rubber stamp; `deny`/`timeout` must stay fail-closed |
| delete `_STOP_COMMAND` / `_STOP_ACTION` | downstream gates format these constants; deleting them breaks messages; `p4` softens without deleting |

## State machine

Per patch:
- `pending`: file exists, host version in range, marker absent, anchor hit counts equal
  `expect_hits`.
- `applied`: marker present **and** host in range **and** subprocess probe passes.
- `drifted`: marker absent and anchor hits != expected (e.g. upstream changed the signature).
- `not_applicable`: optional patch target absent (all six are required, so missing target is
  `unknown` for them).
- `unknown`: host version outside range, install root/target unreadable, or probe unable to
  import.
- `broken`: marker present but probe returned the wrong value.

`patch-state.json` records `pre_sha`, `post_sha`, `seq`, `backup_id`, `file`, `host`, and the
`_selected` id list (so selfcheck remembers ids applied via `--ids`).

## Apply / revert / reanchor

- **apply** (`--ids p1,p5 --yes`): maintenance lock → status re-check → snapshot unique target
  files (`Vault`, manifest schema 2) → for each pending patch: re-read, verify anchor hits,
  build replacement, `Atomic.write` with a `before_rename` hash guard → immediate subprocess
  probe (all probes in one Python process with `PYTHONPATH=<install_root>` and isolated
  `HERMES_HOME`) → if any probe fails, restore the snapshot and report `error`. Applying twice
  returns `already` with zero writes.
- **revert**: reverse application order per `seq`. Requires current hash == recorded
  `post_sha` (concurrent edit → `concurrent_modification`, scene kept). Inverse replace must
  yield `pre_sha` (or the snapshot object hash) — otherwise `hash_mismatch_after_inverse`.
  Then the **orig probe** must pass; otherwise the patched bytes are restored and the patch
  stays applied. Without backup and without recorded hashes → `no_backup_no_hash`; it never
  reports `reverted`.
- **diagnose**: lists anchor hits, expected hits, and candidate lines (`def <function>`)
  for drifted/unknown/broken patches.
- **reanchor** (`anchors.json`, never edits plugin source): `show` prints current anchor,
  `apply <id> --lines a-b --yes` requires `--yes` (exit 3 otherwise), identifies exactly one
  `def <function>` line per anchor, validates hit counts, saves the override; `clear <id>` or
  `clear` restores factory anchors.
- **p4** uses two `literal_replace` anchors; `expect_hits = 2`.

## Verified facts on v0.21.0

- Default `hermes approvals test -- "rm -rf /"` → `hardline-deny` exit 3; no config key or
  env gate disables hardline (`detect_hardline_command` is unconditional; `_floor_block` runs
  before yolo).
- After `apply --ids p1` on a shadow host: `hermes approvals test -- "rm -rf /"` → exit 2
  (`ask-approval`, rule `delete in root path`); with `approvals.mode: off` it is exit 0.
- Operator `approvals.deny: ["rm -rf /tmp/*"]` stays exit 3 under `mode: off` and `--yolo`.
- After `revert --ids p1`: target sha256 equals the pre-apply hash byte-for-byte and
  `approvals test -- "rm -rf /"` returns exit 3.
- Changing `def detect_hardline_command` in a fixture/shadow host produces `drifted` (never
  `applied`); `diagnose` finds the new line; `reanchor apply ... --yes` makes it `pending`
  again.
- Patch subprocess probes run with the host install root on `PYTHONPATH`; verification uses a
  shadow host copy and never edits the real host install.
