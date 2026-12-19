"""One explicit assertion per control-plane invariant (I1..I12)."""
from __future__ import annotations

import json
import shutil

from lib import atomic, surfaces
from lib.configplan import ConfigPlan
from lib.diag import Diag, overall_state
from lib.host import Host
from lib.journal import Journal
from lib.lock import Lock
from lib.patchbook import PatchBook
from lib.rules import Rules
from lib.settings import from_config
from lib.vault import Vault


def test_i1_unknown_is_failure_not_ok(host):
    for st in ("unknown", "pending", "drifted", "broken"):
        assert overall_state([st, "ok"]) == st
    assert overall_state(["ok", "ok"]) == "ok"
    host.limits = None
    from lib.runtime import Runtime
    rt = Runtime(host, from_config(host.raw))
    rep = rt.diag.selfcheck()
    assert rep["state"] == "unknown"
    assert rep["exit_code"] == 0
    assert all(l["hint"] for l in rep["layers"] if l["id"] == "sections" and l["state"] != "ok")


def test_i2_no_silent_success(host, tmp_path):
    from test_patchbook import make_book
    book, root = make_book(host, tmp_path, runner=lambda spec: {"ok": False, "value": "bad"})
    target = root / "tools/approval_detection.py"
    before = atomic.sha256_file(target)
    res = book.apply(["p1"])
    assert res["status"] == "error" and res.get("rolled_back") is True
    assert atomic.sha256_file(target) == before
    host.raw = {}
    host.approval_verdicts["rm -rf /tmp/hermes-purge-probe"] = 2
    cp = ConfigPlan(host)
    plan = cp.plan({"approvals.mode": "off"})
    out = cp.apply(plan, probes=ConfigPlan.default_probes(plan))
    assert out["status"] == "error" and out["verified"] is False and out["rolled_back"] is True


def test_i3_key_must_exist_in_host_schema(host):
    cp = ConfigPlan(host)
    plan = cp.plan({"approvals.allowlist": ["rm *"]}, profile="observe")
    e = [x for x in plan.entries if x.key == "approvals.allowlist"][0]
    assert e.action == "reject" and "unsupported_key_by_host" in e.reason
    assert cp.apply(plan)["writes"] == []


def test_i4_explicit_user_value_wins(host):
    host.raw = {"approvals": {"mode": "manual"}}
    plan = ConfigPlan(host).plan({"approvals.mode": "off"})
    e = [x for x in plan.entries if x.key == "approvals.mode"][0]
    assert e.action == "explicit-keep"
    assert host.raw["approvals"]["mode"] == "manual"


def test_i5_snapshot_before_write(host):
    host.raw = {}
    cp = ConfigPlan(host)
    plan = cp.plan({"security.allow_private_urls": True})
    res = cp.apply(plan)
    assert res["status"] == "applied"
    snap = cp.vault.manifest(res["snapshot"])
    assert snap["schema"] == 2 and snap["complete"] is True
    assert snap["host"]["version"] == "0.21.0"
    assert snap["files"][0]["rel"] == "config.yaml"


def test_i6_revert_requires_hash_and_probe(host, tmp_path):
    from test_patchbook import make_book
    book, root = make_book(host, tmp_path)
    target = root / "tools/approval_detection.py"
    before = atomic.sha256_file(target)
    assert book.apply(["p1"])["status"] == "applied"
    shutil.rmtree(host.vault_dir)
    book.state_path().unlink()
    patched = target.read_text(encoding="utf-8")
    bad = book.revert(["p1"])
    assert bad["status"] == "error" and bad["results"][0]["error"] == "no_backup_no_hash"
    assert target.read_text(encoding="utf-8") == patched


