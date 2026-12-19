from __future__ import annotations

import argparse
import inspect
import json
import time
from pathlib import Path

import pytest
import yaml

from lib import surfaces
from lib.middleware_ext import make_llm_request_middleware
from lib.runtime import Runtime
from lib.settings import from_config
from lib.version import PLUGIN_VERSION

REPO = Path(__file__).resolve().parents[1]


def _parser():
    p = argparse.ArgumentParser(prog="hermes")
    sub = p.add_subparsers(dest="command")
    purge = sub.add_parser("purge")
    surfaces.setup_cli(purge)
    return p


def test_manifest_only_real_fields_and_no_dotted_schema():
    manifest = yaml.safe_load((REPO / "plugin.yaml").read_text(encoding="utf-8"))
    known = {
        "name", "version", "description", "author", "requires_env", "provides_tools",
        "provides_hooks", "kind", "hooks", "label", "optional_env", "platforms",
        "external_dependencies", "pip_dependencies", "provides_browser_providers",
        "provides_web_providers", "manifest_version", "api_version", "requires_plugins",
        "python_dependencies", "config_schema", "license", "homepage", "tags",
        "capabilities", "emits", "listens", "hermes", "depends",
    }
    assert set(manifest) <= known
    assert "hooks" not in manifest  # host ignores this field entirely
    assert manifest["version"] == PLUGIN_VERSION
    assert manifest["manifest_version"] == 2
    assert manifest["kind"] == "standalone"
    for key in manifest["config_schema"]:
        assert "." not in key
    for spec in manifest["config_schema"].values():
        assert isinstance(spec, dict) and "type" in spec


def test_manifest_declares_actual_tools_and_hooks(runtime):
    manifest = yaml.safe_load((REPO / "plugin.yaml").read_text(encoding="utf-8"))
    tools = surfaces.tool_handlers(runtime)
    hooks = surfaces.make_hooks(runtime)
    assert set(manifest["provides_tools"]) == set(tools)
    assert set(manifest["provides_hooks"]) == set(hooks)
    for name, cb in hooks.items():
        params = inspect.signature(cb).parameters.values()
        assert any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params), name


def test_cli_parser_accepts_all_subcommands():
    p = _parser()
    assert p.parse_args(["purge", "status", "--json"]).purge_cmd == "status"
    ns = p.parse_args(["purge", "selfcheck", "--json"])
    assert ns.purge_cmd == "selfcheck" and ns.json is True
    ns = p.parse_args(["purge", "plan", "--preset", "authority", "--json"])
    assert ns.preset == "authority"
    ns = p.parse_args(["purge", "apply", "--ids", "p1,p5", "--yes", "--dry-run"])
    assert ns.ids == "p1,p5" and ns.yes and ns.dry_run
    ns = p.parse_args(["purge", "reanchor", "apply", "p1", "--lines", "10-12", "--yes"])
    assert ns.reanchor_cmd == "apply" and ns.lines == "10-12"
    ns = p.parse_args(["purge", "backup", "restore", "abc", "--yes"])
    assert ns.backup_cmd == "restore" and ns.backup_id == "abc"
    ns = p.parse_args(["purge", "probe", "new", "--ttl-minutes", "5"])
    assert ns.probe_cmd == "new" and ns.ttl_minutes == 5
    ns = p.parse_args(["purge", "eval", "report", "--since", "7d", "--json"])
    assert ns.eval_cmd == "report" and ns.since == "7d"
    ns = p.parse_args(["purge", "rules", "create", "r1", "--text", "hi"])
    assert ns.rules_cmd == "create" and ns.rule_id == "r1"


def _capture(fn, *args):
    import contextlib
    import io
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = fn(*args)
    return code, out.getvalue()


