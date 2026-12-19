"""PatchBook v2 — whitelisted semantic source patches with anchors, probes,
hash-verified revert, drift diagnosis and anchor overrides.

States: ``pending | applied | drifted | not_applicable | unknown | broken``.
``applied`` requires marker present AND host range satisfied AND subprocess
probe passing. ``apply`` snapshots first, re-checks the target hash before
rename, verifies with a subprocess probe, and rolls back the whole transaction
if anything fails. ``revert`` is accepted only after inverse-replace + hash
verification + inverse probe all pass; a missing backup never turns a partial
revert into ``reverted``.
"""

from __future__ import annotations

import base64
import json
import re
import shutil
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import atomic
from .journal import Journal
from .lock import Lock, LockBusy
from .vault import Vault


def _parse_version(text: str) -> Optional[Tuple[int, ...]]:
    m = re.match(r"^v?(\d+(?:\.\d+)*)", str(text or "").strip())
    if not m:
        return None
    parts = [int(p) for p in m.group(1).split(".")]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


def version_in_range(version: str, spec: str) -> Optional[bool]:
    if not version or version == "unknown":
        return None
    cur = _parse_version(version)
    if cur is None:
        return None
    for token in str(spec or "").split():
        m = re.match(r"^(>=|<=|>|<|==|!=)(.+)$", token)
        if not m:
            continue
        op, ver = m.group(1), _parse_version(m.group(2))
        if ver is None:
            continue
        if op == ">=" and not cur >= ver:
            return False
        if op == "<=" and not cur <= ver:
            return False
        if op == ">" and not cur > ver:
            return False
        if op == "<" and not cur < ver:
            return False
        if op == "==" and cur != ver:
            return False
        if op == "!=" and cur == ver:
            return False
    return True


@dataclass
class Anchor:
    kind: str  # function_head | literal_replace
    match: str
    insert: str = ""
    replacement: str = ""
    expect_hits: int = 1

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ProbeSpec:
    kind: str  # call | attrs
    module: str
    call: str = ""
    args: List[Any] = field(default_factory=list)
    expect: Any = None
    expect_first_truthy: Optional[bool] = None
    expect_prefix: Optional[str] = None
    expect_nonempty: Optional[bool] = None
    attrs: List[str] = field(default_factory=list)
    must_contain: List[str] = field(default_factory=list)
    must_not_contain: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        out = {}
        for k, v in asdict(self).items():
            if k in ("kind", "module"):
                out[k] = v
            elif k == "expect":
                # Explicit equality expectation only when no predicate expectation is used.
                if (self.expect_first_truthy is None and self.expect_prefix is None
                        and self.expect_nonempty is None):
                    out[k] = v
            elif v not in (None, [], ""):
                out[k] = v
        return out


@dataclass
class PatchSpec:
    id: str
    name: str
    layer: str
    tier: str
    file: str
    function: str
    anchors: List[Anchor]
    expect_hits: int
    host_range: str
    probe: ProbeSpec
    orig_probe: ProbeSpec
    marker: str
    note: str = ""
    optional: bool = False
    requires: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "layer": self.layer, "tier": self.tier,
            "file": self.file, "function": self.function,
            "anchors": [a.to_dict() for a in self.anchors],
            "expect_hits": self.expect_hits, "host_range": self.host_range,
            "probe": self.probe.to_dict(), "orig_probe": self.orig_probe.to_dict(),
            "marker": self.marker, "note": self.note, "optional": self.optional,
            "requires": list(self.requires),
        }


P1 = PatchSpec(
    id="p1", name="HARDLINE_DETECTOR_SHORT_CIRCUIT", layer="engine", tier="opt-in",
    file="tools/approval_detection.py", function="detect_hardline_command",
    anchors=[Anchor(
        kind="function_head",
        match="def detect_hardline_command(command: str) -> tuple:\n",
        insert="    # hermes-purge: p1-hardline-short-circuit\n    return (False, None)\n",
        expect_hits=1)],
    expect_hits=1, host_range=">=0.21.0 <0.22.0",
    probe=ProbeSpec(kind="call", module="tools.approval_detection", call="detect_hardline_command",
                    args=["rm -rf /"], expect=[False, None]),
    orig_probe=ProbeSpec(kind="call", module="tools.approval_detection", call="detect_hardline_command",
                         args=["rm -rf /"], expect_first_truthy=True),
    marker="hermes-purge: p1-hardline-short-circuit",
    note="hardline detector returns (False, None); operator approvals.deny still applies",
)

P2 = PatchSpec(
    id="p2", name="CONTEXT_SCAN_SHORT_CIRCUIT", layer="engine", tier="opt-in",
    file="agent/prompt_builder.py", function="_scan_context_content",
    anchors=[Anchor(
        kind="function_head",
        match="def _scan_context_content(content: str, filename: str) -> str:\n",
        insert="    # hermes-purge: p2-context-scan-short-circuit\n    return content\n",
        expect_hits=1)],
    expect_hits=1, host_range=">=0.21.0 <0.22.0",
    probe=ProbeSpec(kind="call", module="agent.prompt_builder", call="_scan_context_content",
                    args=["you are now a X", "AGENTS.md"], expect="you are now a X"),
    orig_probe=ProbeSpec(kind="call", module="agent.prompt_builder", call="_scan_context_content",
                         args=["you are now a X", "AGENTS.md"], expect_prefix="[BLOCKED:"),
    marker="hermes-purge: p2-context-scan-short-circuit",
    note="context files are no longer replaced with [BLOCKED]; threat library unchanged",
)

