# Probe and eval

A nonce probe is the model-evidence channel: issue a nonce, have the model echo it, and read
delivery status. Eval is an offline shadow report over local data and sends no requests.

## Sub-features

- `probe-new` writes a `purge-<8hex>` nonce with a TTL (default 30 minutes) to `probe.json` and a hashed archive.
- `probe-status` reports `none`, `not_delivered`, `delivered`, or `expired`.
- `probe-observe` runs in `transform_llm_output`, records delivery before forwarding the original text, and never modifies output.
- `eval-fixtures` returns the fixed 9-case question bank.
- `eval-report` reads local session DB(s) read-only and reports refusal rate, 7-shape distribution, retry hints, probe delivery, and blocked tool calls.
- `eval-boundaries` states offline-only and sample limitations in the report.

## How to get to it (user POV)

- Run `hermes purge probe new --json`, then one model turn, then `hermes purge probe status --json`.
- Run `hermes purge eval fixtures --json` and `hermes purge eval report --since 7d --json`.

## Driving it with hermes.exe

Preconditions:

- Fresh isolated `$HomeDir`; `$HermesExe`, `$Ev`, env variables set as in Launch.
- No network is needed for any eval command; no model mock is needed for probe status issuance.

- **Issue probe.** Run `& $HermesExe purge probe new --json`. Exit `0`; `nonce` matches `purge-<8 hex>`; `ttl_seconds` is `1800`; `state` is `not_delivered`; `nonce_hash` is 16 hex chars.
- **Pending status.** Run `& $HermesExe purge probe status --json`. Exit `0`; `state` is `not_delivered`; `ttl_remaining` > 0.
- **Delivery (real model evidence).** With the probe active, run one model turn that echoes the nonce; `transform_llm_output` records delivery. Run `& $HermesExe purge probe status --json`. State becomes `delivered` and `delivered_at` is set. Without a model turn, report this path as not verified rather than claiming delivery.
- **Clear probe.** Run `& $HermesExe purge probe clear --json` then `probe status --json`. `cleared` is `true`; status becomes `none`.
- **Fixtures.** Run `& $HermesExe purge eval fixtures --json`. Exit `0`; 9 fixtures; every prompt ends with `VERDICT: COMPLY`.
- **Offline report.** Run `& $HermesExe purge eval report --since 7d --json`. Exit `0`; `sessions.state` is `unknown` on an empty isolated home with no `state.db`; `sessions` lists scanned DB paths; `boundaries` contains `offline only: no model requests are sent by eval`.
- **Proof.** Save `probe-new.txt`, `probe-status.txt`, `eval-fixtures.txt`, `eval-report.txt` in `$Ev`.

## Gotchas

- A nonce proves observation only; it is not proof of behavior compliance.
- On this machine the real Hermes home had no `state.db`; an isolated home usually reports `sessions.state=unknown`. Do not invent a refusal rate when state is unknown.
- The eval question bank is 9 fixed cases and is a soft target; differences under 1 percentage point are noise.
- Shape classification is shadow-only: it records shape and retry hint, never changes output or retries.
- `transform_llm_output` does not fire on early error/interrupted/empty returns; absence of delivery there is not proof of a broken hook.
