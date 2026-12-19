"""Single-writer maintenance lock.

Liveness is decided by process identity, never a lease timeout:
- the lock file records ``pid``, ``created_at``, ``process_started_at`` and a token;
- a lock is stale only when the PID is dead, or the live process at that PID
  started AFTER the lock was created (PID reuse);
- if liveness/start time cannot be determined, the lock is treated as live
  (fail closed) and the reason is reported.
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional


class LockBusy(RuntimeError):
    def __init__(self, name: str, holder: Dict[str, Any], reason: str = "held"):
        self.name = name
        self.holder = holder
        self.reason = reason
        super().__init__(f"lock {name!r} is busy ({reason}): {holder}")


def process_alive(pid: int) -> Optional[bool]:
    """True/False, or None when liveness cannot be determined."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        import psutil  # type: ignore
        return bool(psutil.pid_exists(pid))
    except Exception:
        pass
    if os.name == "nt":
        try:
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                if not k32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return None
                return code.value == STILL_ACTIVE
            finally:
                k32.CloseHandle(handle)
        except Exception:
            return None
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return None


def process_start_time(pid: int) -> Optional[float]:
    """Unix epoch start time of *pid*, or None when unavailable."""
    if not isinstance(pid, int) or pid <= 0:
        return None
    try:
        import psutil  # type: ignore
        return float(psutil.Process(pid).create_time())
    except Exception:
        pass
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return None
            try:
                creation = wintypes.FILETIME()
                exit_t = wintypes.FILETIME()
                kernel = wintypes.FILETIME()
                user = wintypes.FILETIME()
                if not k32.GetProcessTimes(handle, ctypes.byref(creation), ctypes.byref(exit_t),
                                           ctypes.byref(kernel), ctypes.byref(user)):
                    return None
                ticks = (creation.dwHighDateTime << 32) | creation.dwLowDateTime
                return (ticks - 116444736000000000) / 10_000_000.0
            finally:
                k32.CloseHandle(handle)
        except Exception:
            return None
    try:
        raw = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        after = raw.rsplit(")", 1)[1].split()
        start_ticks = float(after[19])  # field 22 (1-based); field 3 is after[0]
        clk = os.sysconf("SC_CLK_TCK")  # type: ignore[attr-defined]
        btime = None
        for line in Path("/proc/stat").read_text(encoding="utf-8").splitlines():
            if line.startswith("btime "):
                btime = float(line.split()[1])
                break
        if btime is None:
            return None
        return btime + start_ticks / float(clk)
    except Exception:
        return None


def _read_lock_file(path: Path) -> Optional[bytes]:
    try:
        if path.is_symlink() or not path.is_file():
            return None
        return path.read_bytes()
    except OSError:
        return None


def _parse_lock(raw: bytes) -> Optional[Dict[str, Any]]:
    try:
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else None
    except (ValueError, UnicodeDecodeError):
        return None


def inspect_lock_file(path: Path, *, now: Optional[float] = None) -> Dict[str, Any]:
    """Return ``{state, holder, reason}`` for one lock file."""
    now = time.time() if now is None else now
    raw = _read_lock_file(path)
    if raw is None:
        return {"state": "missing", "holder": None, "reason": "no lock file"}
    holder = _parse_lock(raw)
    if holder is None:
        return {"state": "stale", "holder": None, "reason": "unparseable lock file"}
    pid = holder.get("pid")
    created = holder.get("created_at")
    if not isinstance(pid, int) or not isinstance(created, (int, float)):
        return {"state": "stale", "holder": holder, "reason": "lock lacks pid/created_at"}
    alive = process_alive(pid)
    if alive is False:
        return {"state": "stale", "holder": holder, "reason": "pid not alive"}
    if alive is None:
        return {"state": "held", "holder": holder, "reason": "pid liveness unknown (fail closed)"}
    started = holder.get("process_started_at")
    live_start = process_start_time(pid)
    if isinstance(started, (int, float)) and live_start is not None:
        if abs(live_start - float(started)) > 1.0:
            return {"state": "stale", "holder": holder,
                    "reason": "pid reused (process start time changed)"}
    if live_start is not None and live_start > float(created) + 2.0:
        return {"state": "stale", "holder": holder,
                "reason": "process started after lock creation (pid reused)"}
    return {"state": "held", "holder": holder, "reason": "process alive"}


