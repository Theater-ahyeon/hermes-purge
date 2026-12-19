# Install, doctor, compat

## Sub-features

- `hermes plugins doctor . --ci` — real runtime discovery, manifest parse, import, registration.
- `hermes plugins compat .` — static scan for pre-decomposition import paths; exit 1 on any hit.
- `plugin.yaml` declares only parsed fields; hook callbacks accept `**kwargs`.
- Config keys are flat under `plugins.entries.hermes-purge.settings`.

## How to get to it (user POV)

The repo root is the plugin directory. `hermes plugins install <url>` copies it under
`<HERMES_HOME>/plugins/hermes-purge`; enabling adds the name to `plugins.enabled`.

## Driving it with hermes.exe

```powershell
Push-Location $RepoRoot
& $HermesExe plugins doctor . --ci; "doctor_exit=$LASTEXITCODE"
& $HermesExe plugins compat . --json; "compat_exit=$LASTEXITCODE"
Pop-Location
```

## Gotchas

- `doctor` creates a temp dir; set `TEMP`/`TMP` to a writable workspace path.
- `compat` after 2026-09-14 treats hits as disabling; zero hits must still exit 0.
- The old plugin's `approvals.allowlist` is not a host key; config plans reject it with
  `unsupported_key_by_host`.
