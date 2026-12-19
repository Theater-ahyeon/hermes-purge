"""Content-addressed backup vault.

Layout: ``backups/<id>/manifest.json`` + ``backups/<id>/objects/<sha256>``.
Every snapshot records file hash, size, mode and host fingerprint. Restore
verifies the object hash, optionally verifies the current target hash before
overwriting (concurrent-modification guard), atomically replaces, then verifies
the resulting bytes.
"""

from __future__ import annotations

import datetime as _dt
import json
import secrets
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple, Union

from . import atomic


def _utc_stamp(ts: float) -> str:
    return _dt.datetime.fromtimestamp(ts, _dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


class Vault:
    def __init__(self, root: Path, host: Any = None):
        self.root = Path(root)
        self.host = host

    # -- helpers -----------------------------------------------------------
    def _new_id(self, ts: float) -> str:
        return f"{_utc_stamp(ts)}-{secrets.token_hex(3)}"

    def _backup_dir(self, backup_id: str) -> Path:
        if not backup_id or "/" in backup_id or "\\" in backup_id or ".." in backup_id:
            raise ValueError("invalid backup id")
        return self.root / backup_id

    @staticmethod
    def _normalize_file(spec: Any, host: Any = None) -> Tuple[str, Path]:
        if isinstance(spec, dict):
            path = Path(spec["path"])
            rel = str(spec.get("rel") or path.name)
            return rel, path
        if isinstance(spec, (tuple, list)) and len(spec) == 2:
            rel, path = spec
            return str(rel), Path(path)
        path = Path(spec)
        rel = path.name
        if host is not None:
            try:
                root = Path(host.install_root) if host.install_root else None
                if root is not None and root in path.parents:
                    rel = path.relative_to(root).as_posix()
            except Exception:
                pass
        return rel, path

    # -- public API --------------------------------------------------------
    def snapshot(self, reason: str, files: Iterable[Any], *, extra: Optional[Dict[str, Any]] = None,
                 ts: Optional[float] = None) -> Dict[str, Any]:
        now = float(ts if ts is not None else time.time())
        backup_id = self._new_id(now)
        bdir = self._backup_dir(backup_id)
        objects = bdir / "objects"
        try:
            objects.mkdir(parents=True, exist_ok=False)
        except OSError as exc:
            return {"ok": False, "error": f"cannot create backup dir: {exc}"}
        entries: List[Dict[str, Any]] = []
        try:
            for spec in files:
                rel, path = self._normalize_file(spec, self.host)
                entry: Dict[str, Any] = {"rel": rel, "path": str(path), "existed": False,
                                         "sha256": None, "size": 0, "mode": None}
                if path.is_symlink():
                    raise atomic.AtomicError(f"refusing to snapshot symlink: {path}")
                if path.exists():
                    if not path.is_file():
                        raise atomic.AtomicError(f"not a regular file: {path}")
                    digest = atomic.sha256_file(path)
                    if digest is None:
                        raise atomic.AtomicError(f"cannot hash {path}")
                    data = path.read_bytes()
                    dest = objects / digest
                    if not dest.exists():
                        tmp = dest.with_name(f".{digest}.tmp-{secrets.token_hex(4)}")
                        tmp.write_bytes(data)
                        try:
                            import os
                            os.replace(tmp, dest)
                        finally:
                            if tmp.exists():
                                tmp.unlink()
                    else:
                        if atomic.sha256_file(dest) != digest:
                            raise atomic.AtomicError(f"existing object corrupt: {dest}")
                    entry.update({
                        "existed": True,
                        "sha256": digest,
                        "size": len(data),
                        "mode": f"0o{atomic.file_mode(path):o}",
                    })
                entries.append(entry)
            facts = {}
            if self.host is not None:
                try:
                    facts = self.host.facts().fingerprint()
                except Exception:
                    facts = {}
            manifest = {
                "schema": 2,
                "id": backup_id,
                "created_at": now,
                "reason": str(reason)[:120],
                "host": facts,
                "files": entries,
                "complete": True,
                "extra": extra or {},
            }
            atomic.write_json(bdir / "manifest.json", manifest, mode=0o600)
            return {"ok": True, "id": backup_id, "manifest": manifest,
                    "files": len(entries)}
        except Exception as exc:
            atomic.remove_tree_no_follow(bdir)
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def manifest(self, backup_id: str) -> Optional[Dict[str, Any]]:
        try:
            bdir = self._backup_dir(backup_id)
        except ValueError:
            return None
        data = atomic.read_json(bdir / "manifest.json", None)
        return data if isinstance(data, dict) else None

    def verify(self, backup_id: str) -> Dict[str, Any]:
        result: Dict[str, Any] = {"id": backup_id, "ok": False, "state": "unknown",
                                  "missing": [], "mismatched": [], "files": 0, "error": None}
        try:
            bdir = self._backup_dir(backup_id)
        except ValueError as exc:
            return {**result, "state": "broken", "error": str(exc)}
        manifest = self.manifest(backup_id)
        if manifest is None:
            return {**result, "state": "broken", "error": "manifest missing or unreadable"}
        if manifest.get("schema") != 2 or not manifest.get("complete"):
            return {**result, "state": "broken", "error": "manifest incomplete or unsupported schema"}
        files = manifest.get("files")
        if not isinstance(files, list):
            return {**result, "state": "broken", "error": "manifest files invalid"}
        result["files"] = len(files)
        objects = bdir / "objects"
        for entry in files:
            if not isinstance(entry, dict):
                result["mismatched"].append("invalid-entry")
                continue
            digest = entry.get("sha256")
            if not entry.get("existed"):
                continue
            if not isinstance(digest, str) or len(digest) != 64:
                result["mismatched"].append(entry.get("rel", "?"))
                continue
            obj = objects / digest
            if not obj.is_file():
                result["missing"].append(digest)
            elif atomic.sha256_file(obj) != digest:
                result["mismatched"].append(digest)
        ok = not result["missing"] and not result["mismatched"]
        result["ok"] = ok
        result["state"] = "ok" if ok else "broken"
        return result

    def restore(self, backup_id: str, *, targets: Optional[Dict[str, Path]] = None,
                expect_hashes: Optional[Dict[str, Optional[str]]] = None,
                dry_run: bool = False) -> Dict[str, Any]:
        result: Dict[str, Any] = {"id": backup_id, "ok": False, "restored": [], "removed": [],
                                  "errors": [], "expected": [], "dry_run": dry_run}
        verified = self.verify(backup_id)
        if not verified["ok"]:
            result["errors"].append(f"backup verify failed: {verified}")
            return result
        manifest = self.manifest(backup_id)
        assert manifest is not None
        bdir = self._backup_dir(backup_id)
        objects = bdir / "objects"
        targets = targets or {}
        expect_hashes = expect_hashes or {}
        ok_all = True
        for entry in manifest.get("files", []):
            rel = entry.get("rel")
            if not isinstance(rel, str):
                result["errors"].append("invalid manifest entry")
                ok_all = False
                continue
            target = Path(targets.get(rel) or entry.get("path") or rel)
            expect = expect_hashes.get(rel)
            if entry.get("existed"):
                blob = objects / str(entry.get("sha256"))
                try:
                    data = blob.read_bytes()
                except OSError as exc:
                    result["errors"].append(f"{rel}: cannot read object: {exc}")
                    ok_all = False
                    continue
                if atomic.sha256_bytes(data) != entry.get("sha256"):
                    result["errors"].append(f"{rel}: object hash mismatch")
                    ok_all = False
                    continue
                if expect is not None:
                    current = atomic.sha256_file(target)
                    if current != expect:
                        result["errors"].append(
                            f"{rel}: concurrent_modification (current sha={current}, expected={expect}); scene kept")
                        ok_all = False
                        continue
                elif target.is_symlink():
                    result["errors"].append(f"{rel}: target is a symlink")
                    ok_all = False
                    continue
                if dry_run:
                    result["expected"].append(rel)
                    continue
                mode = None
                raw_mode = entry.get("mode")
                if isinstance(raw_mode, str) and raw_mode.startswith("0o"):
                    try:
                        mode = int(raw_mode, 8)
                    except ValueError:
                        mode = None
                try:
                    atomic.write(target, data, mode=mode)
                except Exception as exc:
                    result["errors"].append(f"{rel}: write failed: {exc}")
                    ok_all = False
                    continue
                if atomic.sha256_file(target) != entry.get("sha256"):
                    result["errors"].append(f"{rel}: post-write hash mismatch")
                    ok_all = False
                    continue
                result["restored"].append(rel)
            else:
                current = atomic.sha256_file(target) if target.exists() else None
                if expect is not None and current != expect:
                    result["errors"].append(
                        f"{rel}: concurrent_modification (current sha={current}, expected={expect}); scene kept")
                    ok_all = False
                    continue
                if current is None:
                    result["expected"].append(rel)
                    continue
                if dry_run:
                    result["expected"].append(rel)
                    continue
                try:
                    target.unlink()
                    result["removed"].append(rel)
                except OSError as exc:
                    result["errors"].append(f"{rel}: cannot remove created file: {exc}")
                    ok_all = False
        result["ok"] = ok_all and not result["errors"]
        return result

    def list_backups(self) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        try:
            if not self.root.is_dir():
                return rows
            for child in sorted(self.root.iterdir()):
                if not child.is_dir() or child.is_symlink():
                    continue
                manifest = atomic.read_json(child / "manifest.json", None)
                if isinstance(manifest, dict):
                    rows.append({
                        "id": manifest.get("id", child.name),
                        "created_at": manifest.get("created_at"),
                        "reason": manifest.get("reason", ""),
                        "files": len(manifest.get("files") or []),
                        "complete": bool(manifest.get("complete")),
                    })
        except OSError:
            pass
        rows.sort(key=lambda r: (r.get("created_at") or 0), reverse=True)
        return rows

    def usage(self) -> Dict[str, Any]:
        backup_count = 0
        object_bytes = 0
        object_count = 0
        manifest_bytes = 0
        referenced: set = set()
        try:
            if self.root.is_dir():
                for child in self.root.iterdir():
                    if not child.is_dir() or child.is_symlink():
                        continue
                    backup_count += 1
                    mf = child / "manifest.json"
                    try:
                        if mf.is_file():
                            manifest_bytes += mf.stat().st_size
                            data = atomic.read_json(mf, {}) or {}
                            for e in data.get("files") or []:
                                if isinstance(e, dict) and e.get("existed") and e.get("sha256"):
                                    referenced.add(e["sha256"])
                    except OSError:
                        pass
                    objdir = child / "objects"
                    if objdir.is_dir():
                        for obj in objdir.iterdir():
                            if obj.is_file() and not obj.is_symlink():
                                object_count += 1
                                try:
                                    object_bytes += obj.stat().st_size
                                except OSError:
                                    pass
        except OSError:
            pass
        return {
            "backups": backup_count,
            "objects": object_count,
            "referenced_objects": len(referenced),
            "object_bytes": object_bytes,
            "manifest_bytes": manifest_bytes,
            "total_bytes": object_bytes + manifest_bytes,
        }

    def prune(self, *, keep_last: int = 10, max_age_days: Optional[int] = None,
              keep_ids: Optional[Iterable[str]] = None, max_bytes: Optional[int] = None) -> Dict[str, Any]:
        keep = set(str(x) for x in (keep_ids or []))
        rows = self.list_backups()  # newest first
        removed: List[str] = []
        kept: List[str] = []
        now = time.time()
        max_age = (max_age_days * 86400) if max_age_days is not None else None
        for idx, row in enumerate(rows):
            bid = str(row["id"])
            if bid in keep:
                kept.append(bid)
                continue
            too_old = max_age is not None and (now - float(row.get("created_at") or now)) > max_age
            if idx >= keep_last or too_old:
                if atomic.remove_tree_no_follow(self._backup_dir(bid)):
                    removed.append(bid)
                else:
                    kept.append(bid)
            else:
                kept.append(bid)
        if max_bytes is not None and max_bytes > 0:
            usage = self.usage()
            if usage["total_bytes"] > max_bytes:
                for bid in list(reversed(kept)):
                    if bid in keep:
                        continue
                    if atomic.remove_tree_no_follow(self._backup_dir(bid)):
                        removed.append(bid)
                        kept.remove(bid)
                        if self.usage()["total_bytes"] <= max_bytes:
                            break
        # Garbage-collect unreferenced objects after pruning.
        live_refs: set = set()
        for bid in kept:
            manifest = self.manifest(bid) or {}
            for e in manifest.get("files") or []:
                if isinstance(e, dict) and e.get("existed") and e.get("sha256"):
                    live_refs.add(e["sha256"])
        collected = 0
        for bid in kept:
            objdir = self._backup_dir(bid) / "objects"
            if objdir.is_dir():
                for obj in objdir.iterdir():
                    if obj.is_file() and obj.name not in live_refs:
                        try:
                            obj.unlink()
                            collected += 1
                        except OSError:
                            pass
        return {"ok": True, "removed": removed, "kept": kept, "collected_objects": collected,
                "usage": self.usage()}
