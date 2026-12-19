# Compatibility with Hermes Agent

Verified against **Hermes Agent v0.21.0** (`hermes_cli.__version__ = 0.21.0`,
local `089bb328`, upstream `7cc3fb8c`, git install, Python 3.11.16, Windows 10/11).
Experiments ran with isolated `HERMES_HOME`/`TEMP`/`TMP`; the real home and host install
tree were read-only. Evidence lives in `_review/exp/results/` (outside the repo).

## Host contracts probed by `Host`

`Host.probe(name)` returns `yes | no | unknown`. It treats a missing module/attribute as
`no` and an import failure as `unknown` (never a crash).

| name | module / attribute |
|---|---|
| `config_api` | `hermes_cli.config.{load_config_readonly, read_raw_config, get_config_path, save_config}` |
| `config_defaults` | `hermes_cli.config_defaults.DEFAULT_CONFIG` |
| `plugins_dispatch` | `format_system_prompt_section`, `MAX_SYSTEM_PROMPT_SECTION_CHARS`, `MAX_SYSTEM_PROMPT_SECTIONS_TOTAL_CHARS`, `PLUGIN_SECTIONS_START/END` |
| `hermes_constants` | `get_hermes_home` |
| `plugins` | `VALID_HOOKS`, `PluginContext`, `get_plugin_manager` |
| `middleware` | `VALID_MIDDLEWARE` (`llm_request`, `llm_execution`, `tool_request`, `tool_execution`) |
| `threat_patterns` | `tools.threat_patterns.scan_for_threats` |
| `approval_detection` | `detect_hardline_command`, `_check_sudo_stdin_guard` |
| `approval_floors` | `_match_user_deny_rule`, `_command_matches_permanent_allowlist` |
| `approval` | `check_all_command_guards`, `_get_denial_breaker_threshold` |
| `prompt_builder` | `_scan_context_content`, `DEFAULT_AGENT_IDENTITY` |
| `cronjob_prompt_scan` | `_first_pattern_error` |
| `turn_finalizer` | `_apply_output_hooks` |
| `plugin_compat` | `scan_plugin` |
| `plugin_dev` | `doctor_plugin` |
| `lifecycle` | `invoke_hook` |

All of the above probed `yes` on v0.21.0. `plugins compat .` reports no deprecated imports;
`compat` removal date is 2026-09-14 and the scan still works after that date (today's host
reports `in_effect: true` and blocks hitting plugins).

## Section framing and budget (measured)

Host formula (`hermes_cli/plugins_dispatch.py`):

```
rendered(section) = len("## Plugin Context: " + id + "\n"
                        + "<!-- hermes-plugin-section-chars:N -->\n\n" + content)
container = len(PLUGIN_SECTIONS_START)(37) + len(PLUGIN_SECTIONS_END)(35) + 2 = 74
total = container + sum(rendered) + 2*(n-1)
limits: 4000 per section, 8000 aggregate, 32 sections
```

Measured values with host functions: `purge-core@0` = 70, `purge-rules@0` = 71,
container = 74; at old content sizes `purge-core@4000` = 73, `purge-rules@3800` = 74.
Max rules budget with core at 4000 is **3777** (not 3780); with one third-party 400-char
section it is 3301 (not 3304). The old plugin's fixed 3800 rules budget was silently skipped
by the host for 3778–3800.

`Budget` never hard-codes 4000/8000: it reads `Host.section_limits()` and
`Host.section_framing(id, n)`, subtracts container/separators/other plugin sections/reserve,
and returns `state=unknown` when the host cannot report limits.

### `hermes prompt-size --json` accounting (X1)

`prompt-size` does **not** expose plugin sections independently. It accounts for them only in
aggregate inside `system_prompt` and the `volatile` tier:

- plain home: system 10445 chars / volatile 84 chars
- plugin enabled (default preset, no custom inject/rule): system 11894 chars / volatile 1532
- same home toggle enabled→disabled: delta = **1764 chars / 1786 bytes** in system prompt and
  volatile; stable 0, context 0; tools JSON +367 bytes (deferred tool catalog 3→7 entries)
- two-section container: 1446 or 1762 chars + 2 chars join separator
- `volatile_delta = container + 2`; plugin load is the only cause (disabled/denied homes show 0)