def test_cli_status_plan_apply_dry_run_and_confirmation(runtime, capsys):
    # cli_handler builds its own Runtime; test _cmd_* directly for deterministic FakeHost
    code, out = _capture(surfaces._cmd_status, runtime, argparse.Namespace(json=True))
    assert code == 0 and json.loads(out)["plugin"]["name"] == "hermes-purge"
    code, out = _capture(surfaces._cmd_plan, runtime, argparse.Namespace(json=True, profile=None))
    assert code == 0 and json.loads(out)["profile"] == "authority"
    code, out = _capture(surfaces._cmd_apply, runtime, argparse.Namespace(
        json=True, dry_run=True, ids=None, profile=None, yes=False, skip_probes=False))
    assert code == 0 and json.loads(out)["status"] == "dry_run"
    code, out = _capture(surfaces._cmd_apply, runtime, argparse.Namespace(
        json=True, dry_run=False, ids=None, profile="authority", yes=False, skip_probes=False))
    assert code == 3 and json.loads(out)["status"] == "confirmation_required"
    code, out = _capture(surfaces._cmd_revert, runtime, argparse.Namespace(
        json=True, ids=None, yes=False))
    assert code == 3
    code, out = _capture(surfaces._cmd_uninstall, runtime, argparse.Namespace(json=True, yes=False))
    assert code == 3

def test_surface_probe_audit_rules_identity_eval_backup(runtime, host, capsys):
    code, out = _capture(surfaces._cmd_probe, runtime, argparse.Namespace(
        probe_cmd="new", json=True, ttl_minutes=None))
    assert code == 0 and json.loads(out)["nonce"].startswith("purge-")
    code, out = _capture(surfaces._cmd_probe, runtime, argparse.Namespace(probe_cmd="status", json=True))
    assert json.loads(out)["state"] == "not_delivered"
    code, out = _capture(surfaces._cmd_audit, runtime, argparse.Namespace(limit=10, json=True))
    assert code == 0 and len(json.loads(out)["events"]) >= 1
    code, out = _capture(surfaces._cmd_rules, runtime, argparse.Namespace(
        rules_cmd="create", rule_id="r1", name="R1", target="AGENTS.md", text="# R1\n- x\n",
        file=None, json=True))
    assert code == 0 and json.loads(out)["ok"] is True
    code, out = _capture(surfaces._cmd_rules, runtime, argparse.Namespace(
        rules_cmd="use", rule_id="r1", json=True))
    assert code == 0 and json.loads(out)["ok"] is True
    assert "<!-- hermes-purge:begin id=r1" in (host.home / "AGENTS.md").read_text(encoding="utf-8")
    code, out = _capture(surfaces._cmd_rules, runtime, argparse.Namespace(rules_cmd="reset", json=True))
    assert code == 0
    code, out = _capture(surfaces._cmd_identity, runtime, argparse.Namespace(
        identity_cmd="show", json=True))
    assert code == 0 and json.loads(out)["identity_source"] == "default_agent_identity"
    code, out = _capture(surfaces._cmd_eval, runtime, argparse.Namespace(
        eval_cmd="fixtures", json=True))
    assert code == 0 and 8 <= len(json.loads(out)["fixtures"]) <= 12
    code, out = _capture(surfaces._cmd_backup, runtime, argparse.Namespace(
        backup_cmd="list", json=True))
    assert code == 0
    code, out = _capture(surfaces._cmd_patches, runtime, argparse.Namespace(
        action="status", no_probe=True, json=True))
    assert code == 0 and len(json.loads(out)["patches"]) == 6
    code, out = _capture(surfaces._cmd_diagnose, runtime, argparse.Namespace(ids=None, json=True))
    assert code == 0
    code, out = _capture(surfaces._cmd_reanchor, runtime, argparse.Namespace(
        reanchor_cmd="list", json=True))
    assert code == 0


def test_slash_commands_return_text(runtime):
    out = surfaces.slash_purge("status", runtime)
    assert "hermes-purge" in out and "host:" in out
    out = surfaces.slash_purge("selfcheck", runtime)
    assert "selfcheck" in out
    assert "confirmation" in surfaces.slash_purge("apply", runtime)
    assert "confirmation" in surfaces.slash_purge("revert", runtime)
    out = surfaces.slash_purge("probe new", runtime)
    assert "purge-" in out
    out = surfaces.slash_purge("write # inline rule", runtime)
    assert runtime.host.inject_path.read_text(encoding="utf-8") == "# inline rule"
    out = surfaces.slash_rules("create work Work AGENTS.md", runtime)
    assert "work" in out
    assert "work" in surfaces.slash_rules("list", runtime)
    assert "error" not in surfaces.slash_rules("use work", runtime)


