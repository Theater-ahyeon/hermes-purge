from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from lib import atomic
from lib import lock as lock_mod
from lib.lock import Lock, LockBusy, inspect_lock_file


def test_atomic_write_roundtrip_and_mode(tmp_path):
    target = tmp_path / "a.txt"
    atomic.write(target, "hello", mode=0o600)
    assert target.read_text(encoding="utf-8") == "hello"
    if os.name != "nt":
        assert atomic.file_mode(target) == 0o600
    atomic.write(target, "world")
    assert target.read_text(encoding="utf-8") == "world"
    if os.name != "nt":
        assert atomic.file_mode(target) == 0o600


def test_atomic_refuses_symlink(tmp_path):
    real = tmp_path / "real.txt"
    real.write_text("x", encoding="utf-8")
    link = tmp_path / "link.txt"
    try:
        link.symlink_to(real)
    except OSError:
        pytest.skip("symlink not permitted on this platform")
    with pytest.raises(atomic.AtomicError):
        atomic.write(link, "y")


def test_atomic_before_rename_guard_aborts(tmp_path):
    target = tmp_path / "a.txt"
    target.write_text("v1", encoding="utf-8")
    with pytest.raises(atomic.ConcurrentModification):
        atomic.write(target, "v2", before_rename=lambda p: (_ for _ in ()).throw(
            atomic.ConcurrentModification("changed")))
    assert target.read_text(encoding="utf-8") == "v1"
    leftovers = [p.name for p in tmp_path.iterdir() if p.name.startswith(".a.txt.tmp")]
    assert leftovers == []


def test_copy_no_replace_content_addressed(tmp_path):
    src = tmp_path / "src.bin"
    src.write_bytes(b"payload")
    dst = tmp_path / "objects" / atomic.sha256_bytes(b"payload")
    assert atomic.copy_no_replace(src, dst) is True
    assert atomic.copy_no_replace(src, dst) is False
    other = tmp_path / "other.bin"
    other.write_bytes(b"different")
    with pytest.raises(atomic.AtomicError):
        atomic.copy_no_replace(other, dst)


def test_remove_tree_no_follow(tmp_path):
    root = tmp_path / "tree"
    (root / "sub").mkdir(parents=True)
    (root / "sub" / "f").write_text("x", encoding="utf-8")
    outside = tmp_path / "outside"
    outside.write_text("keep", encoding="utf-8")
    try:
        (root / "link").symlink_to(outside)
    except OSError:
        pass
    assert atomic.remove_tree_no_follow(root) is True
    assert not root.exists()
    assert outside.read_text(encoding="utf-8") == "keep"


def test_lock_acquire_release_and_conflict(tmp_path):
    lock_dir = tmp_path / "locks"
    l1 = Lock(lock_dir, "maintenance")
    lease = l1.acquire()
    assert lease.check()["held_by_me"] is True
    with pytest.raises(LockBusy):
        Lock(lock_dir, "maintenance").acquire(wait=0.0)
    assert lease.release() is True
    assert lock_dir.joinpath("maintenance.lock").exists() is False
    with Lock(lock_dir, "maintenance") as lease2:
        assert lease2.check()["held_by_me"] is True


def test_lock_dead_pid_is_stale(tmp_path):
    lock_dir = tmp_path / "locks"
    lock_dir.mkdir(parents=True)
    path = lock_dir / "x.lock"
    path.write_text('{"pid": 999999, "created_at": 1000.0, "token": "t"}', encoding="utf-8")
    # Ensure 999999 is not alive in this test environment; pick a definitely dead pid
    dead = 999999
    import sys
    while lock_mod.process_alive(dead):
        dead += 1
    path.write_text('{"pid": %d, "created_at": 1000.0, "token": "t"}' % dead, encoding="utf-8")
    info = inspect_lock_file(path)
    assert info["state"] == "stale"
    lease = Lock(lock_dir, "x").acquire(wait=0.0)
    assert lease.check()["held_by_me"] is True
    lease.release()


def test_lock_pid_reuse_by_start_time_is_stale(tmp_path, monkeypatch):
    lock_dir = tmp_path / "locks"
    lock_dir.mkdir(parents=True)
    path = lock_dir / "x.lock"
    created = time.time()
    path.write_text(
        '{"pid": 4242, "created_at": %f, "process_started_at": 100.0, "token": "t"}' % created,
        encoding="utf-8",
    )
    monkeypatch.setattr(lock_mod, "process_alive", lambda pid: True)
    monkeypatch.setattr(lock_mod, "process_start_time", lambda pid: created + 50.0)
    info = inspect_lock_file(path)
    assert info["state"] == "stale"
    assert "reused" in info["reason"]


def test_lock_live_pid_not_expired_by_age(tmp_path, monkeypatch):
    lock_dir = tmp_path / "locks"
    lock_dir.mkdir(parents=True)
    path = lock_dir / "x.lock"
    old = time.time() - 86400 * 30
    path.write_text(
        '{"pid": 4242, "created_at": %f, "process_started_at": %f, "token": "t"}' % (old, old - 5),
        encoding="utf-8",
    )
    monkeypatch.setattr(lock_mod, "process_alive", lambda pid: True)
    monkeypatch.setattr(lock_mod, "process_start_time", lambda pid: old - 5)
    info = inspect_lock_file(path)
    assert info["state"] == "held"  # no lease TTL: age never makes it stale


def test_lock_unknown_start_time_fails_closed(tmp_path, monkeypatch):
    lock_dir = tmp_path / "locks"
    lock_dir.mkdir(parents=True)
    path = lock_dir / "x.lock"
    path.write_text('{"pid": 4242, "created_at": %f, "token": "t"}' % time.time(), encoding="utf-8")
    monkeypatch.setattr(lock_mod, "process_alive", lambda pid: None)
    assert inspect_lock_file(path)["state"] == "held"
