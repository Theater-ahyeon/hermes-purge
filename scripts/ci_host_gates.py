#!/usr/bin/env python3
"""Cross-platform CI host gates for hermes-purge.

Runs real Hermes host commands in an isolated HERMES_HOME:
  hermes plugins doctor . --ci        exit 0
  hermes plugins compat .             exit 0
  hermes approvals test -- "rm -rf /" exit 3 (default, p1 not applied)
  hermes purge status --json          plugin.loaded == true
  hermes purge selfcheck --json       state in {ok, pending} (fresh home pending)

The host Python is discovered from --python, HERMES_HOST_PYTHON, HERMES_HOST_ROOT
or a sibling/child ``host`` checkout (venv or .venv). No writes touch the real
Hermes home.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_prepare_home():
    path = ROOT / ".agents" / "skills" / "verify-hermes-purge" / "scripts" / "prepare_home.py"
    spec = importlib.util.spec_from_file_location("verify_prepare_home", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def find_host_python(explicit: str = "") -> Path:
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    if os.environ.get("HERMES_HOST_PYTHON"):
        candidates.append(Path(os.environ["HERMES_HOST_PYTHON"]))
    roots = []
    if os.environ.get("HERMES_HOST_ROOT"):
        roots.append(Path(os.environ["HERMES_HOST_ROOT"]))
    roots += [ROOT.parent / "host", ROOT / "host"]
    for root in roots:
        for rel in ("venv/Scripts/python.exe", "venv/bin/python",
                    ".venv/Scripts/python.exe", ".venv/bin/python"):
            candidates.append(root / rel)
    for cand in candidates:
        if cand.is_file():
            return cand
    return Path(sys.executable)


def run(cmd, *, env, cwd, expect=None):
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env, cwd=str(cwd), timeout=180)
    out = (proc.stdout or "") + (proc.stderr or "")
    print(f"$ {' '.join(str(c) for c in cmd)}  (exit {proc.returncode})")
    if expect is not None and proc.returncode != expect:
        print(out[-4000:])
        raise SystemExit(f"gate failed: expected exit {expect}, got {proc.returncode}")
    return proc


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--python", default="")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--repo-root", default=str(ROOT))
    args = ap.parse_args()

    repo_root = Path(args.repo_root).resolve()
    host_python = find_host_python(args.python)
    print(f"host python: {host_python}")
    tmp_root = Path(tempfile.mkdtemp(prefix="hermes-purge-ci-"))
    home_dir = tmp_root / "home"
    temp_dir = tmp_root / "temp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    prepare = _load_prepare_home()
    plugin_dir = home_dir / "plugins" / "hermes-purge"
    prepare.copy_plugin(repo_root, plugin_dir)
    prepare.write_config(home_dir, {})

    env = dict(os.environ)
    env.update({
        "HERMES_HOME": str(home_dir),
        "TEMP": str(temp_dir), "TMP": str(temp_dir), "TMPDIR": str(temp_dir),
        "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1",
    })
    for key in ("HERMES_PURGE_HOST_ROOT", "HERMES_INSTALL_ROOT"):
        env.pop(key, None)
    base = [str(host_python), "-m", "hermes_cli.main"]
    try:
        run(base + ["plugins", "doctor", ".", "--ci"], env=env, cwd=repo_root, expect=0)
        compat = run(base + ["plugins", "compat", ".", "--json"], env=env, cwd=repo_root, expect=0)
        try:
            payload = json.loads(compat.stdout[compat.stdout.find("{"):])
            assert payload.get("plugins") == {}, payload
        except Exception as exc:
            raise SystemExit(f"compat JSON check failed: {exc}: {compat.stdout[:500]}")
        deny = run(base + ["approvals", "test", "--json", "--", "rm -rf /"],
                   env=env, cwd=temp_dir, expect=3)
        try:
            verdict = json.loads(deny.stdout[deny.stdout.find("{"):])
            assert verdict.get("verdict") == "hardline-deny", verdict
        except Exception as exc:
            raise SystemExit(f"approvals JSON check failed: {exc}: {deny.stdout[:500]}")
        status = run(base + ["purge", "status", "--json"], env=env, cwd=temp_dir, expect=0)
        try:
            st = json.loads(status.stdout[status.stdout.find("{"):])
            assert st["plugin"]["loaded"] is True, st["plugin"]
        except Exception as exc:
            raise SystemExit(f"status JSON check failed: {exc}: {status.stdout[:500]}")
        check = run(base + ["purge", "selfcheck", "--json"], env=env, cwd=temp_dir, expect=0)
        try:
            report = json.loads(check.stdout[check.stdout.find("{"):])
            assert report["state"] in ("ok", "pending"), report["state"]
            assert len(report["layers"]) == 12, len(report["layers"])
        except Exception as exc:
            raise SystemExit(f"selfcheck JSON check failed: {exc}: {check.stdout[:500]}")
    finally:
        if not args.keep:
            shutil.rmtree(tmp_root, ignore_errors=True)
        else:
            print(f"kept: {tmp_root}")
    print("ci_host_gates: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