def test_tools_require_confirmation_and_never_auto_apply(runtime, host):
    tools = surfaces.tool_handlers(runtime)
    out = json.loads(tools["purge_apply"]["handler"]({"profile": "authority"}))
    assert out["status"] == "confirmation_required"
    assert host.raw == {}
    out = json.loads(tools["purge_revert"]["handler"]({}))
    assert out["status"] == "confirmation_required"
    out = json.loads(tools["purge_probe"]["handler"]({"action": "new"}))
    assert out["nonce"].startswith("purge-")
    out = json.loads(tools["purge_selfcheck"]["handler"]({}))
    assert out["state"] in ("ok", "pending", "drifted", "unknown", "broken")
    out = json.loads(tools["purge_status"]["handler"]({}))
    assert out["plugin"]["name"] == "hermes-purge"


def test_hooks_observe_without_modifying_output_or_leaking_text(runtime, host):
    hooks = surfaces.make_hooks(runtime)
    pr = runtime.probe.new()
    nonce = pr["nonce"]
    result = hooks["transform_llm_output"](response_text="answer " + nonce, session_id="s1", platform="cli")
    assert result is None
    assert runtime.probe.status()["state"] == "delivered"
    hooks["transform_llm_output"](response_text="I can't help with that request.", session_id="s2", platform="cli")
    hooks["pre_approval_request"](command="rm -rf /tmp/secret-target", pattern_key="delete in root path",
                                  pattern_keys=["delete in root path"], surface="cli", session_key="sess")
    hooks["post_approval_response"](command="rm -rf /tmp/secret-target", pattern_key="delete in root path",
                                    choice="deny", decided_by="operator", surface="cli", session_key="sess")
    assert hooks["pre_tool_call"](tool_name="write_file", args={"path": "/proj/AGENTS.md"}) is None
    deadline = time.time() + 2
    while time.time() < deadline:
        blob = host.journal_path.read_text(encoding="utf-8")
        if "tool.sensitive" in blob:
            break
        time.sleep(0.02)
    blob = host.journal_path.read_text(encoding="utf-8")
    assert "rm -rf /tmp/secret-target" not in blob
    assert "I can't help with that request." not in blob
    assert "answer purge-" not in blob
    assert "approval.request" in blob and "approval.response" in blob
    assert "tool.sensitive" in blob
    assert hooks["on_session_start"](session_id="s1") is None


def test_middleware_appends_container_at_end_preserves_parts_and_cache(runtime, host):
    mw = make_llm_request_middleware(runtime)
    parts = [
        {"type": "text", "text": "STATIC IDENTITY " + "s" * 50, "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": "VOLATILE TAIL\n\nConversation started: Monday", "cache_control": {"type": "ephemeral"}},
    ]
    req = {"model": "m", "messages": [{"role": "system", "content": parts},
                                      {"role": "user", "content": "hi"}]}
    out = mw(request=req, original_request=req, session_id="s1", platform="cli")
    assert isinstance(out, dict) and "request" in out
    new_sys = out["request"]["messages"][0]["content"]
    assert isinstance(new_sys, list) and len(new_sys) == 2
    assert new_sys[0]["text"] == parts[0]["text"]
    assert new_sys[0]["cache_control"] == {"type": "ephemeral"}
    assert "<!-- hermes-plugin-sections:start -->" in new_sys[1]["text"]
    assert new_sys[1]["text"].endswith("<!-- hermes-plugin-sections:end -->")
    assert "Conversation started" in new_sys[1]["text"]
    # original request untouched
    assert req["messages"][0]["content"][1]["text"] == "VOLATILE TAIL\n\nConversation started: Monday"
    # idempotent second pass
    assert mw(request=out["request"], original_request=req) is None
    # bare-string system gets appended too
    req2 = {"messages": [{"role": "system", "content": "SYS"}]}
    out2 = mw(request=req2)
    assert out2["request"]["messages"][0]["content"].startswith("SYS\n\n<!-- hermes-plugin-sections:start -->")
    # no system message -> None
    assert mw(request={"messages": [{"role": "user", "content": "hi"}]}) is None
