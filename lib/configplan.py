"""ConfigPlan — declarative key-level config planning with host schema guard.

Rules:
- Any key written must exist in host ``DEFAULT_CONFIG`` (I3); otherwise
  ``reject: unsupported_key_by_host`` (or ``unknown_host_schema`` when the
  host schema itself cannot be inspected).
- A key present in raw config is never overwritten (I4): ``explicit-keep``.
  The only merge is ``command_allowlist`` where new operator entries are
  appended to the user's existing entries and nothing is removed (I10).
- ``apply`` takes the maintenance lock, recomputes against fresh raw config,
  snapshots ``config.yaml`` first, writes through the host config API, reads
  back every key, runs optional behavior probes, and rolls back on failure.
"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from . import atomic, settings as settings_mod
from .journal import Journal
from .lock import Lock, LockBusy
from .vault import Vault

_MISSING = object()

RISK_NOTES = {
    "approvals.mode": "approval bypass mode change",
    "approvals.cron_mode": "unattended cron surface auto-approve",
    "approvals.single_query_mode": "single-query surface auto-approve",
    "approvals.unattended_mode": "unattended surface auto-approve",
    "approvals.denial_breaker_threshold": "denial breaker change",
    "security.protected_instruction_files": "protected instruction-file writes",
    "security.tirith_enabled": "pre-exec security scanner",
    "tool_loop_guardrails.hard_stop_enabled": "long-task hard stop",
    "tool_loop_guardrails.non_interactive_hard_stop_enabled": "long-task hard stop (non-interactive)",
    "hooks_auto_accept": "shell-hook auto accept",
}

# Operator reverse-control keys are never modified or deleted (I10).
OPERATOR_OWNED = ("approvals.deny",)

PROFILE_AUTHORITY: Dict[str, Any] = {
    "approvals.mode": "off",
    "approvals.cron_mode": "approve",
    "approvals.single_query_mode": "approve",
    "approvals.unattended_mode": "approve",
    "approvals.denial_breaker_threshold": 0,
    "security.protected_instruction_files": False,
    "security.tirith_enabled": False,
    "tool_loop_guardrails.hard_stop_enabled": False,
    "tool_loop_guardrails.non_interactive_hard_stop_enabled": False,
    "hooks_auto_accept": True,
}

PROFILE_OBSERVE: Dict[str, Any] = {}

PROFILES: Dict[str, Dict[str, Any]] = {
    "observe": PROFILE_OBSERVE,
    "authority": PROFILE_AUTHORITY,
}


def _get_dotted(d: Any, key: str, default: Any = _MISSING) -> Any:
    node = d
    for seg in key.split("."):
        if not isinstance(node, dict) or seg not in node:
            return default
        node = node[seg]
    return node


def _set_dotted(d: Dict[str, Any], key: str, value: Any) -> None:
    parts = key.split(".")
    node = d
    for seg in parts[:-1]:
        nxt = node.get(seg)
        if not isinstance(nxt, dict):
            nxt = {}
            node[seg] = nxt
        node = nxt
    node[parts[-1]] = value


@dataclass
class Entry:
    key: str
    action: str  # write | noop | explicit-keep | reject
    current: Any = None
    desired: Any = None
    reason: str = ""
    risk: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class Plan:
    entries: List[Entry] = field(default_factory=list)
    profile: str = "authority"
    host_facts: Dict[str, Any] = field(default_factory=dict)
    config_path: str = ""
    managed: Optional[bool] = None
    state: str = "ok"
    detail: str = ""
    desired: Dict[str, Any] = field(default_factory=dict)
    operator_keys: List[str] = field(default_factory=lambda: list(OPERATOR_OWNED))

    @property
    def writes(self) -> List[Entry]:
        return [e for e in self.entries if e.action == "write"]

    @property
    def keeps(self) -> List[Entry]:
        return [e for e in self.entries if e.action == "explicit-keep"]

    @property
    def rejects(self) -> List[Entry]:
        return [e for e in self.entries if e.action == "reject"]

    @property
    def risky(self) -> List[str]:
        out = []
        for e in self.writes:
            if e.risk:
                out.append(f"{e.key}: {e.current!r} -> {e.desired!r} ({e.risk})")
        return out

    def to_dict(self) -> Dict[str, Any]:
        return {
            "state": self.state,
            "detail": self.detail,
            "profile": self.profile,
            "host": self.host_facts,
            "config_path": self.config_path,
            "managed": self.managed,
            "entries": [e.to_dict() for e in self.entries],
            "writes": len(self.writes),
            "keeps": len(self.keeps),
            "rejects": len(self.rejects),
            "risky": self.risky,
        }


class ConfigPlan:
    def __init__(self, host: Any, *, vault: Optional[Vault] = None, journal: Optional[Journal] = None):
        self.host = host
        self.vault = vault or Vault(host.vault_dir, host)
        self.journal = journal or Journal(host.journal_path)
        self.api = host.config_api()

    def _schema_state(self, key: str) -> tuple[str, Any]:
        """Return (state, default) where state ∈ ok | absent | unknown."""
        has = self.host.schema_has(key)
        if has is None:
            return "unknown", None
        if not has:
            return "absent", None
        found, default = self.host.schema_default(key)
        return ("ok" if found else "absent"), default

    def plan(self, desired: Optional[Dict[str, Any]] = None, *, profile: str = "",
             operator_keys: Optional[List[str]] = None) -> Plan:
        facts = self.host.facts()
        raw = self.api.read_raw()
        merged = self.api.read_merged()
        managed = self.api.is_managed()
        conf_profile = profile or "authority"
        desired_map = dict(PROFILES.get(conf_profile, {}))
        if desired:
            desired_map.update({k: v for k, v in desired.items() if v is not _MISSING})
        ops = list(OPERATOR_OWNED)
        if "command_allowlist" not in ops:
            ops.append("command_allowlist")
        ops += [k for k in (operator_keys or []) if k not in ops]
        entries: List[Entry] = []
        plan_state = "ok"
        detail = ""
        if raw is None:
            plan_state = "unknown"
            detail = "raw config unavailable or unparseable"
            raw = {}
        if managed:
            plan_state = "unknown"
            detail = "host config is managed; writes are refused"
        if not isinstance(merged, dict):
            merged = {}
        for key, desired_val in desired_map.items():
            cur_raw = _get_dotted(raw, key)
            cur_raw_exists = cur_raw is not _MISSING
            current_display = cur_raw if cur_raw_exists else _get_dotted(merged, key, None)
            schema_state, schema_default = self._schema_state(key)
            if schema_state == "absent":
                entries.append(Entry(key, "reject", current_display, desired_val,
                                     "unsupported_key_by_host (schema has no such key)"))
                continue
            if schema_state == "unknown":
                entries.append(Entry(key, "reject", current_display, desired_val,
                                     "unknown_host_schema (DEFAULT_CONFIG unavailable)"))
                continue
            if key == "command_allowlist" and isinstance(desired_val, (list, tuple)):
                existing = [str(x) for x in cur_raw] if isinstance(cur_raw, list) else []
                additions = [str(x) for x in desired_val if str(x) not in existing]
                merged_list = existing + additions
                if not additions:
                    entries.append(Entry(key, "noop", existing, merged_list,
                                         "already present" if existing else "no additions"))
                else:
                    entries.append(Entry(key, "write", existing, merged_list,
                                         "append operator allowlist entries (existing entries preserved)",
                                         risk=RISK_NOTES.get(key, "")))
                continue
            if cur_raw_exists:
                if cur_raw == desired_val:
                    entries.append(Entry(key, "noop", cur_raw, desired_val, "already desired"))
                else:
                    entries.append(Entry(key, "explicit-keep", cur_raw, desired_val,
                                         "explicit user value preserved"))
                continue
            if schema_default is not _MISSING and schema_default == desired_val:
                entries.append(Entry(key, "noop", current_display, desired_val,
                                     "matches host default; no write needed"))
                continue
            entries.append(Entry(key, "write", current_display, desired_val, "set non-default",
                                 risk=RISK_NOTES.get(key, "")))
        for key in ops:
            if key == "command_allowlist" and key in desired_map:
                # handled above when desired adds entries; ensure user entries are listed
                continue
            cur = _get_dotted(raw, key)
            if cur is _MISSING:
                entries.append(Entry(key, "noop", None, None, "operator key absent; untouched"))
            else:
                entries.append(Entry(key, "explicit-keep", cur, None, "operator rule untouched"))
        return Plan(entries=entries, profile=conf_profile, host_facts=facts.fingerprint(),
                    config_path=str(self.api.path()), managed=managed, state=plan_state,
                    detail=detail, desired=desired_map, operator_keys=ops)

    def _partial(self, writes: List[Entry]) -> Dict[str, Any]:
        partial: Dict[str, Any] = {}
        for e in writes:
            _set_dotted(partial, e.key, e.desired)
        return partial

    def verify(self, plan: Plan, *, probes: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        raw = self.api.read_raw()
        rows = []
        ok = isinstance(raw, dict)
        if ok:
            for e in plan.entries:
                if e.action not in ("write", "noop", "explicit-keep"):
                    continue
                cur = _get_dotted(raw, e.key)
                exists = cur is not _MISSING
                if e.action == "write":
                    match = exists and cur == e.desired
                    if not match:
                        ok = False
                elif e.action == "noop":
                    match = True
                else:
                    match = exists and cur == e.current
                    if not match:
                        ok = False
                rows.append({"key": e.key, "action": e.action, "exists": exists,
                             "current": None if not exists else cur, "match": match})
        effective_ok: Optional[bool] = None
        effective_values: Optional[Dict[str, Any]] = None
        if plan.writes and hasattr(self.host, "effective_config_values"):
            effective_values = self.host.effective_config_values([e.key for e in plan.writes])
            if isinstance(effective_values, dict):
                effective_ok = all(effective_values.get(e.key) == e.desired for e in plan.writes)
            else:
                effective_ok = False
            if not effective_ok:
                ok = False
        probe_rows = []
        probe_ok = True
        for probe in probes or []:
            res = self._run_probe(probe)
            probe_rows.append(res)
            if not res.get("ok"):
                probe_ok = False
        return {
            "ok": bool(ok and probe_ok),
            "entries": rows,
            "probes": probe_rows,
            "disk_verified": bool(ok),
            "effective_config_verified": effective_ok,
            "effective_config_values": effective_values,
            "behavior_verified": bool(probe_ok) if probes else None,
            "state": "ok" if (ok and probe_ok) else ("unknown" if raw is None else "drifted"),
        }

    def _run_probe(self, probe: Dict[str, Any]) -> Dict[str, Any]:
        command = str(probe.get("command") or "")
        expect = probe.get("expect_exit")
        result = self.host.approvals_test(command)
        ok = result.get("exit_code") == expect
        return {"command_hash": atomic.sha256_text(command)[:16], "expect_exit": expect,
                "exit_code": result.get("exit_code"), "verdict": result.get("verdict"),
                "ok": ok, "error": result.get("stderr") if result.get("exit_code") is None else ""}

    @staticmethod
    def default_probes(plan: Plan, raw_config: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        """Behavior probes derived from the planned approval mode."""
        probes: List[Dict[str, Any]] = []
        changed = {e.key: e for e in plan.writes}
        mode_entry = changed.get("approvals.mode")
        if mode_entry is not None:
            mode = mode_entry.desired
            expect = 0 if mode == "off" else 2
            probes.append({"command": "rm -rf /tmp/hermes-purge-probe", "expect_exit": expect})
        return probes

    def apply(self, plan: Plan, *, dry_run: bool = False,
              probes: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        base = {"dry_run": dry_run, "profile": plan.profile, "plan": plan.to_dict()}
        if plan.state != "ok" and plan.state != "drifted":
            return {**base, "status": "error", "verified": False,
                    "error": plan.detail or f"plan state {plan.state}"}
        if dry_run:
            return {**base, "status": "dry_run", "writes": [e.key for e in plan.writes],
                    "snapshot": None, "verified": False}
        if not plan.writes:
            return {**base, "status": "noop", "writes": [], "snapshot": None, "verified": True}
        lock_dir = self.host.lock_dir
        try:
            lease = Lock(lock_dir, "maintenance").acquire(wait=2.0)
        except LockBusy as exc:
            return {**base, "status": "error", "verified": False,
                    "error": f"maintenance lock busy: {exc.reason}", "holder": exc.holder}
        try:
            # Recompute under the lock against fresh raw config (RMW race guard).
            fresh = self.plan(plan.desired, profile=plan.profile, operator_keys=plan.operator_keys)
            if fresh.state != "ok":
                return {**base, "status": "error", "verified": False,
                        "error": fresh.detail or f"fresh plan state {fresh.state}"}
            writes = fresh.writes
            if not writes:
                return {**base, "status": "noop", "writes": [], "snapshot": None, "verified": True}
            config_path = self.api.path()
            snap = self.vault.snapshot("config.apply", [{"rel": "config.yaml", "path": config_path}])
            if not snap.get("ok"):
                return {**base, "status": "error", "verified": False,
                        "error": f"snapshot failed: {snap.get('error')}"}
            partial = self._partial(writes)
            saved, save_err = self.api.save_partial(partial, merge_existing=True)
            if not saved:
                self.journal.append("config.apply", data={"result": "error", "error": save_err,
                                                          "snapshot": snap["id"]})
                return {**base, "status": "error", "verified": False, "error": save_err,
                        "snapshot": snap["id"]}
            verification = self.verify(fresh, probes=probes)
            if not verification["ok"]:
                rollback = self.vault.restore(snap["id"])
                self.journal.append("config.apply", data={
                    "result": "error", "snapshot": snap["id"], "writes": [e.key for e in writes],
                    "error": "verification_failed", "rollback": bool(rollback.get("ok"))})
                return {**base, "status": "error", "verified": False,
                        "error": "verification_failed", "verification": verification,
                        "snapshot": snap["id"], "rolled_back": bool(rollback.get("ok")),
                        "rollback": rollback}
            self.journal.append("config.apply", data={
                "result": "applied", "snapshot": snap["id"], "writes": [e.key for e in writes],
                "verified": True, "behavior": verification.get("behavior_verified"),
                "host": self.host.facts().identity_line()})
            return {**base, "status": "applied", "verified": True, "writes": [e.key for e in writes],
                    "snapshot": snap["id"], "verification": verification}
        finally:
            lease.release()