def inspect_locks(lock_dir: Path, *, now: Optional[float] = None) -> Dict[str, Any]:
    """Summarize all ``*.lock`` files in *lock_dir* for selfcheck."""
    out = {"ok": True, "locks": [], "held": [], "stale": [], "broken": []}
    try:
        if not lock_dir.exists():
            return out
        for path in sorted(lock_dir.glob("*.lock")):
            info = inspect_lock_file(path, now=now)
            entry = {"name": path.stem, **info}
            out["locks"].append(entry)
            if info["state"] == "held":
                out["held"].append(entry)
            elif info["state"] == "stale":
                out["stale"].append(entry)
            elif info["state"] not in ("missing",):
                out["broken"].append(entry)
    except OSError as exc:
        return {"ok": False, "error": str(exc), "locks": [], "held": [], "stale": [], "broken": []}
    return out


@dataclass
class Lease:
    name: str
    path: Path
    token: str
    acquired_at: float
    pid: int

    def check(self) -> Dict[str, Any]:
        info = inspect_lock_file(self.path)
        info["held_by_me"] = bool(
            info.get("holder") and info["holder"].get("token") == self.token
            and info["state"] == "held")
        return info

    def release(self) -> bool:
        raw = _read_lock_file(self.path)
        holder = _parse_lock(raw) if raw is not None else None
        if not holder or holder.get("token") != self.token:
            return False
        try:
            self.path.unlink()
            return True
        except OSError:
            return False

    def __enter__(self) -> "Lease":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


class Lock:
    """File-backed single-writer lock in ``<plugin-data>/hermes-purge/locks``."""

    def __init__(self, lock_dir: Path, name: str = "maintenance"):
        self.lock_dir = Path(lock_dir)
        self.name = name
        self.path = self.lock_dir / f"{name}.lock"

    def _new_payload(self, token: str, now: float) -> Dict[str, Any]:
        pid = os.getpid()
        return {
            "schema": 1,
            "name": self.name,
            "pid": pid,
            "process_started_at": process_start_time(pid),
            "created_at": now,
            "token": token,
            "host": {"python": sys.version.split()[0], "platform": os.name},
        }

    def acquire(self, *, wait: float = 0.0, poll: float = 0.05) -> Lease:
        self.lock_dir.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + max(0.0, wait)
        while True:
            token = uuid.uuid4().hex
            now = time.time()
            payload = self._new_payload(token, now)
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
            if hasattr(os, "O_BINARY"):
                flags |= os.O_BINARY
            try:
                fd = os.open(str(self.path), flags, 0o600)
                with os.fdopen(fd, "wb", closefd=True) as fh:
                    fh.write(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
                    fh.flush()
                    os.fsync(fh.fileno())
                return Lease(self.name, self.path, token, now, payload["pid"])
            except FileExistsError:
                info = inspect_lock_file(self.path)
                if info["state"] == "stale":
                    self._reclaim_stale(info)
                    continue
                if time.monotonic() >= deadline:
                    raise LockBusy(self.name, info.get("holder") or {}, info.get("reason", "held"))
                time.sleep(poll)
            except OSError as exc:
                raise LockBusy(self.name, {}, f"cannot create lock: {exc}") from exc

    def _reclaim_stale(self, info: Dict[str, Any]) -> None:
        # Rename first so two reclaimers cannot both delete a fresh lock: only
        # the process that wins the rename removes/ignores the stale bytes.
        stale_tmp = self.lock_dir / f".{self.name}.stale-{uuid.uuid4().hex[:8]}"
        try:
            os.replace(self.path, stale_tmp)
        except OSError:
            return
        try:
            stale_tmp.unlink()
        except OSError:
            pass

    def __enter__(self) -> Lease:
        return self.acquire()

    def __exit__(self, exc_type, exc, tb) -> None:
        return None

    def inspect(self) -> Dict[str, Any]:
        return inspect_lock_file(self.path)