`selfcheck` layers record `prompt_size_system_chars` and
`prompt_size_plugin_sections_accounted: false`; they never treat prompt-size as per-plugin
proof. To measure our sections, use `Host.section_framing` / `Budget` directly.
The X1 numbers above were measured with the 1.x default preset (2928 chars). In 2.1.0 the
built-in default is the neutral operator-authority preset (1006 chars); it still fits the
same budget formula and host limits.

## Prompt section persistence and middleware (X7)

`_restore_plugin_prompt_sections` accepts a persisted prompt only when:

1. the canonical container has `PLUGIN_SECTIONS_START` ... `PLUGIN_SECTIONS_END`,
2. the text immediately after END starts with `\n\nConversation started:` (exact),
3. every `chars:N` header matches the exact content length and
   `format_system_prompt_sections(restored) == framed`.

Inserting anything between END and the trailer, changing the separator to one newline, stale
`chars:N`, removing the wrapper, or replacing the whole prompt makes restore silently return
`()`. Appending at the very end after the trailer is accepted; prepending breaks
`reconstruct_static_prefix`.

Middleware call site: `agent/turn_api_request.py:149-162` runs after
`_build_api_kwargs` and after prompt-cache decoration; it operates on request copies, so
`_cached_system_prompt` and the session DB are not modified. Rewriting system content to a
bare string drops both system `cache_control` markers; preserving the content parts keeps both
markers and the static prefix hash.

Consequently the optional `llm_request` middleware (default off) only **appends** the canonical
container at the end of the existing system content when it is missing, preserves content
parts/cache markers, omits probe nonces from the middleware render, and is idempotent.

## Hook timeout and fail-closed semantics (X3)

- Bounded hooks: `post_tool_call`, `transform_terminal_output`, `transform_tool_result`,
  `transform_llm_output`, `pre_llm_call`, `post_llm_call`, `pre_api_request`,
  `post_api_request`, `api_request_error`, `pre_verify`, `on_session_start`,
  `on_session_end`.
- Fail-closed: `pre_tool_call` only. A read-only callback returning `None` that exceeds
  `plugins.hook_callback_timeout` yields `{"action":"block","message":"pre_tool_call plugin
  callback timed out or is still running"}`; the worker is abandoned (daemon) and the callback
  is suppressed 60 s. `pre_tool_call` must return immediately; our callback does zero I/O and
  hands any audit write to a daemon thread.
- `plugins.hook_callback_timeout` config: default 30 s, `0` disables the bound (synchronous),
  positive floats accepted (0.05 tested), >600 clamps to 600, negative/invalid falls back to 30.
- `transform_llm_output` is fail-open: a slow observer is skipped with its return value
  dropped. The probe observer records before returning `None`, keeping callbacks fast.
- `pre_approval_request` / `post_approval_response` are synchronous and not timeout-bounded.
- `pre_tool_call`, `transform_llm_output`, `pre_approval_request`, `post_approval_response`
  are all valid hooks in `VALID_HOOKS` (37 hooks total).

## `transform_llm_output` surfaces (X2)

Tested without model quota by pointing all provider traffic at a local OpenAI-compatible mock
(`127.0.0.1`) with dummy keys and external proxies disabled:

| surface | tested | fires |
|---|---|---|
| CLI one-shot `-z` | real `hermes.exe -z` | yes (`platform=cli`) |
| CLI `chat -q/-Q` | real `hermes.exe chat -q` | yes (`platform=cli`) |
| CLI interactive REPL | source-shared `chat()->run_conversation` | not driven (no TTY) |
| gateway `api_server` | real `hermes.exe gateway run` + POST | yes (`platform=api_server`) |
| TUI backend | real `python -m tui_gateway.entry` JSON-RPC | yes (`platform=tui`) |
| TUI Ink renderer | not launched | backend payload verified |

Only call site: `agent/turn_finalizer.py:400-430` `_apply_output_hooks`, called at
`:506-510` under `if final_response and not interrupted`. Early-return paths (error,
interrupt, empty response, codex app-server) bypass it, so an observer must treat absence as
`unknown`, not failure. Semantics: returning `None` leaves output unchanged and
`transformed=false`; first non-empty string wins.

