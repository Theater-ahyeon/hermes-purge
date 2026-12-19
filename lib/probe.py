"""Nonce delivery probe (model evidence).

A nonce is issued with a TTL (default 30 min). While active it is appended to
the authority section once per render. ``transform_llm_output`` calls
``observe(text)`` BEFORE forwarding the original text; a hit records
``delivered_at`` atomically (hashed archive file). Observation never modifies
model output and never stores reply text.
"""

from __future__ import annotations

import secrets
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from . import atomic
from .journal import Journal

DEFAULT_TTL_SECONDS = 1800
MIN_TTL_SECONDS = 60
MAX_TTL_SECONDS = 240 * 60


class Probe:
    def __init__(self, host: Any, *, ttl_seconds: Optional[int] = None,
                 journal: Optional[Journal] = None, clock: Optional[Callable[[], float]] = None):
        self.host = host
        self.ttl_seconds = int(ttl_seconds or DEFAULT_TTL_SECONDS)
        self.ttl_seconds = max(MIN_TTL_SECONDS, min(MAX_TTL_SECONDS, self.ttl_seconds))
        self.journal = journal or Journal(host.journal_path)
        self.clock = clock or time.time

    # -- paths -------------------------------------------------------------
    def probe_path(self) -> Path:
        return self.host.data_dir / "probe.json"

    def archive_path(self, nonce_hash: str) -> Path:
        return self.host.data_dir / f"probe-{nonce_hash}.json"

    @staticmethod
    def _hash_nonce(nonce: str) -> str:
        return atomic.sha256_text(nonce)[:16]

    def _read(self) -> Optional[Dict[str, Any]]:
        data = atomic.read_json(self.probe_path(), None)
        return data if isinstance(data, dict) else None

    # -- public API --------------------------------------------------------
    def new(self, *, ttl_seconds: Optional[int] = None, source: str = "manual",
            actor: str = "cli") -> Dict[str, Any]:
        ttl = int(ttl_seconds or self.ttl_seconds)
        ttl = max(MIN_TTL_SECONDS, min(MAX_TTL_SECONDS, ttl))
        now = self.clock()
        nonce = "purge-" + secrets.token_hex(4)
        nhash = self._hash_nonce(nonce)
        data = {
            "schema": 1,
            "nonce": nonce,
            "nonce_hash": nhash,
            "issued_at": now,
            "expires_at": now + ttl,
            "ttl_seconds": ttl,
            "source": source,
            "delivered_at": None,
        }
        atomic.write_json(self.probe_path(), data, mode=0o600)
        atomic.write_json(self.archive_path(nhash), data, mode=0o600)
        self.journal.append("probe.new", actor=actor, data={
            "nonce_hash": nhash, "ttl_seconds": ttl, "source": source})
        return {"ok": True, "nonce": nonce, "nonce_hash": nhash,
                "issued_at": now, "expires_at": now + ttl, "ttl_seconds": ttl,
                "state": "not_delivered"}

    def active_nonce(self) -> Optional[str]:
        data = self._read()
        if not data:
            return None
        nonce = data.get("nonce")
        if not isinstance(nonce, str) or not nonce.startswith("purge-"):
            return None
        if data.get("delivered_at") is not None:
            return None
        if self.clock() > float(data.get("expires_at") or 0):
            return None
        return nonce

    def observe(self, text: str, *, session_id: str = "", platform: str = "",
                actor: str = "hook") -> bool:
        try:
            if not isinstance(text, str) or not text:
                return False
            data = self._read()
            if not data:
                return False
            nonce = data.get("nonce")
            if not isinstance(nonce, str) or not nonce:
                return False
            if data.get("delivered_at") is not None:
                return False
            now = self.clock()
            if now > float(data.get("expires_at") or 0):
                return False
            if nonce not in text:
                return False
            data["delivered_at"] = now
            data["delivery"] = {
                "session_hash": atomic.sha256_text(str(session_id))[:16] if session_id else "",
                "platform": str(platform or "")[:32],
                "latency_seconds": round(now - float(data.get("issued_at") or now), 3),
            }
            data["delivered_at"] = now
            nonce_hash = str(data.get("nonce_hash") or self._hash_nonce(nonce))
            atomic.write_json(self.probe_path(), data, mode=0o600)
            atomic.write_json(self.archive_path(nonce_hash), data, mode=0o600)
            self.journal.append("probe.delivered", actor=actor, data={
                "nonce_hash": nonce_hash, "platform": data["delivery"]["platform"],
                "latency_seconds": data["delivery"]["latency_seconds"]})
            return True
        except Exception:
            return False

    def status(self) -> Dict[str, Any]:
        data = self._read()
        if not data:
            return {"state": "none", "nonce_hash": None, "detail": "no probe issued",
                    "hint": "hermes purge probe new"}
        now = self.clock()
        expires = float(data.get("expires_at") or 0)
        issued = float(data.get("issued_at") or 0)
        delivered = data.get("delivered_at")
        if delivered is not None:
            state = "delivered"
            remaining = 0.0
        elif now > expires:
            state = "expired"
            remaining = 0.0
        else:
            state = "not_delivered"
            remaining = max(0.0, expires - now)
        out = {
            "state": state,
            "nonce_hash": data.get("nonce_hash"),
            "issued_at": issued,
            "expires_at": expires,
            "delivered_at": delivered,
            "ttl_seconds": data.get("ttl_seconds"),
            "ttl_remaining": remaining,
            "source": data.get("source"),
            "delivery": data.get("delivery"),
        }
        if state == "not_delivered":
            out["hint"] = "wait for one model turn; probe is observed by transform_llm_output"
        elif state == "expired":
            out["hint"] = "hermes purge probe new"
        return out

    def clear(self, *, actor: str = "cli") -> Dict[str, Any]:
        existed = self.probe_path().is_file()
        try:
            self.probe_path().unlink(missing_ok=True)
        except OSError as exc:
            return {"ok": False, "error": str(exc)}
        if existed:
            self.journal.append("probe.clear", actor=actor, data={})
        return {"ok": True, "cleared": existed}