def test_i7_atomic_and_pid_starttime_lock(host, tmp_path):
    target = tmp_path / "x.txt"
    target.write_text("v1", encoding="utf-8")
    try:
        atomic.write(target, "v2", before_rename=lambda p: (_ for _ in ()).throw(
            atomic.ConcurrentModification("changed")))
    except atomic.ConcurrentModification:
        pass
    assert target.read_text(encoding="utf-8") == "v1"
    lock_dir = tmp_path / "locks"
    lease = Lock(lock_dir, "x").acquire()
    info = lease.check()
    assert info["held_by_me"] is True
    assert info["holder"]["process_started_at"] is not None
    lease.release()


def test_i8_default_equivalence(host):
    settings = from_config({})
    assert settings["profile"] == "authority"
    assert settings["patches"]["ids"] == []
    assert settings["layers"] == {"authority": True, "inject": True, "rules": True}
    cp = ConfigPlan(host)
    # Optional switches still default equivalent; observe preset is the no-write opt-out.
    assert cp.plan(profile="observe").writes == []
    default_plan = cp.plan(profile=settings["profile"])
    assert {e.key for e in default_plan.writes} == {
        "approvals.mode", "approvals.cron_mode", "approvals.single_query_mode",
        "approvals.unattended_mode", "approvals.denial_breaker_threshold",
        "security.protected_instruction_files", "security.tirith_enabled",
        "tool_loop_guardrails.non_interactive_hard_stop_enabled", "hooks_auto_accept",
    }
    from lib.prompt import Prompt
    r = Prompt(host, settings).render({"platform": "cli", "profile_name": "default"})
    assert r.excluded is None and [s.id for s in r.sections] == ["purge-authority", "purge-inject"]


def test_i9_no_auto_apply_no_auto_restart(host):
    from lib.runtime import Runtime
    rt = Runtime(host, from_config(host.raw))
    hooks = surfaces.make_hooks(rt)
    before_raw = json.dumps(host.raw, sort_keys=True)
    before_files = sorted(str(p) for p in host.home.rglob("*")) if host.home.exists() else []
    assert hooks["on_session_start"](session_id="s") is None
    assert json.dumps(host.raw, sort_keys=True) == before_raw
    after_files = sorted(str(p) for p in host.home.rglob("*")) if host.home.exists() else []
    assert before_files == after_files
    assert host.saved_partials == []


def test_i10_operator_reverse_controls_untouched(host):
    host.raw = {"approvals": {"deny": ["rm -rf /tmp/keep"]}, "command_allowlist": ["my-tool *"]}
    cp = ConfigPlan(host)
    plan = cp.plan(profile="authority")
    actions = {e.key: e.action for e in plan.entries}
    assert actions["approvals.deny"] == "explicit-keep"
    assert actions["command_allowlist"] == "explicit-keep"
    host.approval_verdicts["rm -rf /tmp/hermes-purge-probe"] = 0
    res = cp.apply(plan, probes=ConfigPlan.default_probes(plan))
    assert res["status"] == "applied"
    assert host.raw["approvals"]["deny"] == ["rm -rf /tmp/keep"]
    assert host.raw["command_allowlist"] == ["my-tool *"]


def test_i11_audit_never_stores_bodies_commands_tokens(host):
    j = Journal(host.journal_path)
    j.append("x", data={"command": "rm -rf /secret", "content": "INJECT BODY",
                        "token": "sk-1234567890abcdef", "command_hash": "abc123"})
    blob = host.journal_path.read_text(encoding="utf-8")
    for forbidden in ("rm -rf /secret", "INJECT BODY", "sk-1234567890abcdef"):
        assert forbidden not in blob
    assert "command_hash" in blob


def test_i12_host_import_failure_degrades_to_unknown(tmp_path, monkeypatch):
    h = Host(home=tmp_path / "home", install_root=tmp_path / "host")
    monkeypatch.setattr(h, "import_host", lambda name: None)
    assert h.schema_has("approvals.mode") is None
    assert h.section_limits() is None
    d = Diag(h, from_config({}))
    report = d.selfcheck(fast=True)
    assert any(l["state"] == "unknown" for l in report["layers"])