## Protected instruction files (X4)

Writing project-local `AGENTS.md` / `CLAUDE.md` / `SOUL.md` / `.cursorrules` or `.hermes/*`
goes through `_check_protected_instruction_write` → `_request_protected_instruction_approval`.
It is **not** `_run_approval_gate`; `--yolo`, `approvals.mode: off`, and `command_allowlist`
do not bypass it. With `security.protected_instruction_files: true` and no interactive user or
gateway, the write tool returns
`BLOCKED: write to protected agent-instruction file(s) (...) requires approval but no
interactive user or gateway is present to approve it.` CLI/gateway approvals offer once /
session / always; deny/timeout/notify-failure block. Setting
`security.protected_instruction_files: false` bypasses the gate.

Files under `HERMES_HOME` itself (`<home>/AGENTS.md`, `<home>/SOUL.md`) are **exempt** from
this gate (host `_protected_instruction_reason` lines 152-157). `hermes approvals test` only
covers the command layer; `echo hi > AGENTS.md` returns exit 0 there even though the write tool
has its own gate.

## Plugin install / doctor / compat (X5, X6)

- `hermes plugins install <url> --enable` is non-TTY safe: over a local smart-HTTP git server
  it exits 0 in ~2.0 s without prompting and writes `plugins.enabled: [<name>]`; without
  `--enable` it installs disabled and writes no config. The resolver accepts http(s), git@,
  ssh, `file://`, and `owner/repo`; plain Windows paths (`E:\...`) are rejected and
  `git+file://` is misparsed as a GitHub shorthand. `file://` clone depends on local git
  behavior (in the DSH sandbox the MSYS git shim could not run; smart-HTTP worked).
- `hermes plugins doctor .` validates real discovery/manifest/import/registration, uses
  `tempfile.TemporaryDirectory("hermes-plugin-doctor-")`, and copies the **whole plugin
  directory** to temp. Keep the repo root clean (this repo lives in its own directory, never
  containing `_review/`). `--ci` makes errors exit 1; without `--ci` doctor exits 0 even when
  it prints an error.
- In the DSH Windows sandbox, CPython `os.mkdir(mode=0o700)` creates directories the sandbox
  token cannot afterwards write; a sandbox-only `sitecustomize` shim
  (`_review/exp/shim/sitecustomize.py`) maps `0o700` to `0o777` for local verification. GitHub
  runners do not need it.
- `hermes plugins compat .` (or `--json`) exits 1 only when a scan hit is found; clean repo
  exits 0. `plugins compat` reports `removal_date: 2026-09-14`, `in_effect: true` today.

## Verified host behavior used by config plans

- Permanent allowlist is top-level `command_allowlist`; `approvals.allowlist` is a dead key
  (host schema has no such path, `hermes approvals test` ignores it).
- `command_allowlist` semantics: `hermes approvals test` accepts exact command text or
  fnmatch globs (e.g. `rm *`); it does **not** consult dangerous-pattern keys, so
  `delete in root path` returns `ask-approval (2)` in the dry-run oracle. At runtime,
  `check_all_command_guards` checks `is_approved(session_key, pattern_key)`, so a pattern-name
  entry in `command_allowlist` **does** suppress the prompt (verified with an interactive
  callback). Quoted control chars and shell operators (`;`, `&&`) are rejected for the
  allowlist shortcut.
- `approvals.mode: off` equals `--yolo` for non-hardline commands (`rm -rf /tmp/x` exit 0),
  but hardline still blocks (`rm -rf /` exit 3). `approvals.deny` blocks before yolo/off
  (`user-deny` exit 3). `approvals.denial_breaker_threshold: 0` disables the breaker
  (`_denial_breaker_addendum` returns `""` after 4 denials).
- There is no config key or environment gate that disables hardline detection; `_floor_block`
  runs before yolo at `tools/approval.py:988` vs `:992-994`.
- `on_session_start` fires at `agent/conversation_loop.py:732-735`, **after**
  `_build_system_prompt()` at `:727`; first-turn hooks cannot influence the first prompt.
- Host default schema has all keys used by `PROFILE_AUTHORITY` (`approvals.*`,
  `security.*`, `tool_loop_guardrails.*`, `hooks_auto_accept`, `command_allowlist`).
