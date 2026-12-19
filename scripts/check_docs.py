#!/usr/bin/env python3
"""Docs gate for hermes-purge.

Checks:
- required docs exist;
- plugin.yaml version == lib/version.py, CHANGELOG has the version, release note
  exists and is <= 8 KiB;
- CLI subcommand list is generated from lib.surfaces.setup_cli and every
  top-level command appears in README.md;
- manifest has only parsed fields, flat config_schema, no `hooks`;
- critical boundary sentences appear in docs.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REQUIRED = [
    "plugin.yaml", "__init__.py", "README.md", "AGENTS.md", "CHANGELOG.md",
    "NOTICE.md", "LICENSE", "after-install.md",
    "docs/architecture.md", "docs/compatibility.md", "docs/troubleshooting.md",
    "docs/selfcheck.md", "docs/patches.md", "docs/config-keys.md", "docs/eval.md",
]


def _fail(problems, msg: str) -> None:
    problems.append(msg)


def _collect_subcommands(parser: argparse.ArgumentParser) -> list[str]:
    names: list[str] = []
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, sub in action.choices.items():
                names.append(name)
                names.extend(_collect_subcommands(sub))
    return names


def main() -> int:
    problems: list[str] = []
    for rel in REQUIRED:
        if not (ROOT / rel).is_file():
            _fail(problems, f"missing required file: {rel}")

    import yaml
    from lib.version import PLUGIN_VERSION
    from lib import surfaces

    manifest = yaml.safe_load((ROOT / "plugin.yaml").read_text(encoding="utf-8"))
    if str(manifest.get("version")) != PLUGIN_VERSION:
        _fail(problems, f"plugin.yaml version {manifest.get('version')} != lib.version {PLUGIN_VERSION}")
    known = {
        "name", "version", "description", "author", "requires_env", "provides_tools",
        "provides_hooks", "kind", "hooks", "label", "optional_env", "platforms",
        "external_dependencies", "pip_dependencies", "provides_browser_providers",
        "provides_web_providers", "manifest_version", "api_version", "requires_plugins",
        "python_dependencies", "config_schema", "license", "homepage", "tags",
        "capabilities", "emits", "listens", "hermes", "depends",
    }
    extra = set(manifest) - known
    if extra:
        _fail(problems, f"plugin.yaml has non-host fields: {sorted(extra)}")
    if "hooks" in manifest:
        _fail(problems, "plugin.yaml must not declare top-level hooks")
    for key in (manifest.get("config_schema") or {}):
        if "." in key:
            _fail(problems, f"config_schema key must be flat: {key}")

    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    if f"## [{PLUGIN_VERSION}]" not in changelog:
        _fail(problems, f"CHANGELOG.md has no ## [{PLUGIN_VERSION}] entry")
    release = ROOT / "docs" / "releases" / f"{PLUGIN_VERSION}.md"
    if not release.is_file():
        _fail(problems, f"missing release notes: docs/releases/{PLUGIN_VERSION}.md")
    elif release.stat().st_size > 8192:
        _fail(problems, f"release notes exceed 8 KiB: {release.stat().st_size} bytes")

    parser = argparse.ArgumentParser(prog="hermes")
    sub = parser.add_subparsers(dest="command")
    purge = sub.add_parser("purge")
    surfaces.setup_cli(purge)
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    generated = sorted(set(_collect_subcommands(purge)))
    missing_cmds = [c for c in generated if f"`{c}" not in readme and f"| `{c}" not in readme]
    # nested subcommand names appear in combined rows like `reanchor list|show|...`
    missing_cmds = [c for c in missing_cmds if c not in readme]
    if missing_cmds:
        _fail(problems, f"README.md missing CLI commands: {missing_cmds}")

    docs_blob = "\n".join(
        (ROOT / rel).read_text(encoding="utf-8") for rel in REQUIRED if (ROOT / rel).is_file()
    )
    for phrase in (
        "unknown",
        "never folded into `ok`",
        "unsupported_key_by_host",
        "approvals.deny",
        "no_backup_no_hash",
        "No auto apply",
        "process start time",
        "transform_llm_output",
        "12",
        "no traffic",
        "offline only",
    ):
        if phrase not in docs_blob:
            _fail(problems, f"docs missing required boundary phrase: {phrase!r}")

    # Project-local verification skill contract (create-verification-skill).
    skill_dir = ROOT / ".agents" / "skills" / "verify-hermes-purge"
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        _fail(problems, "missing verification skill: .agents/skills/verify-hermes-purge/SKILL.md")
    else:
        text = skill_md.read_text(encoding="utf-8")
        if not text.startswith("---\n") or "\nname: verify-hermes-purge\n" not in text:
            _fail(problems, "verification SKILL.md must start with frontmatter naming verify-hermes-purge")
        headings = ["## Launch", "## Doctor", "## Drive", "## Evidence", "## Cleanup", "## Helpers"]
        positions = [text.find(h) for h in headings]
        if any(p < 0 for p in positions) or positions != sorted(positions):
            _fail(problems, f"verification SKILL.md must contain ordered sections: {headings}")
        for helper in ("prepare_home.py", "verify_smoke.py"):
            if not (skill_dir / "scripts" / helper).is_file():
                _fail(problems, f"verification helper missing: {helper}")
            if helper not in text:
                _fail(problems, f"verification SKILL.md does not invoke helper: {helper}")
    features_dir = skill_dir / "features"
    if not (features_dir / "README.md").is_file():
        _fail(problems, "verification feature map missing README.md")
    else:
        for feat in sorted(features_dir.glob("*.md")):
            if feat.name == "README.md":
                continue
            lines = feat.read_text(encoding="utf-8").splitlines()
            h1_count = sum(1 for line in lines if line.startswith("# "))
            h2s = [line for line in lines if line.startswith("## ")]
            expected_h2 = ["## Sub-features", "## How to get to it (user POV)",
                           "## Driving it with hermes.exe", "## Gotchas"]
            if h1_count != 1 or h2s != expected_h2:
                _fail(problems, f"feature file contract broken: {feat.name}: h1={h1_count} h2={h2s}")
            body = "\n".join(lines)
            if "Preconditions:" not in body or "- **" not in body:
                _fail(problems, f"feature drive section lacks Preconditions/labeled bullets: {feat.name}")

    if problems:
        for p in problems:
            print(f"check_docs: ERROR: {p}", file=sys.stderr)
        return 1
    print(f"check_docs: OK (version {PLUGIN_VERSION}, {len(generated)} CLI subcommands, "
          f"{len(REQUIRED)} required files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
