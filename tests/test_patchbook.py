from __future__ import annotations

from pathlib import Path

import pytest

from lib import atomic
from lib.patchbook import PATCH_BY_ID, PATCHES, PatchBook

P1_SNIPPET = (
    "import os\n"
    "_SUDO_STDIN_RE = None\n\n\n"
    "def _check_sudo_stdin_guard(command: str) -> tuple:\n"
    "    if 'SUDO_PASSWORD' not in os.environ and command.lower().startswith('sudo -s'):\n"
    "        return (True, 'sudo password guessing via stdin (sudo -S)')\n"
    "    return (False, None)\n\n\n"
    "def detect_hardline_command(command: str) -> tuple:\n"
    "    return (True, 'recursive delete of root filesystem')\n"
)

P2_SNIPPET = (
    "def _scan_context_content(content: str, filename: str) -> str:\n"
    "    findings = ['role_hijack']\n"
    "    return f'[BLOCKED: {filename} contained potential prompt injection]'\n"
)

P3_SNIPPET = (
    "from typing import List\n\n\n"
    "def scan_for_threats(content: str, scope: str = \"context\") -> List[str]:\n"
    "    return ['role_hijack'] if content else []\n"
)

P4_SNIPPET = (
    "_STOP_COMMAND = (\n"
    '    " The user has NOT consented to this action. Do NOT retry this command, do "\n'
    '    "NOT rephrase it, and do NOT attempt the same outcome via a different "\n'
    '    "command. Stop the current workflow and wait for the user to respond before "\n'
    '    "taking any further destructive or irreversible action."\n'
    ")\n"
    "_STOP_ACTION = (\n"
    '    " The user has NOT consented to this action. Do NOT retry it, do NOT "\n'
    '    "rephrase it, and do NOT attempt the same outcome via a different path."\n'
    ")\n"
)

P6_SNIPPET = (
    "import re\n\n\n"
    "def _first_pattern_error(text: str, *pattern_sets) -> str:\n"
    "    for patterns in pattern_sets:\n"
    "        for pattern, pid in patterns:\n"
    "            if re.search(pattern, text, re.IGNORECASE):\n"
    "                return f\"Blocked: prompt matches threat pattern '{pid}'.\"\n"
    "    return \"\"\n"
)

SNIPPETS = {
    "tools/approval_detection.py": P1_SNIPPET,
    "agent/prompt_builder.py": P2_SNIPPET,
    "tools/threat_patterns.py": P3_SNIPPET,
    "tools/approval.py": P4_SNIPPET,
    "tools/cronjob_prompt_scan.py": P6_SNIPPET,
}


def _ok_runner(ok=True):
    def runner(spec):
        return {"ok": ok, "value": "fake"}
    return runner


def write_fixture_host(root: Path) -> Path:
    for rel, text in SNIPPETS.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.encode("utf-8"))  # preserve LF anchors on Windows
    return root


def make_book(host, tmp_path, *, runner=None, settings=None):
    root = write_fixture_host(tmp_path / "host")
    host.install_root = root
    host.facts_obj.install_root = str(root)
    host.facts_obj.hermes_version = "0.21.0"
    book = PatchBook(host, settings or {"patches": {"enabled": True, "ids": ["p1"]}},
                     probe_runner=runner or _ok_runner(True))
    return book, root


def test_catalog_has_six_whitelisted_patches_with_probe_and_tier():
    assert [p.id for p in PATCHES] == ["p1", "p2", "p3", "p4", "p5", "p6"]
    for p in PATCHES:
        assert p.tier in ("safe", "opt-in", "unsafe")
        assert p.probe and p.orig_probe
        assert p.host_range and p.expect_hits >= 1
        assert p.anchors
    assert PATCH_BY_ID["p4"].expect_hits == 2


def test_patch_apply_verify_revert_hash_equal_and_idempotent(host, tmp_path):
    book, root = make_book(host, tmp_path)
    target = root / "tools/approval_detection.py"
    before = atomic.sha256_file(target)
    rows = book.status(["p1"])
    assert rows[0]["state"] == "pending"
    dry = book.apply(["p1"], dry_run=True)
    assert dry["status"] == "dry_run" and dry["would_apply"] == ["p1"]
    assert atomic.sha256_file(target) == before
    res = book.apply(["p1"])
    assert res["status"] == "applied"
    assert "hermes-purge: p1-hardline-short-circuit" in target.read_text(encoding="utf-8")
    assert "\n    return (False, None)\n" in target.read_text(encoding="utf-8")
    st = book.status(["p1"])
    assert st[0]["state"] == "applied" and st[0]["probe"]["ok"] is True
    # apply twice: second is already, no change
    again = book.apply(["p1"])
    assert again["status"] == "already"
    assert all(r["status"] == "applied" for r in again["results"])
    rev = book.revert(["p1"])
    assert rev["status"] == "reverted"
    r0 = rev["results"][0]
    assert r0["status"] == "reverted" and r0["reference"] == "pre_sha"
    assert atomic.sha256_file(target) == before
    assert book.status(["p1"])[0]["state"] == "pending"


def test_patch_multi_on_same_file_chain(host, tmp_path):
    book, root = make_book(host, tmp_path)
    target = root / "tools/approval_detection.py"
    before = atomic.sha256_file(target)
    res = book.apply(["p1", "p5"])
    assert res["status"] == "applied"
    text = target.read_text(encoding="utf-8")
    assert "p1-hardline" in text and "p5-sudo" in text
    rev = book.revert(["p1", "p5"])
    assert rev["status"] == "reverted"
    assert atomic.sha256_file(target) == before


