#!/usr/bin/env python3
"""Run Launch + Doctor + one mapped verification feature + Evidence + Cleanup.

Usage:
  python .agents/skills/verify-hermes-purge/scripts/verify_smoke.py \
      --repo-root <repo> --work-root <work-root> --feature p1

Exit 0 only when every check passes. Evidence is written under
<work-root>/_review/exp/verify/artifacts/<run-id>/ and is kept after cleanup.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


def load_prepare_home(repo: Path):
    path = repo / ".agents" / "skills" / "verify-hermes-purge" / "scripts" / "prepare_home.py"
    spec = importlib.util.spec_from_file_location("verify_prepare_home", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_hermes(explicit: str) -> Path:
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    if os.environ.get("HERMES_PURGE_HERMES_EXE"):
        candidates.append(Path(os.environ["HERMES_PURGE_HERMES_EXE"]))
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME") or ""
    if base:
        candidates.append(Path(base) / "hermes" / "bin" / "hermes.exe")
        candidates.append(Path(base) / "hermes" / "bin" / "hermes")
    which = shutil.which("hermes")
    if which:
        candidates.append(Path(which))
    for cand in candidates:
        if cand.is_file():
            return cand
    raise SystemExit("hermes executable not found; pass --hermes")


class Smoke:
    def __init__(self, repo: Path, work_root: Path, hermes: Path, run_id: str, keep: bool):
        self.repo = repo.resolve()
        self.work_root = work_root.resolve()
        self.hermes = hermes
        self.run_id = run_id
        self.keep = keep
        self.prepare = load_prepare_home(self.repo)
        verify_root = self.work_root / "_review" / "exp" / "verify"
        self.verify_root = verify_root
        self.home = verify_root / "homes" / run_id
        self.shadow = verify_root / "homes" / f"{run_id}-shadow"
        self.temp = verify_root / "tmp" / run_id
        self.ev = verify_root / "artifacts" / run_id
        self.run_dir = verify_root / "runs" / run_id
        self.shadow_enabled = False
        self.checks: List[Dict[str, Any]] = []

    def setup(self, feature: str):
        for p in (self.verify_root, self.ev):
            p.mkdir(parents=True, exist_ok=True)
        self.prepare._assert_isolated(self.home)
        if self.home == self.repo or self.repo in self.home.parents:
            raise SystemExit("isolated home must live outside the repo (doctor copies the repo)")
        self.temp.mkdir(parents=True, exist_ok=True)
        settings = {"patches": {"ids": ["p1"]}} if feature == "p1" else {}
        plugin_dir = self.home / "plugins" / "hermes-purge"
        self.prepare.copy_plugin(self.repo, plugin_dir)
        self.prepare.write_config(self.home, settings)
        if feature == "p1":
            base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME") or str(Path.home())
            source = Path(os.environ.get("HERMES_HOST_SOURCE") or (Path(base) / "hermes" / "hermes-agent"))
            if not (source / "hermes_cli" / "main.py").is_file():
                raise SystemExit(f"host source not found for shadow copy: {source}")
            self.prepare.copy_shadow_host(source, self.shadow)
            self.shadow_enabled = True

    def env(self) -> Dict[str, str]:
        env = dict(os.environ)
        env.update({
            "HERMES_HOME": str(self.home),
            "TEMP": str(self.temp), "TMP": str(self.temp), "TMPDIR": str(self.temp),
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
        })
        for key in ("HERMES_PURGE_HOST_ROOT", "HERMES_INSTALL_ROOT"):
            env.pop(key, None)
        existing = env.get("PYTHONPATH", "")
        if self.shadow_enabled:
            env["HERMES_PURGE_HOST_ROOT"] = str(self.shadow)
            env["PYTHONPATH"] = str(self.shadow) + (os.pathsep + existing if existing else "")
        return env

    def run(self, label: str, args: List[str], *, expect: Optional[int] = None,
            cwd: Optional[Path] = None, json_out: bool = False) -> Any:
        proc = subprocess.run([str(self.hermes), *args], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", env=self.env(),
                              cwd=str(cwd or self.temp), timeout=240)
        log = (f"$ hermes {' '.join(args)}\ncwd={cwd or self.temp}\nexit={proc.returncode}\n"
               f"--- stdout ---\n{proc.stdout or ''}\n--- stderr ---\n{proc.stderr or ''}\n")
        (self.ev / f"{label}.txt").write_text(log, encoding="utf-8")
        print(f"[{label}] exit={proc.returncode}")
        if expect is not None and proc.returncode != expect:
            print((proc.stdout or "")[-2000:] + (proc.stderr or "")[-1000:])
            raise SystemExit(f"check failed: {label}: expected exit {expect}, got {proc.returncode}")
        self.checks.append({"label": label, "exit": proc.returncode, "expect": expect})
        if json_out:
            body = proc.stdout or ""
            start = body.find("{")
            if start < 0:
                raise SystemExit(f"no JSON in {label}: {body[:300]} {proc.stderr[:300]}")
            try:
                return json.loads(body[start:])
            except ValueError as exc:
                raise SystemExit(f"invalid JSON in {label}: {exc}")
        return proc

    def doctor(self):
        self.run("version", ["--version"], expect=0)
        status = self.run("status", ["purge", "status", "--json"], expect=0, json_out=True)
        if not (status.get("plugin") or {}).get("loaded"):
            raise SystemExit("plugin.loaded is not true")
        self.run("doctor", ["plugins", "doctor", ".", "--ci"], expect=0, cwd=self.repo)
        compat = self.run("compat", ["plugins", "compat", ".", "--json"], expect=0,
                          cwd=self.repo, json_out=True)
        if compat.get("plugins") != {}:
            raise SystemExit(f"compat hits present: {compat}")

    def feature_status(self):
        self.run("status-json", ["purge", "status", "--json"], expect=0, json_out=True)

    def feature_selfcheck(self):
        rep = self.run("selfcheck-pending", ["purge", "selfcheck", "--json"], expect=0, json_out=True)
        if rep.get("state") != "pending" or len(rep.get("layers") or []) != 12:
            raise SystemExit(f"unexpected fresh selfcheck: {rep.get('state')}")

    def feature_p1(self):
        target = self.shadow / "tools" / "approval_detection.py"
        before = sha256_file(target)
        (self.ev / "sha256-before.txt").write_text(before + "\n", encoding="utf-8")
        res = self.run("approvals-default", ["approvals", "test", "--json", "--", "rm -rf /"],
                       expect=3, json_out=True)
        if res.get("verdict") != "hardline-deny":
            raise SystemExit(f"unexpected default verdict: {res}")
        rows = self.run("patches-pending", ["purge", "patches", "status", "--json"],
                        expect=0, json_out=True)
        row = [r for r in rows.get("patches", []) if r.get("id") == "p1"][0]
        if row.get("state") != "pending":
            raise SystemExit(f"p1 not pending before apply: {row}")
        ap = self.run("apply-p1", ["purge", "apply", "--ids", "p1", "--yes", "--json"],
                      expect=0, json_out=True)
        if ap.get("status") != "applied":
            raise SystemExit(f"apply not applied: {ap}")
        if not (ap.get("patches", {}).get("probes", {}).get("p1", {}) or {}).get("ok"):
            raise SystemExit(f"p1 probe did not pass: {ap}")
        after_apply = sha256_file(target)
        (self.ev / "sha256-after-apply.txt").write_text(after_apply + "\n", encoding="utf-8")
        if after_apply == before:
            raise SystemExit("p1 apply did not change target bytes")
        res = self.run("approvals-p1", ["approvals", "test", "--json", "--", "rm -rf /"],
                       expect=2, json_out=True)
        if res.get("verdict") != "ask-approval":
            raise SystemExit(f"unexpected p1 verdict: {res}")
        sc = self.run("selfcheck-p1", ["purge", "selfcheck", "--json"], expect=0, json_out=True)
        layers = {l["id"]: l["state"] for l in sc.get("layers", [])}
        if layers.get("patches") != "ok" or layers.get("patch_probes") != "ok":
            raise SystemExit(f"patches/probes layers not ok: {layers}")
        rv = self.run("revert-p1", ["purge", "revert", "--ids", "p1", "--yes", "--json"],
                      expect=0, json_out=True)
        if rv.get("status") != "reverted":
            raise SystemExit(f"revert not reverted: {rv}")
        if (rv.get("results") or [{}])[0].get("reference") != "pre_sha":
            raise SystemExit(f"revert reference not pre_sha: {rv}")
        after_revert = sha256_file(target)
        (self.ev / "sha256-after-revert.txt").write_text(after_revert + "\n", encoding="utf-8")
        if after_revert != before:
            raise SystemExit(f"revert bytes differ: before={before} after={after_revert}")
        res = self.run("approvals-reverted", ["approvals", "test", "--json", "--", "rm -rf /"],
                       expect=3, json_out=True)
        if res.get("verdict") != "hardline-deny":
            raise SystemExit(f"unexpected reverted verdict: {res}")
        (self.ev / "sha256-equal.txt").write_text("before == after-revert\n", encoding="utf-8")

    def feature_rules(self):
        target = self.home / "AGENTS.md"
        original = b"# user rules\n- keep me"
        target.write_bytes(original)
        (self.ev / "sha256-agents-before.txt").write_text(sha256_file(target) + "\n", encoding="utf-8")
        out = self.run("rules-create", ["purge", "rules", "create", "work", "--name", "Work",
                                        "--target", "AGENTS.md", "--text", "# Work\n- be brief",
                                        "--json"], expect=0, json_out=True)
        if not out.get("ok"):
            raise SystemExit(f"rules create failed: {out}")
        self.run("rules-use", ["purge", "rules", "use", "work", "--json"], expect=0, json_out=True)
        text = target.read_text(encoding="utf-8")
        if not text.startswith(original.decode("utf-8")) or "<!-- hermes-purge:begin id=work sha=" not in text:
            raise SystemExit("owned container not written correctly")
        st = self.run("rules-status", ["purge", "rules", "status", "--json"], expect=0, json_out=True)
        if st.get("active") != "work" or not st.get("target_synced"):
            raise SystemExit(f"rules status not synced: {st}")
        self.run("rules-reset", ["purge", "rules", "reset", "--json"], expect=0, json_out=True)
        if target.read_bytes() != original:
            raise SystemExit("rules reset did not restore original bytes")
        (self.ev / "sha256-agents-after.txt").write_text(sha256_file(target) + "\n", encoding="utf-8")
        self.run("rules-delete", ["purge", "rules", "delete", "work", "--json"], expect=0, json_out=True)
        self.run("rules-reject-soul", ["purge", "rules", "create", "bad", "--target", "SOUL.md",
                                       "--text", "x", "--json"], expect=2)

    def cleanup(self):
        if not self.keep:
            shutil.rmtree(self.home, ignore_errors=True)
            shutil.rmtree(self.shadow, ignore_errors=True)
            shutil.rmtree(self.temp, ignore_errors=True)
            shutil.rmtree(self.verify_root / "homes", ignore_errors=True) if not any(
                (self.verify_root / "homes").iterdir()) else None
        if not self.ev.is_dir() or not any(self.ev.iterdir()):
            raise SystemExit("evidence directory missing or empty after cleanup")


def main() -> int:
    default_repo = Path(__file__).resolve().parents[4]
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", default=str(default_repo))
    ap.add_argument("--work-root", default=os.environ.get("HERMES_PURGE_VERIFY_WORK", ""))
    ap.add_argument("--hermes", default="")
    ap.add_argument("--feature", default="p1", choices=["status", "selfcheck", "p1", "rules"])
    ap.add_argument("--run-id", default="")
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()
    repo = Path(args.repo_root).resolve()
    work_root = Path(args.work_root).resolve() if args.work_root else repo.parent
    hermes = find_hermes(args.hermes)
    run_id = args.run_id or time.strftime("%Y%m%d-%H%M%S")
    smoke = Smoke(repo, work_root, hermes, run_id, args.keep)
    smoke.setup(args.feature)
    try:
        smoke.doctor()
        getattr(smoke, f"feature_{args.feature}")()
    finally:
        smoke.cleanup()
    summary = {
        "ok": True, "feature": args.feature, "run_id": run_id,
        "evidence_dir": str(smoke.ev), "checks": smoke.checks,
        "kept": bool(args.keep),
        "cleanup_home": str(smoke.home), "shadow": str(smoke.shadow) if smoke.shadow_enabled else None,
    }
    (smoke.ev / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"SMOKE OK — evidence: {smoke.ev}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
