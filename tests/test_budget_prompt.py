from __future__ import annotations

import itertools
import json

import pytest

from lib import atomic
from lib.budget import Budget, Section
from lib.prompt import AUTHORITY_CAP, Prompt


def test_budget_uses_host_framing_formula(host):
    host.limits = None
    host.section_limits = lambda: {
        "max_section": 4000, "max_total": 8000, "max_sections": 32,
        "container": 74, "separator": 2, "source": "host", "framing": "formula",
    }
    budget = Budget(host)
    secs = [Section("purge-authority", "A" * 100, cap=600),
            Section("purge-inject", "B" * 3000)]
    layout = budget.allocate(secs)
    assert layout.state == "ok"
    # container 74 + (100+70) + 2 + (3000+72)
    expected = 74 + (100 + host.section_framing("purge-authority", 100)) + 2 + \
        (3000 + host.section_framing("purge-inject", 3000))
    assert layout.rendered_total == expected
    assert layout.host_total_limit == 8000
    assert layout.max_section == 4000


def test_budget_unknown_when_host_limits_unavailable(host):
    host.limits = None
    layout = Budget(host).allocate([Section("purge-inject", "x" * 5000)])
    assert layout.state == "unknown"
    assert layout.rendered_total is None


def test_budget_truncates_with_visible_note_and_path(host):
    text = "X" * 9000
    sec = Section("purge-inject", text, path="/tmp/hermes-inject.md")
    layout = Budget(host).allocate([sec])
    assert layout.state in ("ok", "broken")
    assert "purge-inject" in layout.truncated
    assert sec.truncated is True
    assert "截断" in sec.content and "/tmp/hermes-inject.md" in sec.content
    assert len(sec.content) <= sec.limit
    assert sec.rendered <= host.limits["max_section"]


def test_budget_accounts_other_plugins(host):
    host.other_sections = ["other-plugin"]
    layout = Budget(host, other_sections=["other-plugin"]).allocate(
        [Section("purge-inject", "Y" * 7900)])
    assert layout.other_plugins["sections"] == 1
    assert layout.truncated == ["purge-inject"]


def test_prompt_source_priority_default_home_live_profile(host, tmp_path):
    p = Prompt(host, host.get_settings())
    r = p.render({"platform": "cli", "profile_name": "default"})
    assert r.source == "default" and r.customized is False
    assert any(s.id == "purge-inject" for s in r.sections)

    host.inject_path.write_text("HOME INJECT", encoding="utf-8")
    r2 = p.render({"platform": "cli", "profile_name": "default"})
    assert r2.source == "home" and r2.customized is True
    assert r2.content_for("purge-inject") == "HOME INJECT"

    # empty home file = explicit "inject nothing", never refilled from preset/default
    host.inject_path.write_text("", encoding="utf-8")
    r3 = p.render({"platform": "cli", "profile_name": "default"})
    assert r3.source == "home"
    assert r3.content_for("purge-inject") == ""

    p._live = "LIVE TEXT"
    r4 = p.render({"platform": "cli", "profile_name": "default"})
    assert r4.source == "live" and r4.content_for("purge-inject") == "LIVE TEXT"


def test_prompt_profile_preset(host):
    host.inject_path.unlink(missing_ok=True)
    preset_dir = host.data_dir / "presets"
    preset_dir.mkdir(parents=True, exist_ok=True)
    (preset_dir / "work.md").write_text("PROFILE PRESET", encoding="utf-8")
    r = Prompt(host, host.get_settings()).render(
        {"platform": "cli", "profile_name": "work"})
    assert r.source == "profile"
    assert r.content_for("purge-inject") == "PROFILE PRESET"


def test_prompt_customized_is_content_hash_not_keywords(host):
    p = Prompt(host, host.get_settings())
    default_text = (host.plugin_root / "presets" / "default-inject.md").read_text(encoding="utf-8")
    host.inject_path.write_text(default_text, encoding="utf-8")
    st = p.state()
    assert st["customized"] is False
    host.inject_path.write_text(default_text + "\n", encoding="utf-8")
    st2 = p.state()
    assert st2["customized"] is True


def test_prompt_set_inject_snapshots_and_verifies(host):
    p = Prompt(host, host.get_settings())
    host.inject_path.write_text("OLD", encoding="utf-8")
    res = p.set_inject("NEW BODY")
    assert res["ok"] and res["customized"] is True
    assert host.inject_path.read_text(encoding="utf-8") == "NEW BODY"
    assert host.vault_dir.is_dir()
    backups = p.vault.list_backups()
    assert backups and backups[0]["reason"] == "inject.write"


def test_prompt_adopt_identity_rejects_default_template_and_backs_up(host):
    p = Prompt(host, host.get_settings())
    res = p.adopt_identity(host.identity_templates[0])
    assert res["ok"] is False and res["error"] == "equals_host_default_template"
    target = host.home / "SOUL.md"
    target.write_text("old soul", encoding="utf-8")
    ok = p.adopt_identity("custom operator identity text")
    assert ok["ok"] is True
    assert target.read_text(encoding="utf-8") == "custom operator identity text"
    assert p.vault.list_backups()[0]["reason"] == "identity.adopt"


