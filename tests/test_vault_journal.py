from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from lib import atomic
from lib.journal import Journal
from lib.vault import Vault


def test_vault_snapshot_verify_restore_byte_equal(tmp_path):
    src = tmp_path / "file.txt"
    src.write_bytes(b"original bytes\n\x00\xff")
    vault = Vault(tmp_path / "vault")
    snap = vault.snapshot("test", [{"rel": "file.txt", "path": src}])
    assert snap["ok"] is True
    original = atomic.sha256_file(src)
    manifest = vault.manifest(snap["id"])
    assert manifest["schema"] == 2 and manifest["complete"] is True
    assert manifest["files"][0]["sha256"] == original
    # mutate after snapshot
    src.write_bytes(b"changed")
    assert vault.verify(snap["id"])["ok"] is True
    restored = vault.restore(snap["id"], expect_hashes={"file.txt": atomic.sha256_file(src)})
    assert restored["ok"] is True
    assert atomic.sha256_file(src) == original


def test_vault_restore_concurrent_modification_keeps_scene(tmp_path):
    src = tmp_path / "file.txt"
    src.write_bytes(b"v1")
    vault = Vault(tmp_path / "vault")
    snap = vault.snapshot("test", [{"rel": "file.txt", "path": src}])
    src.write_bytes(b"v2")
    res = vault.restore(snap["id"], expect_hashes={"file.txt": "0" * 64})
    assert res["ok"] is False
    assert any("concurrent_modification" in e for e in res["errors"])
    assert src.read_bytes() == b"v2"


def test_vault_missing_object_is_broken(tmp_path):
    src = tmp_path / "file.txt"
    src.write_bytes(b"v1")
    vault = Vault(tmp_path / "vault")
    snap = vault.snapshot("test", [{"rel": "file.txt", "path": src}])
    objdir = tmp_path / "vault" / snap["id"] / "objects"
    for f in objdir.iterdir():
        f.unlink()
    v = vault.verify(snap["id"])
    assert v["ok"] is False and v["state"] == "broken" and v["missing"]


def test_vault_snapshot_missing_file_records_absent_and_restore_removes_created(tmp_path):
    target = tmp_path / "new.yaml"
    vault = Vault(tmp_path / "vault")
    snap = vault.snapshot("config.create", [{"rel": "config.yaml", "path": target}])
    assert snap["ok"] is True
    assert snap["manifest"]["files"][0]["existed"] is False
    target.write_text("created", encoding="utf-8")
    res = vault.restore(snap["id"], expect_hashes={"config.yaml": atomic.sha256_file(target)})
    assert res["ok"] is True
    assert not target.exists()


def test_vault_prune_and_usage(tmp_path):
    src = tmp_path / "f.txt"
    src.write_text("x", encoding="utf-8")
    vault = Vault(tmp_path / "vault")
    ids = []
    for i in range(4):
        s = vault.snapshot("s", [{"rel": f"f{i}.txt", "path": src}], ts=1000 + i)
        ids.append(s["id"])
    u = vault.usage()
    assert u["backups"] == 4
    out = vault.prune(keep_last=2)
    assert out["ok"] is True
    assert len(out["removed"]) == 2
    assert vault.usage()["backups"] == 2


def test_vault_refuses_symlink_snapshot(tmp_path):
    real = tmp_path / "real.txt"
    real.write_text("x", encoding="utf-8")
    link = tmp_path / "link.txt"
    try:
        link.symlink_to(real)
    except OSError:
        pytest.skip("symlink not permitted")
    vault = Vault(tmp_path / "vault")
    res = vault.snapshot("test", [{"rel": "link.txt", "path": link}])
    assert res["ok"] is False


def test_journal_redaction_and_tail(tmp_path):
    j = Journal(tmp_path / "audit.jsonl")
    assert j.append("patch.apply", data={
        "ids": ["p1"], "content": "SECRET BODY", "command": "rm -rf /",
        "token": "sk-abcdef1234567890", "nested": {"reply": "text", "ok": True},
        "command_hash": "abc", "note": "Bearer abcdef123456",
    }) is True
    events = j.tail(10)
    assert len(events) == 1
    data = events[0]["data"]
    assert data["ids"] == ["p1"]
    assert "SECRET BODY" not in json.dumps(events)
    assert "rm -rf /" not in json.dumps(events)
    assert "sk-abcdef1234567890" not in json.dumps(events)
    assert "command" not in data and "content" not in data
    assert data["command_hash"] == "abc"
    assert "abcdef123456" not in json.dumps(events)


def test_journal_rotation_keeps_two_files(tmp_path):
    j = Journal(tmp_path / "audit.jsonl", max_bytes=4096, keep=2)
    for i in range(200):
        j.append("e", data={"i": i, "pad": "x" * 50})
    assert (tmp_path / "audit.jsonl").is_file()
    assert (tmp_path / "audit.jsonl.1").is_file()
    assert not (tmp_path / "audit.jsonl.2").exists()
    assert (tmp_path / "audit.jsonl").stat().st_size <= 4096 + 200
    info = j.inspect()
    assert info["ok"] and info["events"] > 0 and info["rotated"] is True


def test_journal_symlink_refused(tmp_path):
    real = tmp_path / "real.jsonl"
    real.write_text("", encoding="utf-8")
    link = tmp_path / "audit.jsonl"
    try:
        link.symlink_to(real)
    except OSError:
        pytest.skip("symlink not permitted")
    j = Journal(link)
    assert j.append("x") is False
    assert real.read_text(encoding="utf-8") == ""


def test_journal_half_line_skipped(tmp_path):
    p = tmp_path / "audit.jsonl"
    p.write_text('{"ts":1,"event":"a"}\n{"ts":2,"event":"half', encoding="utf-8")
    j = Journal(p)
    events = j.tail(10)
    assert len(events) == 1 and events[0]["event"] == "a"
    assert j.inspect()["malformed"] == 1
