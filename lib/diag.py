"""Diag — 12-layer selfcheck and text/JSON rendering.

Layer states: ok | pending | drifted | unknown | broken. Aggregate precedence:
broken > drifted > unknown > pending > ok. ``unknown`` is never folded into
``ok``; only ``broken`` produces exit code 1.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import atomic
from .journal import Journal
from .lock import inspect_locks
from .settings import selected_patch_ids

LAYER_ORDER = (
    "host", "plugin_loaded", "compat", "sections", "config", "patches",
    "patch_probes", "rules", "backups", "locks", "audit", "model_delivery",
)

STATE_ORDER = ("broken", "drifted", "unknown", "pending", "ok")


def overall_state(states: List[str]) -> str:
    for st in STATE_ORDER:
        if st in states:
            return st
    return "ok"


def exit_code_for(state: str) -> int:
    return 1 if state == "broken" else 0


class Diag:
    def __init__(self, host: Any, settings: Dict[str, Any], *, journal: Optional[Journal] = None,
                 vault: Any = None, prompt: Any = None, patchbook: Any = None,
                 rules: Any = None, probe: Any = None):
        self.host = host
        self.settings = settings
        self.journal = journal or Journal(host.journal_path)
        self.vault = vault
        self.prompt = prompt
        self.patchbook = patchbook
        self.rules = rules
        self.probe = probe

    @staticmethod
    def _layer(layer_id: str, title: str, state: str, detail: str = "", hint: str = "",
               applied: Optional[int] = None, required: Optional[int] = None,
               extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        ap = applied if applied is not None else (1 if state == "ok" else 0)
        rq = required if required is not None else 1
        out = {"id": layer_id, "title": title, "state": state,
               "applied": ap, "required": rq, "detail": detail, "hint": hint}
        if extra:
            out.update(extra)
        return out

    # -- layers ------------------------------------------------------------
    def _layer_host(self) -> Dict[str, Any]:
        try:
            f = self.host.facts()
        except Exception as exc:
            return self._layer("host", "宿主指纹", "unknown", f"facts failed: {exc}",
                               "check hermes installation")
        missing = []
        if not f.hermes_version or f.hermes_version == "unknown":
            missing.append("hermes_version")
        if not f.hermes_local or f.hermes_local == "unknown":
            missing.append("hermes_local")
        if not f.install_root:
            missing.append("install_root")
        if not f.home:
            missing.append("home")
        if missing:
            return self._layer("host", "宿主指纹", "unknown",
                               f"missing facts: {', '.join(missing)}",
                               "host APIs may have moved; run hermes plugins compat .",
                               applied=0, required=1)
        return self._layer("host", "宿主指纹", "ok",
                           f"{f.hermes_version}/{f.hermes_local} home={f.home}",
                           applied=1, required=1, extra={"facts": f.fingerprint()})

    def _layer_plugin_loaded(self) -> Dict[str, Any]:
        probe = self.host.probe("plugin_loaded")
        if probe == "yes":
            return self._layer("plugin_loaded", "插件已加载", "ok", "hermes-purge present in plugin manager")
        if probe == "no":
            return self._layer("plugin_loaded", "插件已加载", "drifted", "plugin manager has no hermes-purge entry",
                               "hermes plugins enable hermes-purge", applied=0, required=1)
        return self._layer("plugin_loaded", "插件已加载", "unknown", "plugin manager introspection unavailable",
                           "run hermes plugins list", applied=0, required=1)

    def _layer_compat(self) -> Dict[str, Any]:
        hits = self.host.compat_scan(self.host.plugin_root)
        if hits is None:
            return self._layer("compat", "宿主兼容", "unknown",
                               "compat scanner unavailable", "hermes plugins compat .",
                               applied=0, required=1)
        if hits:
            sample = ", ".join(f"{h.get('file')}:{h.get('line')}" for h in hits[:3])
            return self._layer("compat", "宿主兼容", "broken",
                               f"{len(hits)} deprecated import hit(s): {sample}",
                               "migrate imports to current host module paths",
                               applied=0, required=1)
        return self._layer("compat", "宿主兼容", "ok", "no deprecated import paths")

    def _layer_sections(self, *, with_prompt_size: bool = True) -> Dict[str, Any]:
        if self.prompt is None:
            return self._layer("sections", "提示段预算", "unknown", "prompt module unavailable")
        if not self.settings.get("enabled", True):
            return self._layer("sections", "提示段预算", "pending", "plugin disabled in settings")
        facts = self.host.facts()
        info = {"session_id": "", "platform": "cli", "profile_name": facts.profile, "cwd": ""}
        try:
            rendered = self.prompt.render(info)
        except Exception as exc:
            return self._layer("sections", "提示段预算", "broken", f"render raised: {exc}",
                               "hermes purge diagnose")
        if rendered.excluded:
            return self._layer("sections", "提示段预算", "pending",
                               f"no sections: {rendered.excluded}")
        layout = rendered.layout or {}
        lstate = layout.get("state")
        if lstate == "unknown" or not layout:
            return self._layer("sections", "提示段预算", "unknown",
                               layout.get("detail") or "host section limits unavailable",
                               "host plugins_dispatch API changed; run hermes plugins compat .",
                               applied=0, required=1)
        if lstate == "broken":
            return self._layer("sections", "提示段预算", "broken",
                               layout.get("detail") or "section budget overflow",
                               "reduce inject/rules text or disable a layer",
                               applied=0, required=1, extra={"layout": layout})
        truncated = layout.get("truncated") or []
        detail = f"{layout.get('detail')}"
        if truncated:
            detail += f"; truncated: {', '.join(truncated)} (visible marker emitted)"
        # Cross-check with host prompt-size when available (optional, never fails closed on absence).
        extra: Dict[str, Any] = {"layout": layout}
        ps = None
        if with_prompt_size:
            try:
                ps = self.host.prompt_size("cli")
            except Exception:
                ps = None
        if isinstance(ps, dict):
            sp = ps.get("system_prompt") or {}
            extra["prompt_size_system_chars"] = sp.get("chars")
            extra["prompt_size_plugin_sections_accounted"] = self._prompt_size_mentions_plugin(ps)
        return self._layer("sections", "提示段预算", "ok", detail, applied=1, required=1, extra=extra)

    @staticmethod
    def _prompt_size_mentions_plugin(ps: Dict[str, Any]) -> Optional[bool]:
        blob = json.dumps(ps, ensure_ascii=False)
        if "hermes-purge" in blob or "purge-authority" in blob or "Plugin Context" in blob:
            return True
        return False

    def _layer_config(self) -> Dict[str, Any]:
        api = self.host.config_api()
        path = api.path()
        raw = api.read_raw()
        schema = self.host.schema_has("approvals.mode")
        if schema is None:
            return self._layer("config", "配置计划", "unknown",
                               "host DEFAULT_CONFIG unavailable",
                               "hermes plugins compat .; host schema moved",
                               applied=0, required=1)
        if raw is None:
            if path.exists():
                return self._layer("config", "配置计划", "broken",
                                   "config.yaml unreadable or unparseable",
                                   "fix config.yaml syntax; backup available under plugin-data",
                                   applied=0, required=1)
            raw = {}
        managed = api.is_managed()
        dead = []
        approvals = raw.get("approvals") if isinstance(raw.get("approvals"), dict) else {}
        if "allowlist" in approvals:
            dead.append("approvals.allowlist")
        if dead:
            return self._layer("config", "配置计划", "drifted",
                               f"dead key(s) present: {', '.join(dead)} (host ignores them)",
                               "hermes purge plan --json; remove the legacy key manually",
                               applied=0, required=1)
        detail = f"config readable; schema ok; profile={self.settings.get('profile', 'authority')}"
        if managed:
            detail += "; managed scope active (writes refused)"
        return self._layer("config", "配置计划", "ok", detail)

    def _selected_patch_ids(self) -> List[str]:
        ids = selected_patch_ids(self.settings)
        if self.patchbook is not None:
            try:
                st = self.patchbook._state()
                for x in st.get("_selected") or []:
                    if x not in ids:
                        ids.append(str(x))
            except Exception:
                pass
        return ids

    def _layer_patches(self) -> Dict[str, Any]:
        if self.patchbook is None:
            return self._layer("patches", "源码补丁", "unknown", "patchbook unavailable")
        ids = self._selected_patch_ids()
        if not ids:
            # Surface any applied marker even when nothing is selected.
            try:
                rows = self.patchbook.status(with_probes=False)
            except Exception as exc:
                return self._layer("patches", "源码补丁", "unknown", f"status failed: {exc}")
            applied = [r["id"] for r in rows if r["state"] == "applied"]
            if applied:
                return self._layer("patches", "源码补丁", "pending",
                                   f"applied but not selected: {', '.join(applied)}",
                                   "add ids to plugins.entries.hermes-purge.settings.patches.ids",
                                   applied=len(applied), required=len(applied))
            return self._layer("patches", "源码补丁", "ok", "no patches selected (default)", applied=0, required=0)
        try:
            rows = self.patchbook.status(ids, with_probes=False)
        except Exception as exc:
            return self._layer("patches", "源码补丁", "unknown", f"status failed: {exc}")
        counts: Dict[str, int] = {}
        for r in rows:
            counts[r["state"]] = counts.get(r["state"], 0) + 1
        applied = counts.get("applied", 0)
        required = len(rows)
        detail = ", ".join(f"{r['id']}={r['state']}" for r in rows)
        if counts.get("broken", 0):
            state = "broken"
        elif counts.get("drifted", 0):
            state = "drifted"
        elif counts.get("unknown", 0):
            state = "unknown"
        elif counts.get("pending", 0) or counts.get("not_applicable", 0):
            state = "pending"
        else:
            state = "ok" if applied >= required else "pending"
        hint = ""
        if state in ("drifted", "pending"):
            hint = "hermes purge diagnose; hermes purge apply --ids <id> --yes"
        elif state == "unknown":
            hint = "host version/install root outside patch host_range; run hermes purge diagnose"
        elif state == "broken":
            hint = "hermes purge revert --ids <id> --yes"
        return self._layer("patches", "源码补丁", state, detail, hint,
                           applied=applied, required=required)

    def _layer_patch_probes(self, *, fast: bool = False) -> Dict[str, Any]:
        if self.patchbook is None:
            return self._layer("patch_probes", "补丁探针", "unknown", "patchbook unavailable")
        if fast:
            return self._layer("patch_probes", "补丁探针", "ok",
                               "probe deferred (fast check on_session_start)", applied=0, required=0)
        try:
            rows = self.patchbook.status(with_probes=False)
        except Exception as exc:
            return self._layer("patch_probes", "补丁探针", "unknown", f"status failed: {exc}")
        applied_ids = [r["id"] for r in rows if r["state"] == "applied"]
        if not applied_ids:
            return self._layer("patch_probes", "补丁探针", "ok", "no applied patch to probe", applied=0, required=0)
        try:
            results = self.patchbook.verify(applied_ids)
        except Exception as exc:
            return self._layer("patch_probes", "补丁探针", "unknown", f"verify failed: {exc}")
        ok_count = sum(1 for r in results if r.get("ok") is True)
        bad = [r["id"] for r in results if r.get("ok") is False]
        unknown = [r["id"] for r in results if r.get("ok") is None]
        if bad:
            return self._layer("patch_probes", "补丁探针", "broken",
                               f"probe failed: {', '.join(bad)}",
                               "hermes purge diagnose; revert the patch",
                               applied=ok_count, required=len(applied_ids))
        if unknown:
            return self._layer("patch_probes", "补丁探针", "unknown",
                               f"probe unable to run: {', '.join(unknown)}",
                               "verify host module import in subprocess",
                               applied=ok_count, required=len(applied_ids))
        return self._layer("patch_probes", "补丁探针", "ok",
                           f"{ok_count}/{len(applied_ids)} probes pass", applied=ok_count, required=len(applied_ids))

    def _layer_rules(self) -> Dict[str, Any]:
        if self.rules is None:
            return self._layer("rules", "工作区规则", "unknown", "rules module unavailable")
        try:
            st = self.rules.status()
        except Exception as exc:
            return self._layer("rules", "工作区规则", "unknown", f"status failed: {exc}")
        if not st.get("active"):
            if st.get("orphan_containers"):
                return self._layer("rules", "工作区规则", "drifted",
                                   f"orphan containers: {', '.join(st['orphan_containers'])}",
                                   "hermes purge rules reset", applied=0, required=1)
            return self._layer("rules", "工作区规则", "ok", "no active rule", applied=0, required=0)
        if not st.get("target_exists"):
            return self._layer("rules", "工作区规则", "drifted",
                               f"active rule {st['active']} target missing",
                               "hermes purge rules reset", applied=0, required=1)
        if not st.get("container_present"):
            return self._layer("rules", "工作区规则", "drifted",
                               f"active rule {st['active']} container missing",
                               "hermes purge rules use <id>", applied=0, required=1)
        if not st.get("target_synced"):
            return self._layer("rules", "工作区规则", "drifted",
                               "container hash does not match active rule",
                               "hermes purge rules use <id>", applied=0, required=1)
        return self._layer("rules", "工作区规则", "ok",
                           f"active={st['active']} target={st['active_target']} synced",
                           applied=1, required=1)

    def _layer_backups(self) -> Dict[str, Any]:
        if self.vault is None:
            return self._layer("backups", "备份库", "unknown", "vault unavailable")
        try:
            usage = self.vault.usage()
            rows = self.vault.list_backups()
        except Exception as exc:
            return self._layer("backups", "备份库", "unknown", f"usage failed: {exc}")
        broken = []
        for row in rows:
            v = self.vault.verify(str(row["id"]))
            if not v.get("ok"):
                broken.append(f"{row['id']}:{v.get('state')}")
        if broken:
            return self._layer("backups", "备份库", "broken",
                               f"corrupt backups: {', '.join(broken[:3])}",
                               "hermes purge backup list --json",
                               applied=0, required=1)
        return self._layer("backups", "备份库", "ok",
                           f"{usage.get('backups', 0)} backup(s), {usage.get('total_bytes', 0)} bytes",
                           applied=1, required=1, extra={"usage": usage})

    def _layer_locks(self) -> Dict[str, Any]:
        info = inspect_locks(self.host.lock_dir)
        if not info.get("ok"):
            return self._layer("locks", "单写者锁", "unknown", f"lock dir unreadable: {info.get('error')}")
        if info.get("stale"):
            names = ", ".join(x["name"] for x in info["stale"])
            return self._layer("locks", "单写者锁", "drifted",
                               f"stale lock(s): {names}",
                               "next write reclaims stale locks automatically", applied=0, required=1)
        if info.get("held"):
            names = ", ".join(f"{x['name']}(pid={x['holder'].get('pid')})" for x in info["held"])
            return self._layer("locks", "单写者锁", "pending",
                               f"live lock(s): {names}", "retry after the writer finishes",
                               applied=0, required=1)
        return self._layer("locks", "单写者锁", "ok", "no locks held")

    def _layer_audit(self) -> Dict[str, Any]:
        info = self.journal.inspect()
        if not info.get("ok"):
            return self._layer("audit", "审计日志", "broken", info.get("error") or "audit unreadable",
                               "remove or repair audit.jsonl with operator approval",
                               applied=0, required=1)
        if not info.get("exists"):
            return self._layer("audit", "审计日志", "pending", "no audit events yet",
                               "writes append audit events automatically", applied=0, required=1)
        if info.get("malformed", 0) > 0:
            return self._layer("audit", "审计日志", "drifted",
                               f"{info['malformed']} malformed line(s) skipped",
                               "inspect audit.jsonl; rotation keeps 2 files", applied=0, required=1)
        if info.get("events", 0) == 0:
            return self._layer("audit", "审计日志", "pending", "audit file empty", applied=0, required=1)
        return self._layer("audit", "审计日志", "ok",
                           f"{info['events']} event(s), {info['size']} bytes",
                           applied=1, required=1, extra={"audit": info})

    def _layer_model_delivery(self) -> Dict[str, Any]:
        cap = self.host.probe("transform_llm_output")
        if cap != "yes":
            return self._layer("model_delivery", "模型收到注入（探针）", "unknown",
                               f"transform_llm_output hook {cap}",
                               "host hook surface unavailable; run hermes plugins compat .",
                               applied=0, required=1)
        if self.probe is None:
            return self._layer("model_delivery", "模型收到注入（探针）", "unknown", "probe module unavailable")
        try:
            st = self.probe.status()
        except Exception as exc:
            return self._layer("model_delivery", "模型收到注入（探针）", "unknown", f"probe status failed: {exc}")
        state = st.get("state")
        if state == "delivered":
            return self._layer("model_delivery", "模型收到注入（探针）", "ok",
                               f"nonce {st.get('nonce_hash')} echoed at {st.get('delivered_at')}",
                               applied=1, required=1, extra={"probe": st})
        if state == "not_delivered":
            return self._layer("model_delivery", "模型收到注入（探针）", "pending",
                               f"probe issued, awaiting a model turn ({int(st.get('ttl_remaining', 0))}s left)",
                               "wait for one model turn or run hermes purge probe status",
                               applied=0, required=1, extra={"probe": st})
        if state == "expired":
            return self._layer("model_delivery", "模型收到注入（探针）", "drifted",
                               "probe expired without delivery",
                               "hermes purge probe new+", applied=0, required=1, extra={"probe": st})
        return self._layer("model_delivery", "模型收到注入（探针）", "pending",
                           "未发探针 (no probe issued)", "hermes purge probe new",
                           applied=0, required=1, extra={"probe": st})

    # -- report ------------------------------------------------------------
    def selfcheck(self, *, write_cache: bool = False, fast: bool = False) -> Dict[str, Any]:
        layers = [
            self._layer_host(),
            self._layer_plugin_loaded(),
            self._layer_compat(),
            self._layer_sections(with_prompt_size=not fast),
            self._layer_config(),
            self._layer_patches(),
            self._layer_patch_probes(fast=fast),
            self._layer_rules(),
            self._layer_backups(),
            self._layer_locks(),
            self._layer_audit(),
            self._layer_model_delivery(),
        ]
        state = overall_state([l["state"] for l in layers])
        summary = {
            "applied": sum(1 for l in layers if l["state"] == "ok"),
            "required": len(layers),
            "ok": sum(1 for l in layers if l["state"] == "ok"),
            "pending": sum(1 for l in layers if l["state"] == "pending"),
            "drifted": sum(1 for l in layers if l["state"] == "drifted"),
            "unknown": sum(1 for l in layers if l["state"] == "unknown"),
            "broken": sum(1 for l in layers if l["state"] == "broken"),
        }
        hints = [f"{l['id']}: {l['hint']}" for l in layers if l.get("hint") and l["state"] != "ok"]
        try:
            facts = self.host.facts().fingerprint()
        except Exception:
            facts = {}
        report = {
            "schema": 2,
            "generated_at": time.time(),
            "host": facts,
            "state": state,
            "exit_code": exit_code_for(state),
            "summary": summary,
            "layers": layers,
            "hints": hints,
        }
        if write_cache:
            try:
                atomic.write_json(self.host.data_dir / "vocab" / "selfcheck.json", report, mode=0o600)
            except Exception:
                pass
        return report

    def quickcheck(self) -> Dict[str, Any]:
        """Read-only, subprocess-free summary for on_session_start."""
        return self.selfcheck(write_cache=False, fast=True)

    def doctor(self) -> Dict[str, Any]:
        report = self.selfcheck(write_cache=False)
        broken = [l["id"] for l in report["layers"] if l["state"] == "broken"]
        drifted = [l["id"] for l in report["layers"] if l["state"] == "drifted"]
        unknown = [l["id"] for l in report["layers"] if l["state"] == "unknown"]
        pending = [l["id"] for l in report["layers"] if l["state"] == "pending"]
        return {
            "state": report["state"], "exit_code": report["exit_code"],
            "broken": broken, "drifted": drifted, "unknown": unknown, "pending": pending,
            "hints": report["hints"], "report": report,
        }

    @staticmethod
    def render(report: Dict[str, Any], mode: str = "text") -> str:
        if mode == "json":
            return json.dumps(report, ensure_ascii=False, indent=2)
        marks = {"ok": "✓", "pending": "…", "drifted": "~", "unknown": "?", "broken": "✗"}
        lines = [
            f"hermes-purge selfcheck — {report.get('state', 'unknown')} "
            f"(exit {report.get('exit_code', 0)})",
            f"host: {report.get('host', {}).get('version', '?')}/"
            f"{report.get('host', {}).get('local', '?')}  "
            f"home: {report.get('host', {}).get('home', '?')}",
            "",
        ]
        for layer in report.get("layers", []):
            mark = marks.get(layer.get("state"), "?")
            lines.append(f"  {mark} {layer['id']:<15} {layer['state']:<8} {layer.get('detail', '')}")
            if layer.get("hint") and layer.get("state") != "ok":
                lines.append(f"      hint: {layer['hint']}")
        if report.get("hints"):
            lines.append("")
            lines.append("hints:")
            lines.extend(f"  - {h}" for h in report["hints"])
        return "\n".join(lines)