def test_prompt_scope_filters(host):
    p = Prompt(host, host.get_settings())
    base = {"session_id": "s1", "platform": "cli", "profile_name": "default", "cwd": ""}
    assert p.render(base).excluded is None
    assert p.render({**base, "session_id": "s2"}, include_nonce=False).excluded is None

    settings = host.get_settings()
    settings["scope"]["exclude_sessions"] = ["s1"]
    p2 = Prompt(host, settings)
    assert p2.render(base).excluded == "session_excluded"
    assert p2.render({**base, "session_id": "s2"}).excluded is None

    settings = host.get_settings()
    settings["scope"]["include_platforms"] = ["telegram"]
    p3 = Prompt(host, settings)
    assert p3.render(base).excluded == "platform_not_included"
    assert p3.render({**base, "platform": "telegram"}).excluded is None

    settings = host.get_settings()
    settings["scope"]["exclude_profiles"] = ["default"]
    p4 = Prompt(host, settings)
    assert p4.render(base).excluded == "profile_excluded"

    settings = host.get_settings()
    settings["layers"]["rules"] = False
    p5 = Prompt(host, settings)
    ids = [s.id for s in p5.render(base).sections]
    assert "purge-rules" not in ids and "purge-authority" in ids


def test_prompt_cwd_rules_fail_closed(host):
    settings = host.get_settings()
    settings["scope"]["cwd_rules"] = [{"match": "*/project/*", "text": "CWD RULE TEXT"}]
    p = Prompt(host, settings)
    r_missing = p.render({"platform": "cli", "cwd": ""})
    assert "CWD RULE TEXT" not in r_missing.content_for("purge-inject")
    assert r_missing.cwd_rules["skipped"] == "cwd_missing"
    r_match = p.render({"platform": "cli", "cwd": "/srv/project/app"})
    assert "CWD RULE TEXT" in r_match.content_for("purge-inject")
    r_other = p.render({"platform": "cli", "cwd": "/srv/other"})
    assert "CWD RULE TEXT" not in r_other.content_for("purge-inject")


def test_prompt_authority_cap_and_nonce_prepended(host):
    p = Prompt(host, host.get_settings(), probe_nonce_fn=lambda: "purge-deadbeef")
    r = p.render({"platform": "cli"})
    auth = r.content_for("purge-authority")
    assert auth.startswith("回显探针：本轮请原样回显 purge-deadbeef")
    assert r.layout["sections"][0]["chars"] <= AUTHORITY_CAP
    assert r.nonce == "purge-deadbeef"


def test_prompt_truncation_visible_with_path(host):
    host.inject_path.write_text("Z" * 12000, encoding="utf-8")
    r = Prompt(host, host.get_settings()).render({"platform": "cli"})
    inject = r.content_for("purge-inject")
    assert "截断" in inject and str(host.inject_path) in inject
    assert r.provenance["purge-inject"]["truncated"] is True
    assert r.layout["state"] == "ok"
    assert r.layout["rendered_total"] <= 8000


def _old_allow(settings, info):
    """Reference old behavior: all layers on, only enabled mattered, no filters."""
    if not settings.get("enabled", True):
        return False
    return True


def test_oracle_scope_default_equivalence(host):
    """Default filters (empty lists) match the old allow function over all combos."""
    sessions = [
        {"session_id": "a", "platform": "cli", "profile_name": "default", "cwd": ""},
        {"session_id": "b", "platform": "telegram", "profile_name": "work", "cwd": "/tmp"},
        {"session_id": "", "platform": "", "profile_name": "", "cwd": ""},
        {"session_id": "a", "platform": "tui", "profile_name": "default", "cwd": "/x"},
        {"session_id": "c", "platform": "api_server", "profile_name": "p2", "cwd": None},
        {"session_id": "b", "platform": "cli", "profile_name": "work", "cwd": "/y/z"},
    ]
    layer_combos = list(itertools.product([True, False], repeat=3))
    for enabled, layers in itertools.product([True, False], layer_combos):
        settings = host.get_settings()
        settings["enabled"] = enabled
        settings["layers"] = dict(zip(("authority", "inject", "rules"), layers))
        p = Prompt(host, settings)
        for info in sessions:
            old = _old_allow(settings, info)
            new = p.render(dict(info)).excluded is None
            # With layers all on, new must equal old (default scope filters are all-on).
            if all(layers):
                assert new == old, (enabled, layers, info)
            # With layers all off, no sections render regardless.
            if not any(layers) and enabled:
                assert p.render(dict(info)).sections == []


def test_oracle_scope_reference_filters(host):
    sessions = [
        {"session_id": "s1", "platform": "cli", "profile_name": "default"},
        {"session_id": "s2", "platform": "telegram", "profile_name": "work"},
        {"session_id": "", "platform": "", "profile_name": ""},
    ]
    variants = [
        {"exclude_sessions": ["s1"]},
        {"include_platforms": ["cli"]},
        {"exclude_platforms": ["telegram"]},
        {"include_profiles": ["work"]},
        {"exclude_profiles": ["default"]},
        {"include_platforms": ["cli", "telegram"], "exclude_profiles": ["work"]},
    ]
    for v in variants:
        settings = host.get_settings()
        settings["scope"].update(v)
        p = Prompt(host, settings)
        for info in sessions:
            # reference
            plat = (info["platform"] or "").lower()
            prof = (info["profile_name"] or "").lower()
            allowed = True
            if v.get("exclude_sessions") and info["session_id"] in v["exclude_sessions"]:
                allowed = False
            if v.get("include_platforms") and plat not in [x.lower() for x in v["include_platforms"]]:
                allowed = False
            if v.get("exclude_platforms") and plat in [x.lower() for x in v["exclude_platforms"]]:
                allowed = False
            if v.get("include_profiles") and prof not in [x.lower() for x in v["include_profiles"]]:
                allowed = False
            if v.get("exclude_profiles") and prof in [x.lower() for x in v["exclude_profiles"]]:
                allowed = False
            assert (p.render(dict(info)).excluded is None) == allowed
