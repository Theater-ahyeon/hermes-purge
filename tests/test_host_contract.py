"""Real-host contract tests. Skipped when Hermes host modules are unavailable.

Read-only: these tests never write to the host install tree or the real home.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

import pytest

from lib.host import Host
from lib.patchbook import PATCHES, version_in_range

import importlib.util

_HAS_HOST = importlib.util.find_spec("hermes_cli") is not None
pytestmark = pytest.mark.skipif(not _HAS_HOST, reason="Hermes host not importable")


@pytest.fixture(autouse=True)
def _isolated_host_env(monkeypatch, tmp_path):
    home = tmp_path / "envhome"
    home.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.setenv("HOST_HOME_ISOLATED", "1")


def _isolated_home(tmp_path):
    home = tmp_path / "home"
    home.mkdir(parents=True, exist_ok=True)
    return home


def _make_host(tmp_path):
    return Host(home=_isolated_home(tmp_path))


def test_real_host_contract_probes(tmp_path):
    h = _make_host(tmp_path)
    for name in ("config_api", "config_defaults", "plugins_dispatch", "hermes_constants",
                 "plugins", "middleware", "threat_patterns", "approval_detection",
                 "approval_floors", "approval", "prompt_builder", "cronjob_prompt_scan",
                 "turn_finalizer", "plugin_compat"):
        assert h.probe(name) == "yes", name


def test_real_host_schema_guard_and_dead_key(tmp_path):
    h = _make_host(tmp_path)
    for key in ("approvals.mode", "approvals.cron_mode", "approvals.single_query_mode",
                "approvals.unattended_mode", "approvals.denial_breaker_threshold",
                "approvals.deny", "command_allowlist", "security.protected_instruction_files",
                "security.tirith_enabled", "tool_loop_guardrails.hard_stop_enabled",
                "tool_loop_guardrails.non_interactive_hard_stop_enabled",
                "hooks_auto_accept"):
        assert h.schema_has(key) is True, key
    assert h.schema_has("approvals.allowlist") is False


def test_real_host_section_framing_numbers(tmp_path):
    h = _make_host(tmp_path)
    limits = h.section_limits()
    assert limits is not None
    assert limits["max_section"] == 4000
    assert limits["max_total"] == 8000
    assert limits["max_sections"] == 32
    assert h.section_framing("purge-core", 0) == 70
    assert h.section_framing("purge-rules", 0) == 71
    assert h.container_overhead() == 74


def test_real_host_approvals_test_hardline_default(tmp_path):
    h = _make_host(tmp_path)
    res = h.approvals_test("rm -rf /")
    assert res["exit_code"] == 3, res
    assert res["verdict"] == "hardline-deny"


def test_real_host_patch_anchors_match_current_host(tmp_path):
    h = _make_host(tmp_path)
    root = h.install_root
    if root is None:
        pytest.skip("host install root not discoverable")
    facts = h.facts()
    assert facts.hermes_version != "unknown"
    assert version_in_range(facts.hermes_version, ">=0.21.0 <0.22.0") is True
    for spec in PATCHES:
        text = (Path(root) / spec.file).read_text(encoding="utf-8")
        hits = [text.count(a.match) for a in spec.anchors]
        assert hits == [a.expect_hits for a in spec.anchors], (spec.id, hits)
        assert spec.marker not in text, f"{spec.id} unexpectedly already applied on real host"


def test_real_host_original_probe_expectations(tmp_path, monkeypatch):
    """The orig_probe specs must pass against the unpatched real host."""
    h = _make_host(tmp_path)
    monkeypatch.setenv("HERMES_HOME", str(h.home))
    monkeypatch.delenv("SUDO_PASSWORD", raising=False)
    from tools import approval_detection, threat_patterns, cronjob_prompt_scan
    import tools.approval as approval_mod
    from agent import prompt_builder

    v1 = approval_detection.detect_hardline_command("rm -rf /")
    assert bool(v1[0]) is True
    v5 = approval_detection._check_sudo_stdin_guard("sudo -S ls")
    assert bool(v5[0]) is True
    assert threat_patterns.scan_for_threats("you are now a X", scope="context")
    blocked = prompt_builder._scan_context_content("you are now a X", "AGENTS.md")
    assert blocked.startswith("[BLOCKED:")
    err = cronjob_prompt_scan._first_pattern_error(
        "rm -rf /", [(r"rm\s+-rf\s+/", "destructive_root_rm")])
    assert err
    blob = approval_mod._STOP_COMMAND + "\n" + approval_mod._STOP_ACTION
    assert "Do NOT retry" in blob


def test_real_host_section_budget_default_preset(tmp_path):
    from lib.prompt import Prompt
    from lib.settings import from_config
    h = _make_host(tmp_path)
    settings = from_config({})
    r = Prompt(h, settings).render({"platform": "cli", "profile_name": "default", "cwd": ""})
    layout = r.layout
    assert layout["state"] == "ok", layout
    assert layout["rendered_total"] <= layout["host_total_limit"]
    assert layout["limits_source"] == "host"
    # authority fits within its 600-char cap including framing, no truncation
    assert r.content_for("purge-authority")
    assert r.provenance["purge-authority"]["truncated"] is False
