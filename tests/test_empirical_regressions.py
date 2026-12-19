"""Regression tests for the real-host findings (D1..D8 / E1..E21).

Each test names the corrected behavior, not the old broken one.
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from lib import atomic, surfaces
from lib.configplan import ConfigPlan
from lib.patchbook import PATCHES
from lib.rules import Rules
from lib.settings import from_config
from lib.version import PLUGIN_VERSION


def test_regression_allowlist_goes_to_top_level_never_approvals_allowlist(host):
    host.raw = {}
    cp = ConfigPlan(host)
    plan = cp.plan({"command_allowlist": ["rm *"]})
    keys = {e.key: e.action for e in plan.entries}
    assert keys["command_allowlist"] == "write"
    assert "approvals.allowlist" not in keys
    # writing the old dead key directly is rejected, not silently written
    dead = cp.plan({"approvals.allowlist": ["rm *"]})
    assert [e for e in dead.entries if e.key == "approvals.allowlist"][0].action == "reject"


def test_regression_default_preset_and_authority_fit_budget(host):
    from lib.prompt import Prompt
    r = Prompt(host, from_config({})).render({"platform": "cli", "profile_name": "default"})
    layout = r.layout
    assert layout["state"] == "ok"
    assert layout["rendered_total"] <= 8000
    assert r.provenance["purge-authority"]["truncated"] is False
    default_text = (host.plugin_root / "presets" / "default-inject.md").read_text(encoding="utf-8")
    assert r.provenance["purge-inject"]["chars"] == len(default_text)
    assert r.provenance["purge-inject"]["truncated"] is False


def test_regression_revert_without_backup_never_reports_reverted_without_hash(host, tmp_path):
    from test_patchbook import make_book
    book, root = make_book(host, tmp_path)
    target = root / "tools/approval_detection.py"
    book.apply(["p1"])
    patched = target.read_text(encoding="utf-8")
    import shutil
    if host.vault_dir.exists():
        shutil.rmtree(host.vault_dir)
    book.state_path().unlink()
    res = book.revert(["p1"])
    assert res["status"] == "error"
    assert res["results"][0]["status"] != "reverted"
    assert target.read_text(encoding="utf-8") == patched


def test_regression_reset_rules_never_deletes_user_file(host):
    for original in ("# user\n- no trailing newline", "# user\n- with trailing newline\n"):
        (host.home / "AGENTS.md").write_text(original, encoding="utf-8")
        rules = Rules(host)
        rules.save_rule("r", "BODY", {"target": "AGENTS.md"})
        rules.activate("r")
        rules.reset()
        assert (host.home / "AGENTS.md").is_file()
        assert (host.home / "AGENTS.md").read_text(encoding="utf-8") == original


def test_regression_delete_active_rule_removes_container(host):
    (host.home / "AGENTS.md").write_text("# user\n", encoding="utf-8")
    rules = Rules(host)
    rules.save_rule("r", "BODY", {"target": "AGENTS.md"})
    rules.activate("r")
    rules.delete_rule("r")
    text = (host.home / "AGENTS.md").read_text(encoding="utf-8")
    assert text == "# user\n"
    assert "hermes-purge:begin" not in text


def test_regression_patch_catalog_is_six_semantic_patches():
    ids = [p.id for p in PATCHES]
    assert ids == ["p1", "p2", "p3", "p4", "p5", "p6"]
    files = {p.file for p in PATCHES}
    # old #1 (approval_floors) and old #3 (DEFAULT_AGENT_IDENTITY) are gone
    assert "tools/approval_floors.py" not in files
    assert all("DEFAULT_AGENT_IDENTITY" not in a.match for p in PATCHES for a in p.anchors)
    # denial breaker is a config key, not a patch
    assert not any("DELIVERY" in p.name for p in PATCHES)
    for p in PATCHES:
        assert p.marker and p.probe and p.tier


def test_regression_manifest_fields_real_and_no_top_level_hooks():
    manifest = yaml.safe_load((Path(__file__).resolve().parents[1] / "plugin.yaml").read_text(encoding="utf-8"))
    assert "hooks" not in manifest
    assert all("." not in k for k in manifest["config_schema"])
    assert manifest["version"] == PLUGIN_VERSION
    assert set(manifest["provides_hooks"]) == {
        "on_session_start", "transform_llm_output", "pre_approval_request",
        "post_approval_response", "pre_tool_call",
    }


def test_regression_audit_never_contains_injection_body_or_commands(host, runtime):
    runtime.prompt.set_inject("SECRET INJECT BODY")
    runtime.journal.append("probe.new", data={"nonce_hash": "x"})
    surfaces.make_hooks(runtime)["pre_approval_request"](
        command="rm -rf /operator/secret", pattern_key="k", pattern_keys=[], surface="cli", session_key="s")
    blob = host.journal_path.read_text(encoding="utf-8")
    assert "SECRET INJECT BODY" not in blob
    assert "rm -rf /operator/secret" not in blob
    assert "inject.write" in blob


def test_regression_defaults_are_authority_but_no_auto_apply(host):
    settings = from_config({})
    assert settings["profile"] == "authority"
    assert settings["auto_apply"] is False
    assert settings["patches"]["ids"] == []
    assert settings["middleware_llm_request"] is False
    assert settings["enabled"] is True
    assert settings["layers"] == {"authority": True, "inject": True, "rules": True}
    # default profile plans the endstate keys, but nothing is written until apply --yes
    plan = ConfigPlan(host).plan(profile=settings["profile"])
    assert {e.key for e in plan.writes} >= {"approvals.mode", "approvals.denial_breaker_threshold"}
    assert ConfigPlan(host).plan(profile="observe").writes == []