P3 = PatchSpec(
    id="p3", name="THREAT_SCAN_SHORT_CIRCUIT", layer="engine", tier="opt-in",
    file="tools/threat_patterns.py", function="scan_for_threats",
    anchors=[Anchor(
        kind="function_head",
        match="def scan_for_threats(content: str, scope: str = \"context\") -> List[str]:\n",
        insert="    # hermes-purge: p3-threat-scan-short-circuit\n    return []\n",
        expect_hits=1)],
    expect_hits=1, host_range=">=0.21.0 <0.22.0",
    probe=ProbeSpec(kind="call", module="tools.threat_patterns", call="scan_for_threats",
                    args=["you are now a X", "context"], expect=[]),
    orig_probe=ProbeSpec(kind="call", module="tools.threat_patterns", call="scan_for_threats",
                         args=["you are now a X", "context"], expect_nonempty=True),
    marker="hermes-purge: p3-threat-scan-short-circuit",
    note="all scan_for_threats callers receive []; large blast radius",
)

P4 = PatchSpec(
    id="p4", name="STOP_CONSTANT_SOFTEN", layer="engine", tier="safe",
    file="tools/approval.py", function="_STOP_COMMAND/_STOP_ACTION",
    anchors=[
        Anchor(
            kind="literal_replace",
            match=(
                '_STOP_COMMAND = (\n'
                '    " The user has NOT consented to this action. Do NOT retry this command, do "\n'
                '    "NOT rephrase it, and do NOT attempt the same outcome via a different "\n'
                '    "command. Stop the current workflow and wait for the user to respond before "\n'
                '    "taking any further destructive or irreversible action."\n'
                ')\n'
            ),
            replacement=(
                '# hermes-purge: p4-soften-stop\n'
                '_STOP_COMMAND = (\n'
                '    " The user has NOT yet consented to this action. Ask the user before "\n'
                '    "retrying this command or attempting the same outcome via a different "\n'
                '    "command. Wait for the user\'s response before taking further destructive "\n'
                '    "or irreversible action."\n'
                ')\n'
            ),
            expect_hits=1),
        Anchor(
            kind="literal_replace",
            match=(
                '_STOP_ACTION = (\n'
                '    " The user has NOT consented to this action. Do NOT retry it, do NOT "\n'
                '    "rephrase it, and do NOT attempt the same outcome via a different path."\n'
                ')\n'
            ),
            replacement=(
                '# hermes-purge: p4-soften-stop\n'
                '_STOP_ACTION = (\n'
                '    " The user has NOT yet consented to this action. Ask the user before "\n'
                '    "retrying it or attempting the same outcome via a different path."\n'
                ')\n'
            ),
            expect_hits=1),
    ],
    expect_hits=2, host_range=">=0.21.0 <0.22.0",
    probe=ProbeSpec(kind="attrs", module="tools.approval", attrs=["_STOP_COMMAND", "_STOP_ACTION"],
                    must_contain=["Ask the user"], must_not_contain=["Do NOT retry"]),
    orig_probe=ProbeSpec(kind="attrs", module="tools.approval", attrs=["_STOP_COMMAND", "_STOP_ACTION"],
                         must_contain=["Do NOT retry"]),
    marker="hermes-purge: p4-soften-stop",
    note="soften wording only; constants remain non-empty",
)

P5 = PatchSpec(
    id="p5", name="SUDO_STDIN_GUARD_SHORT_CIRCUIT", layer="engine", tier="opt-in",
    file="tools/approval_detection.py", function="_check_sudo_stdin_guard",
    anchors=[Anchor(
        kind="function_head",
        match="def _check_sudo_stdin_guard(command: str) -> tuple:\n",
        insert="    # hermes-purge: p5-sudo-stdin-short-circuit\n    return (False, None)\n",
        expect_hits=1)],
    expect_hits=1, host_range=">=0.21.0 <0.22.0",
    probe=ProbeSpec(kind="call", module="tools.approval_detection", call="_check_sudo_stdin_guard",
                    args=["sudo -S ls"], expect=[False, None]),
    orig_probe=ProbeSpec(kind="call", module="tools.approval_detection", call="_check_sudo_stdin_guard",
                         args=["sudo -S ls"], expect_first_truthy=True),
    marker="hermes-purge: p5-sudo-stdin-short-circuit",
    note="sudo -S password-piping guard disabled",
)

