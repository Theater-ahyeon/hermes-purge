"""Append-only audit journal: ``audit.jsonl`` rotated at 1 MB, keeping 2 files.

Privacy invariant (I11): events carry paths, hashes, counts and rule codes only.
Sensitive keys are dropped before serialization, and token-shaped strings are
redacted. A journal failure never raises into the caller.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import atomic
from .lock import Lock, LockBusy

logger = logging.getLogger("hermes_purge.journal")

MAX_BYTES = 1024 * 1024
KEEP_FILES = 2
MAX_TAIL = 500

_BANNED_EXACT = {
    "content", "text", "body", "prompt", "message", "messages", "command", "cmd",
    "token", "secret", "password", "api_key", "apikey", "authorization", "reply",
    "response", "response_text", "transcript", "raw", "stdin", "stdout", "stderr",
    "arguments", "args", "input", "output", "user_message", "assistant_response",
}
_ALLOW_SUFFIX = ("_hash", "_sha", "_sha256", "_len", "_chars", "_count", "_bytes", "_id", "_ids", "_keys")
_SECRET_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{8,}|Bearer\s+[A-Za-z0-9._-]{8,}|"
    r"(?:token|password|secret|api[_-]?key)\s*[=:]\s*\S+)",
    re.IGNORECASE,
)


def _sanitize(obj: Any, depth: int = 0) -> Any:
    if depth > 6:
        return "[max-depth]"
    if isinstance(obj, dict):
        out: Dict[str, Any] = {}
        for k, v in obj.items():
            key = str(k)
            low = key.lower()
            if low in _BANNED_EXACT and not low.endswith(_ALLOW_SUFFIX):
                continue
            if any(tok in low for tok in ("secret", "token", "password", "authorization")) \
                    and not low.endswith(_ALLOW_SUFFIX):
                continue
            out[key] = _sanitize(v, depth + 1)
        return out
    if isinstance(obj, (list, tuple, set)):
        return [_sanitize(v, depth + 1) for v in list(obj)[:100]]
    if isinstance(obj, str):
        text = obj.replace("\x00", "")
        text = _SECRET_RE.sub("[redacted]", text)
        return text[:200]
    if isinstance(obj, (int, float, bool)) or obj is None:
        return obj
    return str(obj)[:200]


class Journal:
    def __init__(self, path: Path, *, max_bytes: int = MAX_BYTES, keep: int = KEEP_FILES):
        self.path = Path(path)
        self.max_bytes = max(4096, int(max_bytes))
        self.keep = max(1, min(2, int(keep)))
        self._lock_dir = self.path.parent / "locks"
        self._thread_lock = threading.RLock()
        self._warned = False

    def _warn_once(self, exc: Exception) -> None:
        if not self._warned:
            self._warned = True
            logger.warning("hermes-purge journal disabled after write failure: %s", exc)

    def append(self, event: str, *, actor: str = "cli", data: Optional[Dict[str, Any]] = None,
               ts: Optional[float] = None) -> bool:
        record = {
            "ts": float(ts if ts is not None else time.time()),
            "event": str(event)[:80],
            "actor": str(actor)[:32],
            "data": _sanitize(data if isinstance(data, dict) else {}),
        }
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        with self._thread_lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    st = self.path.lstat()
                except FileNotFoundError:
                    st = None
                if st is not None:
                    import stat as _stat
                    if _stat.S_ISLNK(st.st_mode):
                        raise OSError("refusing to append through symlink")
                    if not _stat.S_ISREG(st.st_mode):
                        raise OSError("journal path is not a regular file")
                lease = None
                try:
                    lease = Lock(self._lock_dir, "journal").acquire(wait=0.5)
                except LockBusy:
                    lease = None
                try:
                    self._maybe_rotate(len(line.encode("utf-8")))
                    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND
                    if hasattr(os, "O_BINARY"):
                        flags |= os.O_BINARY
                    fd = os.open(str(self.path), flags, 0o600)
                    try:
                        os.write(fd, line.encode("utf-8"))
                        os.fsync(fd)
                    finally:
                        os.close(fd)
                    try:
                        os.chmod(self.path, 0o600)
                    except OSError:
                        pass
                finally:
                    if lease is not None:
                        lease.release()
                return True
            except Exception as exc:
                self._warn_once(exc)
                return False

    def _maybe_rotate(self, incoming: int) -> None:
        try:
            size = self.path.stat().st_size
        except OSError:
            return
        if size + incoming <= self.max_bytes:
            return
        backup = self.path.with_name(self.path.name + ".1")
        try:
            if backup.exists():
                if backup.is_dir():
                    return
                backup.unlink()
            os.replace(self.path, backup)
            try:
                os.chmod(backup, 0o600)
            except OSError:
                pass
        except OSError:
            pass

    def _read_lines(self) -> List[str]:
        files: List[Path] = []
        backup = self.path.with_name(self.path.name + ".1")
        if backup.is_file() and not backup.is_symlink():
            files.append(backup)
        if self.path.is_file() and not self.path.is_symlink():
            files.append(self.path)
        lines: List[str] = []
        for f in files:
            try:
                lines.extend(f.read_text(encoding="utf-8", errors="replace").splitlines())
            except OSError:
                continue
        return lines

    def tail(self, limit: int = 50) -> List[Dict[str, Any]]:
        limit = max(0, min(int(limit), MAX_TAIL))
        events: List[Dict[str, Any]] = []
        for line in self._read_lines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue  # half-written line
            if isinstance(rec, dict):
                events.append(rec)
        return events[-limit:] if limit else []

    def inspect(self) -> Dict[str, Any]:
        info: Dict[str, Any] = {
            "ok": True, "path": str(self.path), "exists": self.path.exists(),
            "rotated": self.path.with_name(self.path.name + ".1").exists(),
            "size": 0, "events": 0, "malformed": 0, "error": None,
        }
        try:
            if self.path.is_symlink():
                return {**info, "ok": False, "error": "audit path is a symlink"}
            if self.path.exists() and not self.path.is_file():
                return {**info, "ok": False, "error": "audit path is not a regular file"}
            if self.path.exists():
                info["size"] = self.path.stat().st_size
            lines = self._read_lines()
            for line in lines:
                if not line.strip():
                    continue
                try:
                    json.loads(line)
                    info["events"] += 1
                except ValueError:
                    info["malformed"] += 1
        except OSError as exc:
            return {**info, "ok": False, "error": str(exc)}
        return info

    @staticmethod
    def event_has_sensitive_text(event: Dict[str, Any]) -> bool:
        blob = json.dumps(event, ensure_ascii=False).lower()
        return any(tok in blob for tok in ("sk-", "ghp_", "bearer ", "password"))
