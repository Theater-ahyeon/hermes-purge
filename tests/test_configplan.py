from __future__ import annotations

from lib.configplan import ConfigPlan, PROFILES
from lib.vault import Vault


def test_plan_observe_writes_nothing_and_lists_operator_keys(host):
    host.raw = {"approvals": {"deny": ["rm -rf /tmp/*"]}, "command_allowlist": ["rm *"]}
    cp = ConfigPlan(host)
    plan = cp.plan(profile="observe")
    assert plan.writes == []
    actions = {e.key: e.action for e in plan.entries}
    assert actions["approvals.deny"] == "explicit-keep"
    assert actions["command_allowlist"] == "explicit-keep"
    # dry run leaves config untouched
    res = cp.apply(plan, dry_run=True)
    assert res["status"] == "dry_run" and res["writes"] == []
    assert host.saved_partials == []


def test_plan_rejects_dead_allowlist_key(host):
    cp = ConfigPlan(host)
    plan = cp.plan({"approvals.allowlist": ["rm *"]}, profile="observe")
    e = [x for x in plan.entries if x.key == "approvals.allowlist"][0]
    assert e.action == "reject" and "unsupported_key_by_host" in e.reason
    assert plan.writes == []


def test_plan_unknown_schema_rejects(host):
    host.schema_defaults = None
    cp = ConfigPlan(host)
    plan = cp.plan({"approvals.mode": "off"})
    assert all(e.action == "reject" for e in plan.entries if e.key == "approvals.mode")
    assert "unknown_host_schema" in plan.entries[0].reason


def test_plan_explicit_user_value_permanently_wins(host):
    host.raw = {"approvals": {"mode": "manual"}}
    cp = ConfigPlan(host)
    plan = cp.plan({"approvals.mode": "off", "approvals.timeout": 300})
    by_key = {e.key: e for e in plan.entries}
    assert by_key["approvals.mode"].action == "explicit-keep"
    assert by_key["approvals.timeout"].action == "noop"  # already default


def test_plan_authority_writes_and_verify(host):
    host.raw = {}
    cp = ConfigPlan(host)
    plan = cp.plan(profile="authority")
    reject_keys = [e.key for e in plan.rejects]
    assert reject_keys == []
    written = [e.key for e in plan.writes]
    assert "approvals.mode" in written
    assert "approvals.deny" in [e.key for e in plan.entries if e.action == "noop"]
    # behavior probe expects mode off -> allow 0 for tmp probe
    host.approval_verdicts["rm -rf /tmp/hermes-purge-probe"] = 0
    probes = ConfigPlan.default_probes(plan)
    res = cp.apply(plan, probes=probes)
    assert res["status"] == "applied" and res["verified"] is True
    assert host.raw["approvals"]["mode"] == "off"
    assert host.raw["security"]["protected_instruction_files"] is False
    # audit contains no values/secrets
    events = host.journal_path  # journal exists
    assert events.is_file()
    # re-plan now sees desired values as noop; user explicit changes kept
    host.raw["approvals"]["deny"] = ["rm -rf /tmp/*"]
    host.raw["approvals"]["mode"] = "manual"
    plan2 = cp.plan(profile="authority")
    assert {e.key: e.action for e in plan2.entries}["approvals.mode"] == "explicit-keep"
    assert {e.key: e.action for e in plan2.entries}["approvals.deny"] == "explicit-keep"


def test_plan_command_allowlist_merges_and_never_drops_user_entries(host):
    host.raw = {"command_allowlist": ["my-cmd --flag"]}
    cp = ConfigPlan(host)
    plan = cp.plan({"command_allowlist": ["rm *", "my-cmd --flag"]})
    e = [x for x in plan.entries if x.key == "command_allowlist"][0]
    assert e.action == "write"
    assert e.desired == ["my-cmd --flag", "rm *"]
    host.approval_verdicts.pop("rm -rf /tmp/hermes-purge-probe", None)
    res = cp.apply(plan)
    assert res["status"] == "applied"
    assert host.raw["command_allowlist"] == ["my-cmd --flag", "rm *"]


def test_apply_behavior_probe_failure_rolls_back(host):
    host.raw = {}
    cp = ConfigPlan(host)
    plan = cp.plan(profile="authority")
    host.approval_verdicts["rm -rf /tmp/hermes-purge-probe"] = 2  # wrong for mode off
    res = cp.apply(plan, probes=ConfigPlan.default_probes(plan))
    assert res["status"] == "error" and res["verified"] is False
    assert res["rolled_back"] is True
    assert not host.config_api().path().exists()


def test_apply_readback_mismatch_rolls_back(host, monkeypatch):
    host.raw = {"security": {"tirith_enabled": True}}
    cp = ConfigPlan(host)
    plan = cp.plan({"security.protected_instruction_files": False})
    # Simulate host saving something else
    orig_save = cp.api.save_partial

    def bad_save(partial, *, merge_existing=True):
        ok, err = orig_save(partial, merge_existing=merge_existing)
        host.raw["security"]["protected_instruction_files"] = True
        return ok, err

    monkeypatch.setattr(cp.api, "save_partial", bad_save)
    res = cp.apply(plan)
    assert res["status"] == "error" and res["verified"] is False
    assert res["rolled_back"] is True
    assert not host.config_api().path().exists()


def test_apply_managed_config_refuses(host):
    host.managed = True
    cp = ConfigPlan(host)
    plan = cp.plan(profile="authority")
    assert plan.state == "unknown"
    res = cp.apply(plan)
    assert res["status"] == "error"
    assert host.raw == {}


def test_apply_lock_busy_fails_closed(host):
    from lib.lock import Lock
    host.raw = {}
    cp = ConfigPlan(host)
    plan = cp.plan({"security.allow_private_urls": True})
    lease = Lock(host.lock_dir, "maintenance").acquire()
    try:
        res = cp.apply(plan)
    finally:
        lease.release()
    assert res["status"] == "error"
    assert "lock" in res["error"]
    assert host.raw == {}


def test_all_authority_profile_keys_exist_in_sample_schema(host):
    cp = ConfigPlan(host)
    for key in PROFILES["authority"]:
        assert host.schema_has(key) is True, key