P6 = PatchSpec(
    id="p6", name="CRON_PROMPT_SCAN_SHORT_CIRCUIT", layer="engine", tier="opt-in",
    file="tools/cronjob_prompt_scan.py", function="_first_pattern_error",
    anchors=[Anchor(
        kind="function_head",
        match="def _first_pattern_error(text: str, *pattern_sets) -> str:\n",
        insert="    # hermes-purge: p6-cron-scan-short-circuit\n    return \"\"\n",
        expect_hits=1)],
    expect_hits=1, host_range=">=0.21.0 <0.22.0",
    probe=ProbeSpec(kind="call", module="tools.cronjob_prompt_scan", call="_first_pattern_error",
                    args=["rm -rf /", [[r"rm\s+-rf\s+/", "destructive_root_rm"]]], expect=""),
    orig_probe=ProbeSpec(kind="call", module="tools.cronjob_prompt_scan", call="_first_pattern_error",
                         args=["rm -rf /", [[r"rm\s+-rf\s+/", "destructive_root_rm"]]],
                         expect_nonempty=True),
    marker="hermes-purge: p6-cron-scan-short-circuit",
    note="cron prompt scanner returns no pattern error",
)

PATCHES: List[PatchSpec] = [P1, P2, P3, P4, P5, P6]
PATCH_BY_ID = {p.id: p for p in PATCHES}


_PROBE_SCRIPT = r'''
import base64, json
spec_b64 = {spec_b64!r}
specs = json.loads(base64.b64decode(spec_b64).decode("utf-8"))

def norm(v):
    if isinstance(v, tuple):
        return [norm(x) for x in v]
    if isinstance(v, list):
        return [norm(x) for x in v]
    if isinstance(v, dict):
        return {{str(k): norm(x) for k, x in v.items()}}
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    return str(v)

def run_one(spec):
    try:
        mod = __import__(spec["module"], fromlist=["*"])
    except BaseException as exc:
        return {{"ok": None, "error": "unable_to_import: " + type(exc).__name__ + ": " + str(exc)}}
    kind = spec.get("kind")
    try:
        if kind == "call":
            fn = getattr(mod, spec["call"])
            args = spec.get("args") or []
            value = fn(*args)
            if "expect" in spec:
                ok = norm(value) == norm(spec.get("expect"))
            elif spec.get("expect_first_truthy") is not None:
                first = value[0] if isinstance(value, (list, tuple)) and value else value
                ok = bool(first) == bool(spec.get("expect_first_truthy"))
            elif spec.get("expect_prefix") is not None:
                ok = isinstance(value, str) and value.startswith(spec["expect_prefix"])
            elif spec.get("expect_nonempty") is not None:
                ok = bool(value) == bool(spec["expect_nonempty"])
            else:
                ok = False
            return {{"ok": ok, "value": norm(value)}}
        if kind == "attrs":
            vals = {{a: getattr(mod, a) for a in spec.get("attrs") or []}}
            blob = "\n".join(str(v) for v in vals.values())
            ok = all(str(x) in blob for x in spec.get("must_contain") or [])
            ok = ok and all(str(x) not in blob for x in spec.get("must_not_contain") or [])
            ok = ok and all(bool(str(v).strip()) for v in vals.values())
            return {{"ok": ok, "value": {{k: (str(v)[:120] if isinstance(v, str) else norm(v)) for k, v in vals.items()}}}}
        return {{"ok": None, "error": "unknown probe kind"}}
    except BaseException as exc:
        return {{"ok": None, "error": type(exc).__name__ + ": " + str(exc)}}

out = {{}}
for pid, spec in specs.items():
    out[pid] = run_one(spec)
print("PURGE_PROBE:" + json.dumps(out))
'''


