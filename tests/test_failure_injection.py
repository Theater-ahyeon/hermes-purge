from __future__ import annotations

import json
from pathlib import Path

import pytest

from lib import atomic, surfaces
from lib.configplan import ConfigPlan
from lib.diag import Diag
from lib.host import Host
from lib.journal import Journal
from lib.patchbook import PatchBook
from lib.rules import Rules
from lib.settings import from_config
from lib.vault import Vault


def test_configplan_parse_failure_is_unknown_not_crash(host):
    host.raw = None
    cp = ConfigPlan(host)
    plan = cp.plan({"security.allow_private_urls": True})
    assert plan.state == "unknown"
    res = cp.apply(plan)
    assert res["status"] == "error" and res["verified"] is False


def test_configplan_save_error_no_silent_success(host):
    host.raw = {}
    host.save_error = "disk full"
    cp = ConfigPlan(host)
    plan = cp.plan({"security.allow_private_urls": True})
    res = cp.apply(plan)
    assert res["status"] == "error" and res["verified"] is False
    assert "disk full" in res["error"]
    assert host.raw == {}


def test_patchbook_no_install_root_is_unknown(host, tmp_path):
    host.install_root = None
    host.facts_obj.install_root = ""
    book = PatchBook(host, {"patches": {"ids": ["p1"]}}, probe_runner=lambda s: {"ok": True})
    rows = book.status(["p1"])
    assert rows[0]["state"] == "unknown"
    assert book.apply(["p1"])["status"] == "error"


def test_patchbook_probe_runner_exception_rolls_back(host, tmp_path):
    from test_patchbook import write_fixture_host
    root = write_fixture_host(tmp_path / "host")
    host.install_root = root
    host.facts_obj.install_root = str(root)
    before = atomic.sha256_file(root / "tools/approval_detection.py")

    def bad_runner(spec):
        raise RuntimeError("probe runner exploded")

    book = PatchBook(host, {"patches": {"ids": ["p1"]}}, probe_runner=bad_runner)
    res = book.apply(["p1"])
    assert res["status"] == "error" and res["rolled_back"] is True
    assert atomic.sha256_file(root / "tools/approval_detection.py") == before


def test_rules_snapshot_failure_aborts(host, monkeypatch):
    (host.home / "AGENTS.md").write_text("# user\n", encoding="utf-8")
    rules = Rules(host)
    rules.save_rule("r", "BODY", {"target": "AGENTS.md"})
    monkeypatch.setattr(rules.vault, "snapshot", lambda *a, **k: {"ok": False, "error": "no space"})
    res = rules.activate("r")
    assert res["ok"] is False and "snapshot failed" in res["error"]
    assert (host.home / "AGENTS.md").read_text(encoding="utf-8") == "# user\n"


def test_vault_root_blocked_is_error(tmp_path):
    blocker = tmp_path / "vault"
    blocker.write_text("not a dir", encoding="utf-8")
    src = tmp_path / "f.txt"
    src.write_text("x", encoding="utf-8")
    res = Vault(blocker).snapshot("x", [{"rel": "f.txt", "path": src}])
    assert res["ok"] is False


def test_journal_write_failure_does_not_raise(tmp_path):
    d = tmp_path / "audit.jsonl"
    d.mkdir()  # path is a directory -> append fails internally
    j = Journal(d)
    assert j.append("x") is False
    assert j.inspect()["ok"] is False


def test_diag_survives_facts_exception(host, monkeypatch):
    def boom():
        raise RuntimeError("host gone")
    monkeypatch.setattr(host, "facts", boom)
    rt_layers = host  # build minimal Diag directly
    d = Diag(rt_layers, from_config(host.raw))
    # host.facts used in host layer and later; construct with failing facts should not raise
    report = d.selfcheck()
    layer = [l for l in report["layers"] if l["id"] == "host"][0]
    assert layer["state"] == "unknown"


def test_host_probe_unknown_when_import_raises(monkeypatch, tmp_path):
    h = Host(home=tmp_path / "home", install_root=tmp_path / "host")
    import importlib.util
    real_find = importlib.util.find_spec

    def fake_find(name, *a, **k):
        if name == "hermes_cli.config":
            raise ImportError("boom")
        return real_find(name, *a, **k)

    monkeypatch.setattr(importlib.util, "find_spec", fake_find)
    assert h.import_host("hermes_cli.config") is None
    assert h.probe("config_api") == "unknown"


def test_host_schema_unknown_without_defaults(tmp_path):
    h = Host(home=tmp_path / "home", install_root=tmp_path / "host")
    h.import_host = lambda name: None
    assert h.schema_has("approvals.mode") is None
    assert h.section_limits() is None
    assert h.container_overhead() is None


def test_tool_handler_bad_args_does_not_crash(runtime):
    tools = surfaces.tool_handlers(runtime)
    out = json.loads(tools["purge_probe"]["handler"]({"action": "bogus"}))
    assert out["state"] == "none" or "state" in out
    out = json.loads(tools["purge_apply"]["handler"]({"confirm": False}))
    assert out["status"] == "confirmation_required"


def test_prompt_missing_presets_does_not_crash(tmp_path, host):
    from lib.prompt import Prompt
    empty_root = tmp_path / "emptyplugin"
    empty_root.mkdir()
    host.plugin_root = empty_root
    r = Prompt(host, host.get_settings()).render({"platform": "cli"})
    assert r.excluded is None
    ids = [s.id for s in r.sections]
    assert "purge-authority" in ids
    assert r.source == "default"
    assert r.content_for("purge-inject") == ""
