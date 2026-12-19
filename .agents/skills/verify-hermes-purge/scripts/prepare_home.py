#!/usr/bin/env python3
"""Prepare an isolated HERMES_HOME for verify-hermes-purge.

Copies ONLY runtime plugin files into <home>/plugins/hermes-purge, writes a minimal
config.yaml enabling the plugin, and optionally creates a shadow copy of the host
code-only tree (no venv/.git/node_modules/tests) for patch experiments.

Refuses to target the real Hermes home.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

PLUGIN_NAME = "hermes-purge"
RUNTIME_FILES = ("plugin.yaml", "__init__.py")
RUNTIME_DIRS = ("lib", "presets", "skills", "eval")
HOST_DIRS = (
    "agent", "hermes_cli", "tools", "plugins", "providers", "gateway",
    "acp_adapter", "tui_gateway", "cron", "locales",
)
HOST_SKIP_DIRS = {
    "venv", ".git", "node_modules", "tests", "tests-js", "docs", "website",
    "ui-tui", "native", "apps", "assets", "evals", "datagen-config-examples",
    "mcp-research-data", "__pycache__", ".pytest_cache",
}


def _real_home() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME") or str(Path.home())
    return (Path(base) / "hermes").resolve()


def _assert_isolated(home: Path) -> None:
    real = _real_home()
    if home == real or real in home.parents:
        raise SystemExit(
            f"refusing to use the real Hermes home: {home}\n"
            "pass a throwaway directory under the workspace instead"
        )


def copy_plugin(repo_root: Path, plugin_dir: Path) -> None:
    if plugin_dir.exists():
        shutil.rmtree(plugin_dir)
    plugin_dir.mkdir(parents=True)
    for name in RUNTIME_FILES:
        src = repo_root / name
        if not src.is_file():
            raise SystemExit(f"missing runtime file: {src}")
        shutil.copy2(src, plugin_dir / name)
    for name in RUNTIME_DIRS:
        src = repo_root / name
        if src.is_dir():
            shutil.copytree(
                src, plugin_dir / name,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
            )


def write_config(home: Path, settings: dict) -> None:
    entry = {"enabled": [PLUGIN_NAME]}
    if settings:
        entry["entries"] = {PLUGIN_NAME: {"settings": settings}}
    cfg = {"plugins": entry}
    text = "# isolated verify home\n" + json.dumps(cfg, ensure_ascii=False, indent=2) + "\n"
    (home / "config.yaml").write_text(text, encoding="utf-8")


def copy_shadow_host(source: Path, dest: Path) -> int:
    if not (source / "hermes_cli" / "main.py").is_file():
        raise SystemExit(f"not a Hermes host tree: {source}")
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    total = 0
    for item in source.iterdir():
        if item.is_file() and item.suffix == ".py":
            shutil.copy2(item, dest / item.name)
            total += item.stat().st_size
    for name in HOST_DIRS:
        src = source / name
        if not src.is_dir():
            continue
        def _ignore(_dir, names):
            skip = set()
            for n in names:
                if n in HOST_SKIP_DIRS:
                    skip.add(n)
            return skip
        shutil.copytree(src, dest / name, ignore=_ignore)
        for p in (dest / name).rglob("*.py"):
            try:
                total += p.stat().st_size
            except OSError:
                pass
    # Preserve the host's code identity for the shadow copy: git metadata is
    # intentionally not copied, so provide the same build-sha marker used by
    # Docker images (build_info.get_build_sha reads .hermes_build_sha).
    sha = ""
    try:
        import subprocess
        proc = subprocess.run(["git", "-C", str(source), "rev-parse", "HEAD"],
                              capture_output=True, text=True, timeout=10)
        if proc.returncode == 0:
            sha = proc.stdout.strip()
    except Exception:
        sha = ""
    if not sha:
        sha = os.environ.get("HERMES_HOST_SHA", "").strip()
    if sha:
        (dest / ".hermes_build_sha").write_text(sha + "\n", encoding="utf-8")
    return total


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--home", required=True)
    ap.add_argument("--shadow-host", default="")
    ap.add_argument("--settings-json", default="{}")
    args = ap.parse_args()

    repo_root = Path(args.repo_root).resolve()
    home = Path(args.home).resolve()
    _assert_isolated(home)
    settings = json.loads(args.settings_json or "{}")
    if not isinstance(settings, dict):
        raise SystemExit("--settings-json must be an object")

    home.mkdir(parents=True, exist_ok=True)
    plugin_dir = home / "plugins" / PLUGIN_NAME
    copy_plugin(repo_root, plugin_dir)
    write_config(home, settings)
    evidence = home.parent / (home.name + "-evidence")
    evidence.mkdir(parents=True, exist_ok=True)

    shadow_info = None
    if args.shadow_host:
        real_host = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "hermes" / "hermes-agent"
        source = Path(os.environ.get("HERMES_HOST_SOURCE", str(real_host)))
        shadow = Path(args.shadow_host).resolve()
        if shadow == source.resolve() or source.resolve() in shadow.parents:
            raise SystemExit("shadow host must not be inside the real host tree")
        bytes_copied = copy_shadow_host(source, shadow)
        shadow_info = {"path": str(shadow), "code_bytes": bytes_copied}

    print(json.dumps({
        "home": str(home),
        "plugin_dir": str(plugin_dir),
        "evidence_dir": str(evidence),
        "settings": settings,
        "shadow_host": shadow_info,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