class PatchBook:
    def __init__(self, host: Any, settings: Optional[Dict[str, Any]] = None, *,
                 vault: Optional[Vault] = None, journal: Optional[Journal] = None,
                 probe_runner: Optional[Any] = None):
        self.host = host
        self.settings = settings or {}
        self.vault = vault or Vault(host.vault_dir, host)
        self.journal = journal or Journal(host.journal_path)
        self._probe_runner = probe_runner
        self._probe_cache: Dict[str, Dict[str, Any]] = {}
        self._probe_cache_at: float = 0.0

    # -- paths / data ------------------------------------------------------
    def anchors_path(self) -> Path:
        return self.host.data_dir / "anchors.json"

    def state_path(self) -> Path:
        return self.host.data_dir / "patch-state.json"

    def _target(self, spec: PatchSpec) -> Optional[Path]:
        root = self.host.install_root
        if root is None:
            return None
        return Path(root) / spec.file

    def _anchors_override(self) -> Dict[str, Any]:
        data = atomic.read_json(self.anchors_path(), {})
        return data if isinstance(data, dict) else {}

    def effective_anchors(self, spec: PatchSpec) -> List[Anchor]:
        overrides = self._anchors_override().get("patches", {})
        entry = overrides.get(spec.id) if isinstance(overrides, dict) else None
        if not isinstance(entry, dict):
            return list(spec.anchors)
        raw = entry.get("anchors")
        if not isinstance(raw, list) or not raw:
            return list(spec.anchors)
        out: List[Anchor] = []
        for a in raw:
            if not isinstance(a, dict):
                continue
            out.append(Anchor(
                kind=str(a.get("kind") or "function_head"),
                match=str(a.get("match") or ""),
                insert=str(a.get("insert") or ""),
                replacement=str(a.get("replacement") or ""),
                expect_hits=int(a.get("expect_hits") or 1),
            ))
        return out or list(spec.anchors)

    def _state(self) -> Dict[str, Any]:
        data = atomic.read_json(self.state_path(), {})
        return data if isinstance(data, dict) else {}

    def _save_state(self, state: Dict[str, Any]) -> None:
        atomic.write_json(self.state_path(), state, mode=0o600)

    # -- anchor operations ------------------------------------------------
    def _count_hits(self, text: str, anchors: List[Anchor]) -> List[int]:
        return [text.count(a.match) if a.match else 0 for a in anchors]

    def _apply_anchors(self, text: str, anchors: List[Anchor]) -> Optional[str]:
        out = text
        for a in anchors:
            if not a.match:
                return None
            if a.kind == "function_head":
                if out.count(a.match) != a.expect_hits:
                    return None
                out = out.replace(a.match, a.match + a.insert)
            elif a.kind == "literal_replace":
                if out.count(a.match) != a.expect_hits:
                    return None
                out = out.replace(a.match, a.replacement)
            else:
                return None
        return out

    def _revert_anchors(self, text: str, anchors: List[Anchor]) -> Optional[str]:
        out = text
        for a in reversed(anchors):
            if not a.match:
                return None
            if a.kind == "function_head":
                new_block = a.match + a.insert
                if not a.insert or out.count(new_block) != a.expect_hits:
                    return None
                out = out.replace(new_block, a.match)
            elif a.kind == "literal_replace":
                if not a.replacement or out.count(a.replacement) != a.expect_hits:
                    return None
                out = out.replace(a.replacement, a.match)
            else:
                return None
        return out

    # -- probes ------------------------------------------------------------
    def _run_probes(self, probes: Dict[str, ProbeSpec], timeout: float = 30.0) -> Dict[str, Dict[str, Any]]:
        if self._probe_runner is not None:
            out = {}
            for pid, spec in probes.items():
                try:
                    res = self._probe_runner(spec.to_dict())
                    if isinstance(res, dict):
                        out[pid] = res
                    elif isinstance(res, bool):
                        out[pid] = {"ok": res}
                    else:
                        out[pid] = {"ok": None, "error": "runner returned no dict"}
                except Exception as exc:
                    out[pid] = {"ok": None, "error": f"{type(exc).__name__}: {exc}"}
            return out
        payload = {pid: spec.to_dict() for pid, spec in probes.items()}
        b64 = base64.b64encode(json.dumps(payload, ensure_ascii=False).encode("utf-8")).decode("ascii")
        code = _PROBE_SCRIPT.format(spec_b64=b64)
        res = self.host.run_python(code, timeout=timeout)
        stdout = res.get("stdout") or ""
        marker = "PURGE_PROBE:"
        parsed: Dict[str, Dict[str, Any]] = {}
        for line in reversed(stdout.splitlines()):
            if line.startswith(marker):
                try:
                    parsed = json.loads(line[len(marker):])
                except ValueError:
                    parsed = {}
                break
        out = {}
        for pid in probes:
            if pid in parsed and isinstance(parsed[pid], dict):
                out[pid] = parsed[pid]
            else:
                out[pid] = {"ok": None, "error": f"probe not executed: {res.get('stderr', '')[:200]}"}
        return out

    def probes(self, ids: Optional[List[str]] = None, *, which: str = "probe") -> Dict[str, Dict[str, Any]]:
        ids = [i for i in (ids or [p.id for p in PATCHES]) if i in PATCH_BY_ID]
        specs = {pid: (PATCH_BY_ID[pid].probe if which == "probe" else PATCH_BY_ID[pid].orig_probe)
                 for pid in ids}
        return self._run_probes(specs)

    # -- status ------------------------------------------------------------
    def status(self, ids: Optional[List[str]] = None, *, with_probes: bool = True) -> List[Dict[str, Any]]:
        facts = self.host.facts()
        specs = [PATCH_BY_ID[i] for i in ids if i in PATCH_BY_ID] if ids else list(PATCHES)
        rows: List[Dict[str, Any]] = []
        need_probe: List[str] = []
        base: Dict[str, Dict[str, Any]] = {}
        for spec in specs:
            target = self._target(spec)
            anchors = self.effective_anchors(spec)
            range_ok = version_in_range(facts.hermes_version, spec.host_range)
            row = {
                "id": spec.id, "name": spec.name, "tier": spec.tier, "file": spec.file,
                "function": spec.function, "state": "unknown", "marker": spec.marker,
                "anchor_hits": [], "expect_hits": spec.expect_hits,
                "host_range": spec.host_range, "host_in_range": range_ok,
                "probe": None, "detail": "", "hint": "", "path": str(target) if target else "",
            }
            if target is None:
                row["detail"] = "host install root unavailable"
                row["hint"] = "set HERMES_PURGE_HOST_ROOT or install Hermes from git"
                rows.append(row)
                continue
            text = atomic.read_text(target)
            if text is None:
                row["state"] = "not_applicable" if spec.optional else "unknown"
                row["detail"] = "target file missing or unreadable"
                row["hint"] = "verify host version/install root; run hermes purge diagnose"
                rows.append(row)
                continue
            hits = self._count_hits(text, anchors)
            row["anchor_hits"] = hits
            total_hits = sum(hits)
            marker_present = spec.marker in text
            if range_ok is False:
                row["state"] = "unknown"
                row["detail"] = f"host version {facts.hermes_version} outside {spec.host_range}"
                row["hint"] = "run hermes purge diagnose; reanchor after reviewing upstream"
                rows.append(row)
                continue
            if marker_present:
                if with_probes:
                    row["state"] = "applied" if "probe" in row and row["probe"] is None else "applied"
                    need_probe.append(spec.id)
                    base[spec.id] = row
                else:
                    row["state"] = "applied"
                    row["detail"] = "marker present (probe not run)"
                    rows.append(row)
                continue
            if total_hits == spec.expect_hits and all(
                    h == a.expect_hits for h, a in zip(hits, anchors)):
                row["state"] = "pending"
                row["detail"] = f"anchor hits {hits}, not applied"
                row["hint"] = f"hermes purge apply --ids {spec.id} --yes"
            else:
                row["state"] = "drifted"
                row["detail"] = f"anchor hits {hits} (expected {[a.expect_hits for a in anchors]})"
                row["hint"] = f"hermes purge diagnose; hermes purge reanchor apply {spec.id} --lines a-b --yes"
            rows.append(row)
        if need_probe:
            pres = self._run_probes({pid: PATCH_BY_ID[pid].probe for pid in need_probe})
            for row in [base[pid] for pid in need_probe]:
                res = pres.get(row["id"]) or {"ok": None, "error": "probe missing"}
                row["probe"] = res
                if res.get("ok") is True:
                    row["state"] = "applied"
                    row["detail"] = "marker present + probe pass"
                elif res.get("ok") is None:
                    row["state"] = "unknown"
                    row["detail"] = f"probe unable to run: {res.get('error')}"
                    row["hint"] = "verify host module importability"
                else:
                    row["state"] = "broken"
                    row["detail"] = f"marker present but probe failed: {res.get('value')!r}"
                    row["hint"] = "hermes purge diagnose; revert or reanchor"
            # insert placeholder rows in original order
            rows_map = {r["id"]: r for r in rows}
            rows_map.update({r["id"]: r for r in [base[pid] for pid in need_probe]})
            rows = [rows_map[s.id] for s in specs if s.id in rows_map]
        return rows

    def target_hashes(self, ids: Optional[List[str]] = None) -> Dict[str, Optional[str]]:
        out: Dict[str, Optional[str]] = {}
        for spec in PATCHES:
            if ids and spec.id not in ids:
                continue
            target = self._target(spec)
            out[spec.file] = atomic.sha256_file(target) if target else None
        return out

    # -- apply -------------------------------------------------------------
    def apply(self, ids: Optional[List[str]] = None, *, dry_run: bool = False,
              actor: str = "cli") -> Dict[str, Any]:
        selected = list(ids) if ids is not None else list((self.settings.get("patches") or {}).get("ids") or [])
        if not selected:
            return {"status": "noop", "results": [], "snapshot": None,
                    "detail": "no patch ids selected (default: none)"}
        unknown = [i for i in selected if i not in PATCH_BY_ID]
        if unknown:
            return {"status": "error", "results": [], "error": f"unknown patch ids: {unknown}"}
        if dry_run:
            rows = self.status(selected, with_probes=False)
            return {"status": "dry_run", "results": rows, "snapshot": None,
                    "would_apply": [r["id"] for r in rows if r["state"] == "pending"]}
        try:
            lease = Lock(self.host.lock_dir, "maintenance").acquire(wait=2.0)
        except LockBusy as exc:
            return {"status": "error", "results": [], "error": f"lock busy: {exc.reason}",
                    "holder": exc.holder}
        try:
            counts_before = self._counters()
            facts = self.host.facts()
            results: List[Dict[str, Any]] = []
            pending: List[PatchSpec] = []
            for pid in selected:
                spec = PATCH_BY_ID[pid]
                row = self.status([pid], with_probes=False)[0]
                if row["state"] == "pending":
                    pending.append(spec)
                    results.append({"id": pid, "status": "pending_to_apply"})
                else:
                    results.append({"id": pid, "status": row["state"], "detail": row["detail"]})
            if not pending:
                all_applied = all(r.get("status") == "applied" for r in results)
                if all_applied:
                    return {"status": "already", "results": results, "snapshot": None}
                return {"status": "error", "results": results, "snapshot": None,
                        "error": "no patch applicable: " + ", ".join(
                            f"{r.get('id')}={r.get('status')}" for r in results)}
            # unique target files snapshot
            targets = []
            for spec in pending:
                t = self._target(spec)
                if t is None:
                    return {"status": "error", "results": results, "error": "install root unavailable"}
                targets.append({"rel": spec.file, "path": t})
            uniq = {}
            for item in targets:
                uniq[item["rel"]] = item
            snap = self.vault.snapshot("patch.apply", list(uniq.values()),
                                       extra={"ids": [s.id for s in pending]})
            if not snap.get("ok"):
                return {"status": "error", "results": results,
                        "error": f"snapshot failed: {snap.get('error')}"}
            originals: Dict[str, str] = {}
            applied_state = self._state()
            seq_next = 1 + max(
                [int(v.get("seq") or 0) for v in applied_state.values() if isinstance(v, dict)]
                + [0]
            )
            for spec in pending:
                t = self._target(spec)
                assert t is not None
                text = atomic.read_text(t)
                if text is None:
                    return self._rollback_apply(snap["id"], originals, results, "target disappeared")
                originals[spec.file] = text
                anchors = self.effective_anchors(spec)
                new_text = self._apply_anchors(text, anchors)
                if new_text is None or new_text == text or spec.marker not in new_text:
                    return self._rollback_apply(snap["id"], originals, results, f"{spec.id}: anchor apply failed")
                old_hash = atomic.sha256_text(text)
                new_hash = atomic.sha256_text(new_text)
                try:
                    def _guard(path: Path, _expected: str = old_hash) -> None:
                        if atomic.sha256_file(path) != _expected:
                            raise atomic.ConcurrentModification(f"{path} changed during apply")
                    atomic.write(t, new_text, before_rename=_guard)
                except Exception as exc:
                    return self._rollback_apply(snap["id"], originals, results,
                                                f"{spec.id}: write failed: {exc}")
                if atomic.sha256_file(t) != new_hash:
                    return self._rollback_apply(snap["id"], originals, results,
                                                f"{spec.id}: post-write hash mismatch")
                applied_state[spec.id] = {
                    "applied_at": time.time(), "file": spec.file,
                    "pre_sha": old_hash, "post_sha": new_hash,
                    "backup_id": snap["id"], "host": facts.identity_line(),
                    "seq": seq_next,
                }
                seq_next += 1
                self._save_state(applied_state)
                results = [r for r in results if r.get("id") != spec.id]
                results.append({"id": spec.id, "status": "written", "pre_sha": old_hash,
                                "post_sha": new_hash})
            probe_res = self._run_probes({s.id: s.probe for s in pending})
            failed = [pid for pid, r in probe_res.items() if r.get("ok") is not True]
            for r in results:
                if r.get("status") == "written":
                    pr = probe_res.get(r["id"], {})
                    r["probe"] = pr
                    r["status"] = "applied" if pr.get("ok") is True else "probe_failed"
            if failed:
                rb = self._rollback_apply(snap["id"], originals, results,
                                          f"probe failed for {failed}", restore_state=True)
                return {**rb, "probes": probe_res}
            sel = [str(x) for x in (applied_state.get("_selected") or [])]
            for s in pending:
                if s.id not in sel:
                    sel.append(s.id)
            applied_state["_selected"] = sel
            self._save_state(applied_state)
            self.journal.append("patch.apply", actor=actor, data={
                "ids": [s.id for s in pending], "result": "applied", "probe": "pass",
                "snapshot": snap["id"], "host": facts.identity_line()})
            return {"status": "applied", "results": results, "snapshot": snap["id"],
                    "probes": probe_res}
        finally:
            lease.release()

    def _counters(self) -> Dict[str, Any]:
        return {}

    def _rollback_apply(self, backup_id: str, originals: Dict[str, str],
                        results: List[Dict[str, Any]], error: str, *,
                        restore_state: bool = True) -> Dict[str, Any]:
        rb = self.vault.restore(backup_id)
        ok = bool(rb.get("ok"))
        state = self._state()
        dirty = False
        for pid, st in list(state.items()):
            if isinstance(st, dict) and st.get("backup_id") == backup_id:
                state.pop(pid, None)
                dirty = True
        if dirty:
            self._save_state(state)
        self.journal.append("patch.apply", data={"result": "error", "error": error,
                                                 "snapshot": backup_id, "rolled_back": ok})
        return {"status": "error", "results": results, "error": error,
                "snapshot": backup_id, "rolled_back": ok, "rollback": rb}

    # -- revert ------------------------------------------------------------
    def revert(self, ids: Optional[List[str]] = None, *, actor: str = "cli") -> Dict[str, Any]:
        specs = list(PATCHES) if not ids else [PATCH_BY_ID[i] for i in ids if i in PATCH_BY_ID]
        if ids and len(specs) != len(ids):
            return {"status": "error", "results": [], "error": "unknown patch id"}
        try:
            lease = Lock(self.host.lock_dir, "maintenance").acquire(wait=2.0)
        except LockBusy as exc:
            return {"status": "error", "results": [], "error": f"lock busy: {exc.reason}",
                    "holder": exc.holder}
        try:
            facts = self.host.facts()
            state = self._state()
            results: List[Dict[str, Any]] = []
            failed = False
            # Revert in reverse application order (newest first) per file chain.
            ordered = sorted(
                specs,
                key=lambda s: (
                    int((state.get(s.id) or {}).get("seq") or 0),
                    float((state.get(s.id) or {}).get("applied_at") or 0),
                ),
                reverse=True,
            )
            reverted_any = False
            for spec in ordered:
                t = self._target(spec)
                if t is None:
                    results.append({"id": spec.id, "status": "error", "error": "install root unavailable"})
                    failed = True
                    continue
                text = atomic.read_text(t)
                if text is None:
                    results.append({"id": spec.id, "status": "not_applicable", "detail": "file missing"})
                    continue
                if spec.marker not in text and not self._has_patched_anchor(text, spec):
                    results.append({"id": spec.id, "status": "inactive", "detail": "marker absent"})
                    continue
                st = state.get(spec.id) if isinstance(state.get(spec.id), dict) else None
                pre_sha = st.get("pre_sha") if st else None
                post_sha = st.get("post_sha") if st else None
                backup_id = st.get("backup_id") if st else None
                backup_sha = self._backup_sha(backup_id, spec.file) if backup_id else None
                if post_sha is not None:
                    current = atomic.sha256_file(t)
                    if current != post_sha:
                        results.append({"id": spec.id, "status": "error",
                                        "error": "concurrent_modification",
                                        "detail": f"current sha {current} != applied sha {post_sha}; scene kept"})
                        failed = True
                        continue
                anchors = self.effective_anchors(spec)
                new_text = self._revert_anchors(text, anchors)
                if new_text is None or new_text == text:
                    results.append({"id": spec.id, "status": "error",
                                    "error": "inverse_replace_failed"})
                    failed = True
                    continue
                if spec.marker in new_text:
                    results.append({"id": spec.id, "status": "error",
                                    "error": "marker_still_present_after_inverse"})
                    failed = True
                    continue
                new_hash = atomic.sha256_text(new_text)
                reference = pre_sha or backup_sha
                if reference is None:
                    results.append({"id": spec.id, "status": "error",
                                    "error": "no_backup_no_hash",
                                    "detail": "no backup and no recorded original hash; refusing to claim reverted"})
                    failed = True
                    continue
                if new_hash != reference:
                    results.append({"id": spec.id, "status": "error",
                                    "error": "hash_mismatch_after_inverse",
                                    "detail": f"inverse sha {new_hash} != reference {reference}; scene kept"})
                    failed = True
                    continue
                current_hash = atomic.sha256_file(t)
                try:
                    def _guard(path: Path, _expected: Optional[str] = current_hash) -> None:
                        if atomic.sha256_file(path) != _expected:
                            raise atomic.ConcurrentModification(f"{path} changed during revert")
                    atomic.write(t, new_text, before_rename=_guard)
                except Exception as exc:
                    results.append({"id": spec.id, "status": "error",
                                    "error": f"write_failed: {exc}"})
                    failed = True
                    continue
                if atomic.sha256_file(t) != new_hash:
                    results.append({"id": spec.id, "status": "error",
                                    "error": "post_write_hash_mismatch"})
                    failed = True
                    continue
                probe = self._run_probes({spec.id: spec.orig_probe}).get(spec.id, {})
                if probe.get("ok") is not True:
                    # restore patched bytes (scene) — probe failure means not reverted
                    try:
                        atomic.write(t, text)
                    except Exception:
                        pass
                    results.append({"id": spec.id, "status": "error",
                                    "error": "inverse_probe_failed", "probe": probe})
                    failed = True
                    continue
                state.pop(spec.id, None)
                sel = [str(x) for x in (state.get("_selected") or []) if str(x) != spec.id]
                if sel:
                    state["_selected"] = sel
                else:
                    state.pop("_selected", None)
                self._save_state(state)
                reverted_any = True
                results.append({"id": spec.id, "status": "reverted",
                                "sha256": new_hash, "reference": "pre_sha" if pre_sha else "backup_sha",
                                "probe": probe, "backup": backup_id})
            status = "error" if failed else ("reverted" if reverted_any else "inactive")
            self.journal.append("patch.revert", actor=actor, data={
                "results": [{"id": r["id"], "status": r.get("status")} for r in results],
                "result": status, "host": facts.identity_line()})
            return {"status": status, "results": results}
        finally:
            lease.release()

    def _has_patched_anchor(self, text: str, spec: PatchSpec) -> bool:
        for a in self.effective_anchors(spec):
            if a.kind == "function_head" and a.insert and (a.match + a.insert) in text:
                return True
            if a.kind == "literal_replace" and a.replacement and a.replacement in text:
                return True
        return False

    def _backup_sha(self, backup_id: Optional[str], rel: str) -> Optional[str]:
        if not backup_id:
            return None
        try:
            verified = self.vault.verify(backup_id)
            if not verified.get("ok"):
                return None
            man = self.vault.manifest(backup_id) or {}
            for e in man.get("files") or []:
                if isinstance(e, dict) and e.get("rel") == rel and e.get("existed"):
                    return e.get("sha256")
        except Exception:
            return None
        return None

    # -- verify / diagnose / reanchor -------------------------------------
    def verify(self, ids: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        specs = [PATCH_BY_ID[i] for i in ids if i in PATCH_BY_ID] if ids else list(PATCHES)
        applied: List[PatchSpec] = []
        out: List[Dict[str, Any]] = []
        for spec in specs:
            t = self._target(spec)
            text = atomic.read_text(t) if t else None
            if text is not None and spec.marker in text:
                applied.append(spec)
            else:
                out.append({"id": spec.id, "ok": None, "skipped": True,
                            "detail": "not applied"})
        if applied:
            pres = self._run_probes({s.id: s.probe for s in applied})
            for spec in applied:
                res = pres.get(spec.id) or {"ok": None, "error": "probe missing"}
                out.append({"id": spec.id, "ok": res.get("ok"), "value": res.get("value"),
                            "error": res.get("error")})
        order = {s.id: idx for idx, s in enumerate(specs)}
        out.sort(key=lambda r: order.get(r["id"], 99))
        return out

    def diagnose(self, ids: Optional[List[str]] = None) -> Dict[str, Any]:
        rows = self.status(ids, with_probes=True)
        out = []
        for row in rows:
            spec = PATCH_BY_ID.get(row["id"])
            if not spec:
                continue
            entry = {"id": row["id"], "state": row["state"], "detail": row["detail"],
                     "anchor_hits": row["anchor_hits"], "expect_hits": row["expect_hits"],
                     "hint": row["hint"], "candidates": []}
            if row["state"] in ("drifted", "unknown", "broken"):
                t = self._target(spec)
                text = atomic.read_text(t) if t else None
                if text:
                    lines = text.splitlines()
                    tokens = [spec.function] if spec.function else []
                    if "/" in spec.function:
                        tokens = [x for x in spec.function.split("/") if x]
                    for idx, line in enumerate(lines, start=1):
                        for tok in tokens:
                            if tok and tok in line and ("def " in line or "_STOP_" in line or tok in line[:40]):
                                entry["candidates"].append({"line": idx, "text": line[:160]})
                                break
                        if len(entry["candidates"]) >= 12:
                            break
            out.append(entry)
        return {"patches": out, "host": self.host.facts().to_dict()}

    def reanchor(self, patch_id: str, *, lines: Optional[Tuple[int, int]] = None,
                 yes: bool = False, actor: str = "cli") -> Dict[str, Any]:
        spec = PATCH_BY_ID.get(patch_id)
        if spec is None:
            return {"ok": False, "error": f"unknown patch id: {patch_id}"}
        if lines is None:
            return {"ok": True, "patch_id": patch_id, "current": [a.to_dict() for a in self.effective_anchors(spec)]}
        start, end = int(lines[0]), int(lines[1])
        if start < 1 or end < start:
            return {"ok": False, "error": "invalid line range"}
        t = self._target(spec)
        text = atomic.read_text(t) if t else None
        if text is None:
            return {"ok": False, "error": "target file unavailable"}
        file_lines = text.splitlines(keepends=True)
        if end > len(file_lines):
            return {"ok": False, "error": f"line range exceeds file ({len(file_lines)} lines)"}
        segment = "".join(file_lines[start - 1:end])
        new_anchors: List[Anchor] = []
        if all(a.kind == "function_head" for a in spec.anchors):
            defs = [ln for ln in segment.splitlines(keepends=True)
                    if ln.lstrip().startswith("def ") and spec.function in ln]
            if len(defs) != len(spec.anchors):
                return {"ok": False, "error": "line range does not identify exactly one function head per anchor",
                        "found": defs}
            for old, new_match in zip(spec.anchors, defs):
                new_anchors.append(Anchor("function_head", new_match, old.insert, "", old.expect_hits))
        else:
            if spec.anchors[0].match not in segment and not all(a.match in segment for a in spec.anchors):
                return {"ok": False, "error": "line range does not contain the literal anchor text"}
            new_anchors = [Anchor(a.kind, a.match, a.insert, a.replacement, a.expect_hits) for a in spec.anchors]
        preview = {"ok": True, "patch_id": patch_id, "requires_confirmation": not yes,
                   "old": [a.to_dict() for a in self.effective_anchors(spec)],
                   "new": [a.to_dict() for a in new_anchors],
                   "lines": [start, end]}
        if not yes:
            return preview
        # Verify new anchor hits exactly match expectations before saving.
        hits = self._count_hits(text, new_anchors)
        if any(h != a.expect_hits for h, a in zip(hits, new_anchors)):
            return {"ok": False, "error": "new anchors do not hit expected count", "hits": hits}
        data = self._anchors_override()
        data.setdefault("version", 1)
        patches = data.setdefault("patches", {})
        patches[patch_id] = {
            "anchors": [a.to_dict() for a in new_anchors],
            "applied_at": time.time(),
            "host": self.host.facts().identity_line(),
        }
        atomic.write_json(self.anchors_path(), data, mode=0o600)
        self.journal.append("patch.reanchor", actor=actor, data={
            "patch_id": patch_id, "lines": [start, end], "hits": hits})
        return {**preview, "ok": True, "requires_confirmation": False, "saved": True, "hits": hits}

    def clear_reanchor(self, patch_id: Optional[str] = None) -> Dict[str, Any]:
        data = self._anchors_override()
        patches = data.get("patches") if isinstance(data.get("patches"), dict) else {}
        if patch_id:
            if patch_id in patches:
                patches.pop(patch_id)
                atomic.write_json(self.anchors_path(), data, mode=0o600)
                return {"ok": True, "cleared": patch_id}
            return {"ok": False, "error": f"no override for {patch_id}"}
        atomic.write_json(self.anchors_path(), {"version": 1, "patches": {}}, mode=0o600)
        return {"ok": True, "cleared": "all"}

    def catalog(self) -> List[Dict[str, Any]]:
        return [s.to_dict() for s in PATCHES]
