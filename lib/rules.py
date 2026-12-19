"""Rules — workspace instruction files with owned containers and transactions.

Containers: ``<!-- hermes-purge:begin id=<id> sha=<hash> -->`` ...
``<!-- hermes-purge:end id=<id> -->``. Only the plugin's own container is ever
modified; text outside it is preserved byte-for-byte (a separator newline added
at activation is removed on reset when still present). SOUL.md is never a
target. ``reset`` never deletes a user-created file; ``delete`` on the active
rule deactivates first.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import atomic
from .journal import Journal
from .lock import Lock, LockBusy
from .vault import Vault

RULE_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
RULE_TARGETS = ("AGENTS.md", "CLAUDE.md")
MAX_RULE_BYTES = 256 * 1024
MAX_NAME_LENGTH = 64

_CONTAINER_RE = re.compile(
    r"<!-- hermes-purge:begin id=(?P<id>[A-Za-z0-9][A-Za-z0-9._-]{0,63}) sha=(?P<sha>[0-9a-f]{8,64}) -->\n"
    r"(?P<body>.*?)\n"
    r"<!-- hermes-purge:end id=(?P=id) -->\n?",
    re.DOTALL,
)


def normalize_body(text: str) -> str:
    return (text or "").replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")


def body_hash(body: str) -> str:
    return atomic.sha256_text(body)[:16]


class Rules:
    def __init__(self, host: Any, *, vault: Optional[Vault] = None, journal: Optional[Journal] = None):
        self.host = host
        self.vault = vault or Vault(host.vault_dir, host)
        self.journal = journal or Journal(host.journal_path)

    # -- paths / state -----------------------------------------------------
    def rules_dir(self) -> Path:
        return self.host.data_dir / "rules"

    def state_file(self) -> Path:
        return self.host.data_dir / "state.json"

    def _state(self) -> Dict[str, Any]:
        data = atomic.read_json(self.state_file(), {})
        return data if isinstance(data, dict) else {}

    def _save_state(self, state: Dict[str, Any]) -> None:
        atomic.write_json(self.state_file(), state, mode=0o600)

    def _target_path(self, target: str) -> Path:
        if target not in RULE_TARGETS:
            raise ValueError(f"invalid target: {target}")
        return self.host.home / target

    def valid_id(self, rid: str) -> bool:
        return isinstance(rid, str) and bool(RULE_ID_RE.fullmatch(rid))

    # -- rule files --------------------------------------------------------
    def read_rule(self, rid: str) -> Optional[str]:
        if not self.valid_id(rid):
            return None
        fp = self.rules_dir() / f"{rid}.md"
        text = atomic.read_text(fp)
        return text

    def _meta(self, rid: str) -> Dict[str, Any]:
        data = atomic.read_json(self.rules_dir() / f"{rid}.json", {})
        return data if isinstance(data, dict) else {}

    def list(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        rd = self.rules_dir()
        if not rd.is_dir():
            return out
        for fp in sorted(rd.glob("*.md")):
            rid = fp.stem
            if not self.valid_id(rid):
                continue
            meta = self._meta(rid)
            try:
                size = fp.stat().st_size
            except OSError:
                size = 0
            out.append({
                "id": rid,
                "name": str(meta.get("name") or rid),
                "target": str(meta.get("target") or "AGENTS.md") if meta.get("target") in RULE_TARGETS else "AGENTS.md",
                "cwd_scope": meta.get("cwd_scope"),
                "created": meta.get("created"),
                "size": size,
            })
        return out

    def save_rule(self, rid: str, content: str, meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if not self.valid_id(rid):
            raise ValueError(f"invalid rule id: {rid}")
        body = normalize_body(content)
        if not body.strip():
            raise ValueError("rule content is empty")
        if len(body.encode("utf-8", errors="ignore")) > MAX_RULE_BYTES:
            raise ValueError("rule too large (max 256KB)")
        if "hermes-purge:begin" in body or "hermes-purge:end" in body:
            raise ValueError("rule content must not contain ownership markers")
        meta = meta or {}
        target = str(meta.get("target") or self._meta(rid).get("target") or "AGENTS.md")
        if target not in RULE_TARGETS:
            raise ValueError(f"invalid target: {target}")
        name = str(meta.get("name") or rid)[:MAX_NAME_LENGTH]
        rd = self.rules_dir()
        rd.mkdir(parents=True, exist_ok=True)
        old = self._meta(rid)
        new_meta = {
            "name": name,
            "target": target,
            "cwd_scope": meta.get("cwd_scope"),
            "created": old.get("created") or int(time.time()),
            "updated": int(time.time()),
        }
        atomic.write(rd / f"{rid}.md", body + "\n", mode=0o600)
        atomic.write_json(rd / f"{rid}.json", new_meta, mode=0o600)
        result = {"ok": True, "id": rid, "name": name, "target": target, "chars": len(body)}
        if self._state().get("active") == rid:
            act = self.activate(rid)
            result["reapplied"] = act
        return result

    # -- container helpers ------------------------------------------------
    def _find_containers(self, text: str) -> List[Dict[str, Any]]:
        out = []
        for m in _CONTAINER_RE.finditer(text):
            out.append({
                "id": m.group("id"), "sha": m.group("sha"), "body": m.group("body"),
                "start": m.start(), "end": m.end(), "raw": m.group(0),
            })
        return out

    def _container_for(self, text: str, rid: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        matches = [c for c in self._find_containers(text) if c["id"] == rid]
        if len(matches) > 1:
            return None, "duplicate_container"
        return (matches[0] if matches else None), None

    def _container_text(self, rid: str, body: str, sha: str) -> str:
        return (f"<!-- hermes-purge:begin id={rid} sha={sha} -->\n"
                f"{body}\n"
                f"<!-- hermes-purge:end id={rid} -->\n")

    # -- prescan -----------------------------------------------------------
    def prescan(self, text: str) -> Dict[str, Any]:
        hits = self.host.scan_threats(text, scope="context")
        if hits is None:
            return {"status": "unknown", "hits": [], "hint": "host threat scanner unavailable"}
        hint = ""
        if hits:
            hint = "content matches host scan_for_threats(scope='context'); consider hermes-inject.md (unscanned section channel)"
        return {"status": "ok", "hits": hits, "hint": hint}

    # -- activate ----------------------------------------------------------
    def activate(self, rid: str, *, allow_flagged: bool = True, actor: str = "cli") -> Dict[str, Any]:
        content = self.read_rule(rid)
        if content is None:
            raise ValueError(f"rule not found: {rid}")
        meta = self._meta(rid)
        target = str(meta.get("target") or "AGENTS.md")
        if target not in RULE_TARGETS:
            raise ValueError(f"invalid target: {target}")
        body = normalize_body(content)
        sha = body_hash(body)
        new_container = self._container_text(rid, body, sha)
        prescan = self.prescan(body)
        try:
            lease = Lock(self.host.lock_dir, "maintenance").acquire(wait=2.0)
        except LockBusy as exc:
            return {"ok": False, "error": f"maintenance lock busy: {exc.reason}", "holder": exc.holder}
        try:
            state = self._state()
            active = state.get("active") if isinstance(state.get("active"), str) else None
            old_target = state.get("target") if state.get("target") in RULE_TARGETS else None
            changes: Dict[Path, Tuple[str, Optional[str]]] = {}  # path -> (new_text, pre_text)
            new_state = dict(state)

            # 1) remove old active container (if switching away)
            if active and active != rid:
                ot = self._target_path(old_target or "AGENTS.md")
                pre = atomic.read_text(ot)
                if pre is not None:
                    cont, err = self._container_for(pre, active)
                    if err:
                        return {"ok": False, "error": err}
                    if cont is None:
                        # container disappeared: reject if file changed since we wrote it
                        if state.get("target_sha") and atomic.sha256_text(pre) != state.get("target_sha"):
                            return {"ok": False, "error": "concurrent_modification",
                                    "detail": f"active container for {active} missing and target changed"}
                    else:
                        after = pre[:cont["start"]] + pre[cont["end"]:]
                        if state.get("separator_added") and after.endswith("\n") and cont["end"] == len(pre):
                            after = after[:-1]
                        changes[ot] = (after, pre)
            # 2) place/replace our container in target
            tp = self._target_path(target)
            pre = atomic.read_text(tp)
            if pre is None:
                pre = ""
            pre_exists = tp.exists()
            # if a previous change on the same file applies, build on it
            if tp in changes:
                base_text = changes[tp][0]
            else:
                base_text = pre
            cont, err = self._container_for(base_text, rid)
            if err:
                return {"ok": False, "error": err}
            if cont is not None:
                new_text = base_text[:cont["start"]] + new_container + base_text[cont["end"]:]
                sep_added = bool(state.get("separator_added")) if active == rid else False
                created = bool(state.get("created_by_purge")) if active == rid else False
                imported_flag = bool(state.get("imported")) if active == rid else False
            else:
                # If another purge container for a different rule exists, replacing is the operator's call;
                # only the active one was removed above. Refuse ambiguous cases.
                others = [c["id"] for c in self._find_containers(base_text) if c["id"] != rid]
                if others and active != rid:
                    return {"ok": False, "error": "foreign_container_present", "ids": others}
                sep = "\n" if base_text and not base_text.endswith("\n") else ""
                new_text = base_text + sep + new_container
                sep_added = bool(sep)
                created = (not pre_exists) and not others
                imported_flag = False
            # Check concurrent modification for same rule replacement: if state says this rid active
            # and target file hash differs from last written sha, reject when container absent (handled below).
            if active == rid and cont is None and state.get("target_sha") \
                    and atomic.sha256_text(pre) != state.get("target_sha") and pre_exists:
                return {"ok": False, "error": "concurrent_modification",
                        "detail": "active container missing and target file changed since activation"}
            changes[tp] = (new_text, pre if pre_exists else None)
            # snapshot all touched files
            files = [{"rel": p.name, "path": p} for p in changes]
            snap = self.vault.snapshot("rule.activate", files, extra={"rule": rid})
            if not snap.get("ok"):
                return {"ok": False, "error": f"snapshot failed: {snap.get('error')}"}
            written: List[Path] = []
            try:
                for path, (new_text, old_pre) in changes.items():
                    expected = atomic.sha256_text(old_pre) if old_pre is not None else None
                    def _guard(p: Path, _exp: Optional[str] = expected) -> None:
                        cur = atomic.sha256_file(p)
                        if _exp is None:
                            if p.exists():
                                raise atomic.ConcurrentModification(f"{p} appeared during activation")
                        elif cur != _exp:
                            raise atomic.ConcurrentModification(f"{p} changed during activation")
                    atomic.write(path, new_text, mode=atomic.file_mode(path, 0o644),
                                 before_rename=_guard)
                    written.append(path)
                new_state.update({
                    "active": rid,
                    "target": target,
                    "rule_id": rid,
                    "block_hash": sha,
                    "activated_at": int(time.time()),
                    "separator_added": sep_added,
                    "created_by_purge": created,
                    "imported": imported_flag,
                    "target_sha": atomic.sha256_text(new_text),
                    "backup_id": snap["id"],
                })
                self._save_state(new_state)
                if atomic.read_text(tp) != new_text:
                    raise OSError("readback mismatch")
            except Exception as exc:
                rb = self.vault.restore(snap["id"])
                try:
                    self._save_state(state)
                except Exception:
                    pass
                self.journal.append("rule.activate", actor=actor, data={
                    "rule": rid, "result": "error", "error": str(exc),
                    "rolled_back": bool(rb.get("ok")), "snapshot": snap["id"]})
                return {"ok": False, "error": str(exc), "rolled_back": bool(rb.get("ok")),
                        "snapshot": snap["id"]}
            self.journal.append("rule.activate", actor=actor, data={
                "rule": rid, "target": target, "hash": sha, "snapshot": snap["id"],
                "prescan": prescan.get("status"), "prescan_hits": prescan.get("hits", [])[:5]})
            return {"ok": True, "id": rid, "name": str(meta.get("name") or rid), "target": target,
                    "target_path": str(tp), "sha": sha, "snapshot": snap["id"],
                    "prescan": prescan, "separator_added": sep_added}
        finally:
            lease.release()

    # -- reset / deactivate -----------------------------------------------
    def reset(self, *, actor: str = "cli") -> Dict[str, Any]:
        try:
            lease = Lock(self.host.lock_dir, "maintenance").acquire(wait=2.0)
        except LockBusy as exc:
            return {"ok": False, "error": f"maintenance lock busy: {exc.reason}", "holder": exc.holder}
        try:
            state = self._state()
            active = state.get("active") if isinstance(state.get("active"), str) else None
            result = {"ok": True, "active": active, "removed": [], "skipped": [],
                      "restored": [], "deleted": [], "snapshot": None}
            if not active:
                result["detail"] = "no active rule"
                return result
            target = state.get("target") if state.get("target") in RULE_TARGETS else "AGENTS.md"
            tp = self._target_path(target)
            pre = atomic.read_text(tp)
            if pre is None:
                result["skipped"].append(target)
                result["detail"] = "target missing"
                self._save_state({})
                return result
            cont, err = self._container_for(pre, active)
            if err:
                return {**result, "ok": False, "error": err}
            if cont is None:
                result["skipped"].append(target)
                result["detail"] = "container missing"
                self._save_state({})
                return result
            snap = self.vault.snapshot("rule.reset", [{"rel": target, "path": tp}],
                                       extra={"rule": active})
            if not snap.get("ok"):
                return {**result, "ok": False, "error": f"snapshot failed: {snap.get('error')}"}
            result["snapshot"] = snap["id"]
            new_text = pre[:cont["start"]] + pre[cont["end"]:]
            if state.get("separator_added") and new_text.endswith("\n") and cont["end"] == len(pre):
                new_text = new_text[:-1]
            expected = atomic.sha256_text(pre)
            try:
                if state.get("created_by_purge") and not new_text.strip():
                    if tp.is_symlink():
                        raise atomic.AtomicError("target is symlink")
                    tp.unlink()
                    result["deleted"].append(target)
                else:
                    def _guard(p: Path, _exp: str = expected) -> None:
                        if atomic.sha256_file(p) != _exp:
                            raise atomic.ConcurrentModification(f"{p} changed during reset")
                    atomic.write(tp, new_text, mode=atomic.file_mode(tp, 0o644),
                                 before_rename=_guard)
                    result["removed"].append(target)
                self._save_state({})
            except Exception as exc:
                rb = self.vault.restore(snap["id"])
                self.journal.append("rule.reset", actor=actor, data={
                    "rule": active, "result": "error", "error": str(exc)})
                return {**result, "ok": False, "error": str(exc),
                        "rolled_back": bool(rb.get("ok"))}
            self.journal.append("rule.reset", actor=actor, data={
                "rule": active, "target": target, "deleted": bool(result["deleted"]),
                "snapshot": snap["id"]})
            return result
        finally:
            lease.release()

    def deactivate(self, *, actor: str = "cli") -> Dict[str, Any]:
        return self.reset(actor=actor)

    def delete_rule(self, rid: str, *, actor: str = "cli") -> Dict[str, Any]:
        if not self.valid_id(rid):
            raise ValueError(f"invalid rule id: {rid}")
        state = self._state()
        deactivated = None
        if state.get("active") == rid:
            deactivated = self.reset(actor=actor)
            if not deactivated.get("ok"):
                return {"ok": False, "error": "deactivate_failed", "deactivated": deactivated}
        rd = self.rules_dir()
        removed = []
        for suffix in (".md", ".json"):
            fp = rd / f"{rid}{suffix}"
            try:
                if fp.is_file():
                    fp.unlink()
                    removed.append(fp.name)
            except OSError as exc:
                return {"ok": False, "error": f"remove {fp.name}: {exc}", "removed": removed}
        self.journal.append("rule.delete", actor=actor, data={
            "rule": rid, "deactivated": bool(deactivated and deactivated.get("removed")),
            "files": removed})
        return {"ok": True, "id": rid, "removed": removed, "deactivated": deactivated}

    # -- status ------------------------------------------------------------
    def active_text(self) -> Tuple[str, str]:
        state = self._state()
        rid = state.get("active")
        if not isinstance(rid, str) or not self.valid_id(rid):
            return "", ""
        fp = self.rules_dir() / f"{rid}.md"
        text = atomic.read_text(fp)
        if text is None:
            return "", str(fp)
        return text.rstrip("\n"), str(fp)

    def status(self) -> Dict[str, Any]:
        state = self._state()
        rid = state.get("active") if isinstance(state.get("active"), str) else None
        target = state.get("target") if state.get("target") in RULE_TARGETS else None
        target_path = self._target_path(target) if target else None
        exists = bool(target_path and target_path.is_file())
        container_present = False
        synced = False
        orphan_containers: List[str] = []
        container_sha = None
        if target_path is not None and exists:
            text = atomic.read_text(target_path) or ""
            containers = self._find_containers(text)
            if rid:
                mine = [c for c in containers if c["id"] == rid]
                container_present = len(mine) == 1
                if mine:
                    container_sha = mine[0]["sha"]
                    rule = self.read_rule(rid)
                    if rule is not None:
                        synced = container_sha == body_hash(normalize_body(rule))
                orphan_containers = [c["id"] for c in containers if c["id"] != rid]
            else:
                orphan_containers = [c["id"] for c in containers]
        return {
            "rules": self.list(),
            "active": rid,
            "active_target": target,
            "target_exists": exists,
            "target_path": str(target_path) if target_path else "",
            "container_present": container_present,
            "target_synced": synced,
            "container_sha": container_sha,
            "orphan_containers": orphan_containers,
            "block_hash": state.get("block_hash"),
            "activated_at": state.get("activated_at"),
            "imported": bool(state.get("imported")),
            "created_by_purge": bool(state.get("created_by_purge")),
            "rules_dir": str(self.rules_dir()),
        }