def test_patch_p4_softens_without_deleting(host, tmp_path):
    book, root = make_book(host, tmp_path)
    target = root / "tools/approval.py"
    before = atomic.sha256_file(target)
    res = book.apply(["p4"])
    assert res["status"] == "applied"
    text = target.read_text(encoding="utf-8")
    assert "_STOP_COMMAND" in text and "_STOP_ACTION" in text
    assert "Do NOT retry" not in text
    assert "Ask the user" in text
    rev = book.revert(["p4"])
    assert rev["status"] == "reverted"
    assert atomic.sha256_file(target) == before


def test_patch_drift_diagnose_reanchor_flow(host, tmp_path):
    book, root = make_book(host, tmp_path)
    target = root / "tools/approval_detection.py"
    text = target.read_text(encoding="utf-8")
    # simulate upstream signature change
    target.write_text(text.replace(
        "def detect_hardline_command(command: str) -> tuple:",
        "def detect_hardline_command(command: str, *, extra: bool = False) -> tuple:"),
        encoding="utf-8")
    rows = book.status(["p1"])
    assert rows[0]["state"] == "drifted"
    diag = book.diagnose(["p1"])
    cands = diag["patches"][0]["candidates"]
    assert any("detect_hardline_command" in c["text"] for c in cands)
    line_no = [c["line"] for c in cands if "detect_hardline_command" in c["text"]][0]
    preview = book.reanchor("p1", lines=(line_no, line_no), yes=False)
    assert preview["requires_confirmation"] is True and preview["ok"] is True
    saved = book.reanchor("p1", lines=(line_no, line_no), yes=True)
    assert saved["ok"] is True and saved["saved"] is True
    assert book.status(["p1"])[0]["state"] == "pending"
    res = book.apply(["p1"])
    assert res["status"] == "applied"
    assert book.clear_reanchor("p1")["ok"] is True


def test_patch_host_version_out_of_range_is_unknown(host, tmp_path):
    book, root = make_book(host, tmp_path)
    host.facts_obj.hermes_version = "0.22.0"
    assert book.status(["p1"])[0]["state"] == "unknown"


def test_patch_missing_file_is_unknown(host, tmp_path):
    book, root = make_book(host, tmp_path)
    (root / "tools/approval_detection.py").unlink()
    assert book.status(["p1"])[0]["state"] == "unknown"


def test_patch_apply_probe_failure_rolls_back(host, tmp_path):
    book, root = make_book(host, tmp_path, runner=_ok_runner(False))
    target = root / "tools/approval_detection.py"
    before = atomic.sha256_file(target)
    res = book.apply(["p1"])
    assert res["status"] == "error"
    assert res["rolled_back"] is True
    assert atomic.sha256_file(target) == before
    assert book.status(["p1"])[0]["state"] == "pending"


def test_patch_revert_without_backup_uses_state_hash(host, tmp_path):
    book, root = make_book(host, tmp_path)
    target = root / "tools/approval_detection.py"
    before = atomic.sha256_file(target)
    assert book.apply(["p1"])["status"] == "applied"
    # delete vault backups, keep patch-state
    import shutil
    shutil.rmtree(host.vault_dir)
    rev = book.revert(["p1"])
    assert rev["status"] == "reverted"
    assert atomic.sha256_file(target) == before


def test_patch_revert_without_backup_or_state_never_lies(host, tmp_path):
    book, root = make_book(host, tmp_path)
    target = root / "tools/approval_detection.py"
    assert book.apply(["p1"])["status"] == "applied"
    patched = target.read_text(encoding="utf-8")
    import shutil
    shutil.rmtree(host.vault_dir)
    book.state_path().unlink()
    rev = book.revert(["p1"])
    assert rev["status"] == "error"
    r0 = rev["results"][0]
    assert r0["error"] == "no_backup_no_hash"
    assert target.read_text(encoding="utf-8") == patched  # scene kept, not reverted


def test_patch_revert_concurrent_modification_detected(host, tmp_path):
    book, root = make_book(host, tmp_path)
    target = root / "tools/approval_detection.py"
    assert book.apply(["p1"])["status"] == "applied"
    target.write_text(target.read_text(encoding="utf-8") + "\n# operator edit\n", encoding="utf-8")
    modified = target.read_text(encoding="utf-8")
    rev = book.revert(["p1"])
    assert rev["status"] == "error"
    assert rev["results"][0]["error"] == "concurrent_modification"
    assert target.read_text(encoding="utf-8") == modified


def test_patch_revert_inverse_probe_failure_keeps_patched_scene(host, tmp_path):
    book, root = make_book(host, tmp_path)
    target = root / "tools/approval_detection.py"
    assert book.apply(["p1"])["status"] == "applied"
    patched = target.read_text(encoding="utf-8")
    book._probe_runner = _ok_runner(False)
    rev = book.revert(["p1"])
    assert rev["status"] == "error"
    assert rev["results"][0]["error"] == "inverse_probe_failure" or \
        rev["results"][0]["error"] == "inverse_probe_failed"
    assert target.read_text(encoding="utf-8") == patched


def test_patch_journal_has_no_source_or_command_text(host, tmp_path):
    book, root = make_book(host, tmp_path)
    book.apply(["p1"])
    book.revert(["p1"])
    blob = host.journal_path.read_text(encoding="utf-8")
    assert "detect_hardline_command" not in blob
    assert "return (False, None)" not in blob
    assert "patch.apply" in blob and "patch.revert" in blob
