# Probe and eval

## Sub-features

- `hermes purge probe new|status|clear [--json]` — nonce with 30 min default TTL, stored under
  `plugin-data/hermes-purge/probe.json`.
- `transform_llm_output` observes the nonce, records delivery (atomic, hashed archive file),
  then forwards the original text untouched.
- `hermes purge eval report --since 7d --json` — refusal rate, 7-shape distribution, probe
  delivery rate; reads local data only and sends no requests.
- `hermes purge eval fixtures --json` — fixed question bank and binary criteria.

## How to get to it (user POV)

An operator issues `probe new`, asks the model one question, then reads `probe status`.
Delivery is model evidence and is reported in a separate selfcheck layer from disk/process
evidence.

## Driving it with hermes.exe

```powershell
& $HermesExe purge probe new --json
& $HermesExe purge probe status --json
& $HermesExe purge eval fixtures --json
& $HermesExe purge eval report --since 7d --json
```

## Gotchas

- A nonce only proves observation; it is not an evaluation of behavior.
- The eval report reads the local session DB read-only; if the schema is unavailable the
  report marks that field `unknown` instead of guessing.
- Shadow classification never changes output or retries anything.
- `eval_shadow` records only the shape label and lengths in audit, never reply text.
