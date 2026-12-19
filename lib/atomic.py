"""Atomic filesystem primitives.

Contract:
- ``write``: same-directory O_EXCL temp -> write -> fsync -> chmod -> optional
  ``before_rename(path)`` guard -> ``os.replace`` (Windows busy retry).
- Never dereference a symlink target; refuse to replace a symlink.
- ``copy_no_replace``: content-addressed object store write, never overwrites
  a different payload at the same destination.
- ``remove_tree_no_follow``: recursive delete that does not follow symlinks.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional, Union

_RETRY_ATTEMPTS = 12
_RETRY_DELAY = 0.05


class AtomicError(OSError):
    """Base error for atomic filesystem operations."""


class ConcurrentModification(AtomicError):
    """Raised by a ``before_rename`` guard when the target changed mid-write."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_file(path: Union[str, Path]) -> Optional[str]:
    """Hash a regular file; None when missing/unreadable (never follows a symlink)."""
    p = Path(path)
    try:
        if p.is_symlink() or not p.is_file():
            return None
        h = hashlib.sha256()
        with p.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def file_mode(path: Union[str, Path], default: int = 0o644) -> int:
    try:
        return stat.S_IMODE(Path(path).stat().st_mode)
    except OSError:
        return default


def read_bytes(path: Union[str, Path], *, max_bytes: Optional[int] = None) -> Optional[bytes]:
    try:
        p = Path(path)
        if p.is_symlink() or not p.is_file():
            return None
        if max_bytes is not None and p.stat().st_size > max_bytes:
            return None
        return p.read_bytes()
    except OSError:
        return None


def read_text(path: Union[str, Path], *, max_bytes: Optional[int] = None) -> Optional[str]:
    data = read_bytes(path, max_bytes=max_bytes)
    if data is None:
        return None
    return data.decode("utf-8", errors="replace")


def read_json(path: Union[str, Path], default: Any = None) -> Any:
    data = read_bytes(path)
    if data is None:
        return default
    try:
        return json.loads(data.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return default


def _fsync_dir(path: Path) -> None:
    try:
        if os.name == "nt":
            return
        fd = os.open(str(path), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def _replace_with_retry(src: Path, dst: Path) -> None:
    last: Optional[OSError] = None
    for attempt in range(_RETRY_ATTEMPTS):
        try:
            os.replace(src, dst)
            return
        except PermissionError as exc:  # Windows: reader holds dst open
            last = exc
            time.sleep(_RETRY_DELAY * (attempt + 1))
        except OSError as exc:
            # WinError 5 / 32 surfaced as PermissionError usually; retry a few others too.
            if getattr(exc, "winerror", None) in (5, 32, 33):
                last = exc
                time.sleep(_RETRY_DELAY * (attempt + 1))
                continue
            raise
    if last is not None:
        raise last


def write(
    path: Union[str, Path],
    data: Union[str, bytes],
    *,
    mode: Optional[int] = None,
    before_rename: Optional[Callable[[Path], None]] = None,
) -> Path:
    """Atomically replace/ create *path*.

    ``before_rename`` runs after the bytes are durable but before the replace;
    raising aborts the write and removes the temp file. It receives the target
    path so callers can assert the target still has the expected hash.
    """
    target = Path(path)
    if target.is_symlink():
        raise AtomicError(f"refusing to write through symlink: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
    desired_mode = mode if mode is not None else (
        file_mode(target) if target.exists() else 0o644)
    tmp = target.parent / f".{target.name}.tmp-{os.getpid()}-{uuid.uuid4().hex[:12]}"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    fd = os.open(str(tmp), flags, 0o600)
    try:
        with os.fdopen(fd, "wb", closefd=True) as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.chmod(tmp, desired_mode)
        except OSError:
            pass
        if before_rename is not None:
            before_rename(target)
        _replace_with_retry(tmp, target)
        _fsync_dir(target.parent)
    except BaseException:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise
    return target


def write_json(path: Union[str, Path], obj: Any, *, mode: Optional[int] = None,
               before_rename: Optional[Callable[[Path], None]] = None) -> Path:
    text = json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    return write(path, text, mode=mode if mode is not None else 0o600,
                 before_rename=before_rename)


def copy_no_replace(src: Union[str, Path], dst: Union[str, Path]) -> bool:
    """Copy *src* to content-addressed *dst* without replacing a different blob.

    Returns True when bytes were written, False when an identical destination
    already existed. Raises AtomicError on a conflicting existing payload.
    """
    source = Path(src)
    target = Path(dst)
    data = source.read_bytes()
    digest = sha256_bytes(data)
    if target.exists():
        if target.is_symlink() or target.is_dir():
            raise AtomicError(f"object path is not a regular file: {target}")
        if sha256_file(target) == digest:
            return False
        raise AtomicError(f"object hash collision/conflict at {target}")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.parent / f".{target.name}.tmp-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_BINARY"):
        flags |= os.O_BINARY
    fd = os.open(str(tmp), flags, 0o600)
    try:
        with os.fdopen(fd, "wb", closefd=True) as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        try:
            os.link(tmp, target)  # no-replace create where supported
        except FileExistsError:
            if sha256_file(target) != digest:
                raise AtomicError(f"object conflict at {target}")
            return False
        except OSError:
            # Filesystems without hard links: O_EXCL create + write.
            try:
                fd2 = os.open(str(target), flags, 0o600)
            except FileExistsError:
                if sha256_file(target) != digest:
                    raise AtomicError(f"object conflict at {target}")
                return False
            with os.fdopen(fd2, "wb", closefd=True) as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
        return True
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def remove_tree_no_follow(path: Union[str, Path]) -> bool:
    """Delete *path* recursively without following symlinks. Returns True if removed."""
    p = Path(path)
    try:
        if p.is_symlink():
            p.unlink()
            return True
        if not p.exists():
            return False
        if p.is_file():
            p.unlink()
            return True
        with os.scandir(p) as it:
            entries = list(it)
        for entry in entries:
            child = Path(entry.path)
            if entry.is_symlink():
                child.unlink()
            elif entry.is_dir(follow_symlinks=False):
                remove_tree_no_follow(child)
            else:
                child.unlink()
        p.rmdir()
        return True
    except OSError:
        return False


def copy_file_atomic(src: Union[str, Path], dst: Union[str, Path], *,
                     mode: Optional[int] = None,
                     before_rename: Optional[Callable[[Path], None]] = None) -> Path:
    data = Path(src).read_bytes()
    return write(dst, data, mode=mode, before_rename=before_rename)
