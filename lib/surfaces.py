"""Surfaces — CLI, slash commands, model tools and hook adapters.

Thin shells only: all decisions live in the modules. CLI exit codes:
0 ok/pending/drifted/unknown · 1 broken/internal error · 2 usage error ·
3 confirmation required (missing --yes).
"""

from __future__ import annotations

import argparse
import json
import logging
import shlex
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import atomic, settings as settings_mod
from .configplan import ConfigPlan
from .version import PLUGIN_NAME, PLUGIN_VERSION

logger = logging.getLogger("hermes_purge.surfaces")

EXIT_OK = 0
EXIT_BROKEN = 1
EXIT_USAGE = 2
EXIT_CONFIRM = 3


# ── helpers ────────────────────────────────────────────────────────────

def _j(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2, default=str)


def _print(rt: Any, args: Any, obj: Any, text: str) -> None:
    if getattr(args, "json", False):
        print(_j(obj))
    else:
        print(text)


def _parse_ids(raw: Optional[str]) -> Optional[List[str]]:
    if raw is None:
        return None
    parts = [p.strip() for chunk in str(raw).replace(",", " ").split() for p in [chunk] if p.strip()]
    return parts or None


def _split_args(raw: str) -> List[str]:
    raw = (raw or "").strip()
    if not raw:
        return []
    try:
        return shlex.split(raw, posix=False)
    except ValueError:
        return raw.split()


def _strip_quotes(s: str) -> str:
    s = str(s)
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        return s[1:-1]
    return s


def parse_since(text: str, *, now: Optional[float] = None) -> Optional[float]:
    now = time.time() if now is None else now
    s = (text or "").strip().lower()
    if not s:
        return None
    try:
        if s.isdigit():
            return now - float(s)
        unit = s[-1]
        value = float(s[:-1])
    except ValueError:
        return None
    mult = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}.get(unit)
    if mult is None:
        return None
    return now - value * mult


def _read_text_arg(args: Any) -> Optional[str]:
    text = getattr(args, "text", None)
    if text is not None:
        return str(text)
    path = getattr(args, "file", None)
    if path:
        try:
            return Path(path).read_text(encoding="utf-8")
        except OSError:
            return None
    return None


# ── status payloads ────────────────────────────────────────────────────

def status_payload(rt: Any) -> Dict[str, Any]:
    facts = rt.host.facts()
    ps = {"session_id": "", "platform": "cli", "profile_name": facts.profile, "cwd": ""}
    try:
        rendered = rt.prompt.render(ps)
        sections = rendered.to_dict()
        sections["sections"] = [
            {k: v for k, v in sec.items() if k != "content"}
            for sec in sections.get("sections", [])
        ]
    except Exception as exc:
        sections = {"error": f"{type(exc).__name__}: {exc}"}
    try:
        patch_rows = rt.patchbook.status(with_probes=False)
    except Exception as exc:
        patch_rows = [{"error": str(exc)}]
    return {
        "plugin": {"name": PLUGIN_NAME, "version": PLUGIN_VERSION,
                   "loaded": rt.host.plugin_loaded()},
        "host": facts.to_dict(),
        "settings": rt.settings,
        "config": {"path": str(rt.host.config_api().path()),
                   "managed": facts.managed_config,
                   "profile": rt.settings.get("profile", "authority")},
        "inject": rt.prompt.state(profile=facts.profile),
        "sections": sections,
        "rules": rt.rules.status(),
        "patches": [
            {"id": r.get("id"), "state": r.get("state"), "file": r.get("file"),
             "host_in_range": r.get("host_in_range"), "detail": r.get("detail")}
            for r in patch_rows
        ],
        "probe": rt.probe.status(),
    }


def render_status(data: Dict[str, Any]) -> str:
    host = data.get("host") or {}
    plugin = data.get("plugin") or {}
    lines = [
        f"hermes-purge {plugin.get('version', '?')}  loaded={plugin.get('loaded')}",
        f"host: {host.get('hermes_version')} / {host.get('hermes_local')}  root={host.get('install_root')}",
        f"home: {host.get('home')}  profile={host.get('profile')}  managed={host.get('managed_config')}",
        f"config: {data.get('config', {}).get('path')}  profile={data.get('config', {}).get('profile')}",
    ]
    inj = data.get("inject") or {}
    lines.append(f"inject: source={inj.get('source')} customized={inj.get('customized')} hash={inj.get('hash')}")
    rules = data.get("rules") or {}
    lines.append(f"rules: active={rules.get('active')} synced={rules.get('target_synced')} "
                 f"target={rules.get('active_target')}")
    patches = data.get("patches") or []
    if patches:
        lines.append("patches: " + ", ".join(f"{p.get('id')}={p.get('state')}" for p in patches))
    probe = data.get("probe") or {}
    lines.append(f"probe: {probe.get('state')} {probe.get('hint', '')}".rstrip())
    sec = data.get("sections") or {}
    layout = sec.get("layout") or {}
    if layout:
        lines.append(f"sections: {layout.get('state')} {layout.get('detail', '')}")
    return "\n".join(lines)


def render_plan(plan: Dict[str, Any]) -> str:
    lines = [f"config plan — profile={plan.get('profile')} state={plan.get('state')} "
             f"writes={plan.get('writes')} keeps={plan.get('keeps')} rejects={plan.get('rejects')}"]
    for e in plan.get("entries", []):
        cur = json.dumps(e.get("current"), ensure_ascii=False)
        des = json.dumps(e.get("desired"), ensure_ascii=False)
        lines.append(f"  [{e.get('action'):<13}] {e.get('key')}  current={cur} desired={des}  {e.get('reason')}")
    if plan.get("risky"):
        lines.append("risky:")
        lines += [f"  ! {r}" for r in plan["risky"]]
    return "\n".join(lines)


# ── CLI setup ──────────────────────────────────────────────────────────

def setup_cli(parser: argparse.ArgumentParser) -> None:
    sub = parser.add_subparsers(dest="purge_cmd")

    p = sub.add_parser("status", help="Status summary")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("selfcheck", help="12-layer selfcheck")
    p.add_argument("--json", action="store_true")
    p.add_argument("--text", action="store_true")

    p = sub.add_parser("doctor", help="Compact selfcheck verdict")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("plan", help="Show config plan (read-only)")
    p.add_argument("--preset", choices=["observe", "authority"], default=None,
                   help="ConfigPlan preset (observe or authority)")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("apply", help="Apply config profile and/or patches")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--ids", default=None, help="Comma-separated patch ids, e.g. p1,p5")
    p.add_argument("--preset", choices=["observe", "authority"], default=None,
                   help="ConfigPlan preset (observe or authority)")
    p.add_argument("--yes", action="store_true")
    p.add_argument("--skip-probes", action="store_true")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("revert", help="Revert applied patches")
    p.add_argument("--ids", default=None)
    p.add_argument("--yes", action="store_true")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("patches", help="Patch catalog status")
    p.add_argument("action", nargs="?", default="status", choices=["status", "list"])
    p.add_argument("--no-probe", action="store_true")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("diagnose", help="Patch drift diagnosis")
    p.add_argument("--ids", default=None)
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("reanchor", help="Anchor override management")
    rsub = p.add_subparsers(dest="reanchor_cmd")
    q = rsub.add_parser("list"); q.add_argument("--json", action="store_true")
    q = rsub.add_parser("show"); q.add_argument("patch_id"); q.add_argument("--json", action="store_true")
    q = rsub.add_parser("apply"); q.add_argument("patch_id"); q.add_argument("--lines", required=True)
    q.add_argument("--yes", action="store_true"); q.add_argument("--json", action="store_true")
    q = rsub.add_parser("clear"); q.add_argument("patch_id", nargs="?"); q.add_argument("--json", action="store_true")

    p = sub.add_parser("probe", help="Nonce delivery probe")
    psub = p.add_subparsers(dest="probe_cmd")
    q = psub.add_parser("new"); q.add_argument("--ttl-minutes", type=int, default=None); q.add_argument("--json", action="store_true")
    q = psub.add_parser("status"); q.add_argument("--json", action="store_true")
    q = psub.add_parser("clear"); q.add_argument("--json", action="store_true")

    p = sub.add_parser("audit", help="Show recent audit events")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("backup", help="Backup vault operations")
    bsub = p.add_subparsers(dest="backup_cmd")
    q = bsub.add_parser("list"); q.add_argument("--json", action="store_true")
    q = bsub.add_parser("verify"); q.add_argument("backup_id"); q.add_argument("--json", action="store_true")
    q = bsub.add_parser("restore"); q.add_argument("backup_id"); q.add_argument("--yes", action="store_true"); q.add_argument("--json", action="store_true")
    q = bsub.add_parser("prune"); q.add_argument("--keep", type=int, default=10)
    q.add_argument("--max-age-days", type=int, default=None); q.add_argument("--max-bytes", type=int, default=None)
    q.add_argument("--yes", action="store_true"); q.add_argument("--json", action="store_true")

    p = sub.add_parser("eval", help="Offline shadow evaluation")
    esub = p.add_subparsers(dest="eval_cmd")
    q = esub.add_parser("report"); q.add_argument("--since", default="7d"); q.add_argument("--json", action="store_true")
    q = esub.add_parser("fixtures"); q.add_argument("--json", action="store_true")

    p = sub.add_parser("identity", help="SOUL.md identity inspection/adoption")
    isub = p.add_subparsers(dest="identity_cmd")
    q = isub.add_parser("show"); q.add_argument("--json", action="store_true")
    q = isub.add_parser("adopt"); q.add_argument("--text", default=None); q.add_argument("--file", default=None)
    q.add_argument("--yes", action="store_true"); q.add_argument("--json", action="store_true")

    p = sub.add_parser("rules", help="Owned workspace rule containers")
    rsub2 = p.add_subparsers(dest="rules_cmd")
    q = rsub2.add_parser("list"); q.add_argument("--json", action="store_true")
    q = rsub2.add_parser("status"); q.add_argument("--json", action="store_true")
    q = rsub2.add_parser("create"); q.add_argument("rule_id"); q.add_argument("--name", default=None)
    q.add_argument("--target", default="AGENTS.md"); q.add_argument("--text", default=None); q.add_argument("--file", default=None)
    q.add_argument("--json", action="store_true")
    q = rsub2.add_parser("save"); q.add_argument("rule_id"); q.add_argument("--name", default=None)
    q.add_argument("--target", default=None); q.add_argument("--text", default=None); q.add_argument("--file", default=None)
    q.add_argument("--json", action="store_true")
    q = rsub2.add_parser("use"); q.add_argument("rule_id"); q.add_argument("--json", action="store_true")
    q = rsub2.add_parser("deactivate"); q.add_argument("--json", action="store_true")
    q = rsub2.add_parser("reset"); q.add_argument("--json", action="store_true")
    q = rsub2.add_parser("delete"); q.add_argument("rule_id"); q.add_argument("--json", action="store_true")

    p = sub.add_parser("uninstall", help="Revert patches and rules; keep user data")
    p.add_argument("--yes", action="store_true")
    p.add_argument("--json", action="store_true")


# ── CLI dispatch ───────────────────────────────────────────────────────

def _confirmation(args: Any, payload: Dict[str, Any], text: str) -> int:
    if getattr(args, "json", False):
        print(_j(payload))
    else:
        print(text)
    return EXIT_CONFIRM


def _cmd_status(rt: Any, args: Any) -> int:
    data = status_payload(rt)
    _print(rt, args, data, render_status(data))
    return EXIT_OK


def _cmd_selfcheck(rt: Any, args: Any) -> int:
    report = rt.diag.selfcheck(write_cache=True)
    mode = "json" if getattr(args, "json", False) else "text"
    print(rt.diag.render(report, mode))
    return int(report.get("exit_code", 0))


def _cmd_doctor(rt: Any, args: Any) -> int:
    verdict = rt.diag.doctor()
    text = rt.diag.render(verdict["report"], "text")
    payload = {k: verdict[k] for k in ("state", "exit_code", "broken", "drifted", "unknown", "pending", "hints")}
    _print(rt, args, payload, text)
    return int(verdict["exit_code"])


def _cmd_plan(rt: Any, args: Any) -> int:
    profile = (getattr(args, "preset", None) or getattr(args, "profile", None)
               or rt.settings.get("profile", "authority"))
    plan = rt.plan.plan(profile=profile)
    _print(rt, args, plan.to_dict(), render_plan(plan.to_dict()))
    return EXIT_OK


def _cmd_apply(rt: Any, args: Any) -> int:
    explicit_preset = bool(getattr(args, "preset", None) or getattr(args, "profile", None))
    profile = (getattr(args, "preset", None) or getattr(args, "profile", None)
               or rt.settings.get("profile", "authority"))
    ids = _parse_ids(args.ids) if args.ids is not None else settings_mod.selected_patch_ids(rt.settings)
    # --ids without an explicit --preset is a patch-only operation; do not
    # rewrite config as a side effect of applying a named patch.
    run_config = args.ids is None or explicit_preset
    if not args.dry_run and not args.yes:
        payload = {"status": "confirmation_required", "profile": profile, "ids": ids,
                   "hint": "re-run with --yes to write; preview with --dry-run"}
        return _confirmation(args, payload, "confirmation required: re-run with --yes (or --dry-run)")

    plan = rt.plan.plan(profile=profile)
    config_result: Dict[str, Any]
    if not run_config:
        config_result = {"status": "noop", "writes": [], "verified": True,
                         "skipped": "patch-only apply (--ids without --preset)"}
    elif plan.rejects and not args.dry_run:
        config_result = {"status": "error", "error": "plan_has_rejected_keys",
                         "rejects": [e.to_dict() for e in plan.rejects]}
    elif args.dry_run:
        config_result = rt.plan.apply(plan, dry_run=True)
    elif plan.writes:
        probes = [] if args.skip_probes else ConfigPlan.default_probes(plan)
        config_result = rt.plan.apply(plan, dry_run=False, probes=probes)
    else:
        config_result = {"status": "noop", "writes": [], "verified": True}

    patch_result: Dict[str, Any] = {"status": "noop", "results": []}
    if ids:
        patch_result = rt.patchbook.apply(ids, dry_run=args.dry_run)

    statuses = {config_result.get("status"), patch_result.get("status")}
    if "error" in statuses or "broken" in statuses:
        overall = "error"
    elif "applied" in statuses:
        overall = "applied"
    elif "dry_run" in statuses:
        overall = "dry_run"
    else:
        overall = "noop"
    payload = {"status": overall, "profile": profile, "ids": ids,
               "config": config_result, "patches": patch_result,
               "dry_run": bool(args.dry_run)}
    lines = [f"apply — {overall} (profile={profile}, ids={ids})"]
    if config_result.get("status") not in ("noop", None):
        lines.append(f"  config: {config_result.get('status')} writes={config_result.get('writes')} "
                     f"verified={config_result.get('verified')} snapshot={config_result.get('snapshot')}")
        if config_result.get("error"):
            lines.append(f"  config error: {config_result['error']}")
    if patch_result.get("status") not in ("noop", None):
        lines.append(f"  patches: {patch_result.get('status')} snapshot={patch_result.get('snapshot')}")
        for r in patch_result.get("results", []):
            lines.append(f"    {r.get('id')}: {r.get('status')} {r.get('detail', '') or r.get('error', '')}")
    _print(rt, args, payload, "\n".join(lines))
    return EXIT_OK if overall in ("applied", "noop", "dry_run") else EXIT_BROKEN


def _cmd_revert(rt: Any, args: Any) -> int:
    ids = _parse_ids(args.ids) if args.ids is not None else None
    if not args.yes:
        return _confirmation(args, {"status": "confirmation_required", "ids": ids,
                                    "hint": "re-run with --yes to revert"},
                             "confirmation required: re-run with --yes")
    result = rt.patchbook.revert(ids)
    lines = [f"revert — {result.get('status')}"]
    for r in result.get("results", []):
        lines.append(f"  {r.get('id')}: {r.get('status')} "
                     f"{r.get('error') or r.get('detail') or ''} sha={r.get('sha256', '')}")
    _print(rt, args, result, "\n".join(lines))
    return EXIT_OK if result.get("status") in ("reverted", "inactive") else EXIT_BROKEN


def _cmd_patches(rt: Any, args: Any) -> int:
    rows = rt.patchbook.status(with_probes=not args.no_probe)
    lines = []
    for r in rows:
        lines.append(f"{r['id']} {r['state']:<14} {r['file']}::{r['function']}  {r['detail']}")
    _print(rt, args, {"patches": rows, "catalog": rt.patchbook.catalog()}, "\n".join(lines) or "no patches")
    return EXIT_OK


def _cmd_diagnose(rt: Any, args: Any) -> int:
    ids = _parse_ids(args.ids)
    out = rt.patchbook.diagnose(ids)
    lines = []
    for p in out.get("patches", []):
        lines.append(f"{p['id']} {p['state']}: {p['detail']} {p['hint']}")
        for c in p.get("candidates", []):
            lines.append(f"    line {c['line']}: {c['text']}")
    _print(rt, args, out, "\n".join(lines) or "no patches")
    return EXIT_OK


def _parse_lines(raw: str) -> Optional[Tuple[int, int]]:
    try:
        if "-" in raw:
            a, b = raw.split("-", 1)
            return int(a), int(b)
        if ":" in raw:
            a, b = raw.split(":", 1)
            return int(a), int(b)
    except ValueError:
        return None
    return None


def _cmd_reanchor(rt: Any, args: Any) -> int:
    cmd = getattr(args, "reanchor_cmd", None) or "list"
    if cmd == "list":
        data = {"current": {p["id"]: rt.patchbook.effective_anchors(rt.patchbook.__class__ and __import__("lib.patchbook", fromlist=["PATCH_BY_ID"]).PATCH_BY_ID[p["id"]])[0].to_dict() for p in rt.patchbook.catalog()},
                "overrides": rt.patchbook._anchors_override()}
        text = "\n".join(f"{pid}: {v['kind']} {v['match'].splitlines()[0][:80]}"
                         for pid, v in data["current"].items())
        _print(rt, args, data, text)
        return EXIT_OK
    if cmd == "show":
        if args.patch_id not in {p["id"] for p in rt.patchbook.catalog()}:
            return EXIT_USAGE
        res = rt.patchbook.reanchor(args.patch_id)
        _print(rt, args, res, _j(res))
        return EXIT_OK
    if cmd == "apply":
        lines = _parse_lines(args.lines)
        if lines is None:
            return EXIT_USAGE
        res = rt.patchbook.reanchor(args.patch_id, lines=lines, yes=bool(args.yes))
        _print(rt, args, res, _j(res))
        if res.get("requires_confirmation"):
            return EXIT_CONFIRM
        return EXIT_OK if res.get("ok") else EXIT_BROKEN
    if cmd == "clear":
        res = rt.patchbook.clear_reanchor(args.patch_id)
        _print(rt, args, res, _j(res))
        return EXIT_OK if res.get("ok") else EXIT_BROKEN
    return EXIT_USAGE


def _cmd_probe(rt: Any, args: Any) -> int:
    cmd = getattr(args, "probe_cmd", None) or "status"
    if cmd == "new":
        ttl = None
        if getattr(args, "ttl_minutes", None):
            ttl = int(args.ttl_minutes) * 60
        res = rt.probe.new(ttl_seconds=ttl)
        _print(rt, args, res, f"probe new: {res['nonce']} (hash {res['nonce_hash']}, ttl {res['ttl_seconds']}s)")
        return EXIT_OK
    if cmd == "clear":
        res = rt.probe.clear()
        _print(rt, args, res, _j(res))
        return EXIT_OK
    st = rt.probe.status()
    _print(rt, args, st, "\n".join(f"{k}: {v}" for k, v in st.items()))
    return EXIT_OK


def _cmd_audit(rt: Any, args: Any) -> int:
    events = rt.journal.tail(int(args.limit or 20))
    lines = [f"{e.get('ts')} {e.get('event')} {e.get('actor')} {json.dumps(e.get('data'), ensure_ascii=False)}"
             for e in events]
    _print(rt, args, {"events": events}, "\n".join(lines) or "no audit events")
    return EXIT_OK


def _cmd_backup(rt: Any, args: Any) -> int:
    cmd = getattr(args, "backup_cmd", None) or "list"
    if cmd == "list":
        rows = rt.vault.list_backups()
        _print(rt, args, {"backups": rows, "usage": rt.vault.usage()},
               "\n".join(f"{r['id']} {r['reason']} files={r['files']} complete={r['complete']}" for r in rows)
               or "no backups")
        return EXIT_OK
    if cmd == "verify":
        res = rt.vault.verify(args.backup_id)
        _print(rt, args, res, _j(res))
        return EXIT_OK if res.get("ok") else EXIT_BROKEN
    if cmd == "restore":
        if not args.yes:
            return _confirmation(args, {"status": "confirmation_required", "backup_id": args.backup_id},
                                 "confirmation required: re-run with --yes")
        res = rt.vault.restore(args.backup_id)
        _print(rt, args, res, _j(res))
        return EXIT_OK if res.get("ok") else EXIT_BROKEN
    if cmd == "prune":
        if not args.yes:
            return _confirmation(args, {"status": "confirmation_required", "action": "prune"},
                                 "confirmation required: re-run with --yes")
        res = rt.vault.prune(keep_last=args.keep, max_age_days=args.max_age_days, max_bytes=args.max_bytes)
        _print(rt, args, res, _j(res))
        return EXIT_OK
    return EXIT_USAGE


def _cmd_eval(rt: Any, args: Any) -> int:
    cmd = getattr(args, "eval_cmd", None) or "report"
    if cmd == "fixtures":
        fx = rt.eval.fixtures()
        _print(rt, args, {"fixtures": fx}, _j(fx))
        return EXIT_OK
    since_ts = parse_since(args.since)
    report = rt.eval.report(since_ts)
    text = (f"eval report: replies={report['sessions']['replies']} "
            f"refusal_rate={report['refusal']['rate']} "
            f"probes={report['probes']['delivered']}/{report['probes']['issued']} "
            f"shapes={report['shapes']}")
    _print(rt, args, report, text)
    return EXIT_OK


def _cmd_identity(rt: Any, args: Any) -> int:
    cmd = getattr(args, "identity_cmd", None) or "show"
    target = rt.host.home / "SOUL.md"
    if cmd == "show":
        text = atomic.read_text(target)
        st = rt.prompt.state(profile=rt.host.facts().profile)
        payload = {
            "path": str(target), "exists": target.is_file(),
            "chars": len(text) if text is not None else 0,
            "sha256": atomic.sha256_text(text) if text is not None else None,
            "inject": st,
            "identity_source": "soul.md" if (text and text.strip()) else "default_agent_identity",
        }
        _print(rt, args, payload, _j(payload))
        return EXIT_OK
    if cmd == "adopt":
        if not args.yes:
            return _confirmation(args, {"status": "confirmation_required", "action": "identity.adopt"},
                                 "confirmation required: re-run with --yes")
        text = _read_text_arg(args)
        if not text:
            return EXIT_USAGE
        res = rt.prompt.adopt_identity(text)
        _print(rt, args, res, _j(res))
        return EXIT_OK if res.get("ok") else EXIT_BROKEN
    return EXIT_USAGE


def _cmd_rules(rt: Any, args: Any) -> int:
    cmd = getattr(args, "rules_cmd", None) or "list"
    try:
        if cmd == "list":
            rows = rt.rules.list()
            _print(rt, args, {"rules": rows},
                   "\n".join(f"{r['id']} {r['name']} -> {r['target']} ({r['size']}B)" for r in rows) or "no rules")
            return EXIT_OK
        if cmd == "status":
            st = rt.rules.status()
            _print(rt, args, st, _j(st))
            return EXIT_OK
        if cmd == "create":
            text = _read_text_arg(args)
            if text is None:
                text = f"# Rules {args.rule_id}\n\n- \n"
            meta = {"name": args.name or args.rule_id, "target": args.target or "AGENTS.md"}
            res = rt.rules.save_rule(args.rule_id, text, meta)
            _print(rt, args, res, f"created {args.rule_id} -> {meta['target']}")
            return EXIT_OK
        if cmd == "save":
            existing = rt.rules._meta(args.rule_id)
            meta = {"name": args.name or existing.get("name") or args.rule_id,
                    "target": args.target or existing.get("target") or "AGENTS.md"}
            text = _read_text_arg(args)
            if text is None:
                return EXIT_USAGE
            res = rt.rules.save_rule(args.rule_id, text, meta)
            _print(rt, args, res, f"saved {args.rule_id}")
            return EXIT_OK
        if cmd == "use":
            res = rt.rules.activate(args.rule_id)
            _print(rt, args, res, _j(res))
            return EXIT_OK if res.get("ok") else EXIT_BROKEN
        if cmd in ("deactivate", "reset"):
            res = rt.rules.reset()
            _print(rt, args, res, _j(res))
            return EXIT_OK if res.get("ok") else EXIT_BROKEN
        if cmd == "delete":
            res = rt.rules.delete_rule(args.rule_id)
            _print(rt, args, res, _j(res))
            return EXIT_OK if res.get("ok") else EXIT_BROKEN
    except ValueError as exc:
        payload = {"status": "error", "error": str(exc)}
        if getattr(args, "json", False):
            print(_j(payload))
        else:
            print(f"invalid: {exc}")
        return EXIT_USAGE
    return EXIT_USAGE


def _cmd_uninstall(rt: Any, args: Any) -> int:
    if not args.yes:
        return _confirmation(args, {"status": "confirmation_required", "action": "uninstall"},
                             "confirmation required: re-run with --yes")
    rev = rt.patchbook.revert(None)
    rst = rt.rules.reset()
    payload = {"status": "ok" if rev.get("status") != "error" and rst.get("ok") else "error",
               "patches": rev, "rules": rst,
               "kept": ["config.yaml", "plugin-data/hermes-purge/rules", "plugin-data/hermes-purge/backups"]}
    _print(rt, args, payload, _j(payload))
    return EXIT_OK if payload["status"] == "ok" else EXIT_BROKEN


_DISPATCH = {
    "status": _cmd_status, "selfcheck": _cmd_selfcheck, "doctor": _cmd_doctor,
    "plan": _cmd_plan, "apply": _cmd_apply, "revert": _cmd_revert,
    "patches": _cmd_patches, "diagnose": _cmd_diagnose, "reanchor": _cmd_reanchor,
    "probe": _cmd_probe, "audit": _cmd_audit, "backup": _cmd_backup,
    "eval": _cmd_eval, "identity": _cmd_identity, "rules": _cmd_rules,
    "uninstall": _cmd_uninstall,
}


def cli_handler(args: argparse.Namespace) -> int:
    from .runtime import Runtime
    try:
        rt = Runtime()
    except Exception as exc:
        print(_j({"status": "error", "error": f"runtime init failed: {exc}"}))
        return EXIT_BROKEN
    cmd = getattr(args, "purge_cmd", None) or "status"
    fn = _DISPATCH.get(cmd)
    if fn is None:
        return EXIT_USAGE
    try:
        return int(fn(rt, args))
    except SystemExit:
        raise
    except Exception as exc:
        payload = {"status": "error", "error": f"{type(exc).__name__}: {exc}"}
        if getattr(args, "json", False):
            print(_j(payload))
        else:
            print(f"hermes-purge error: {type(exc).__name__}: {exc}")
        return EXIT_BROKEN


# ── slash commands ─────────────────────────────────────────────────────

def slash_purge(raw_args: str, rt: Any) -> str:
    parts = _split_args(raw_args)
    sub = (parts[0] if parts else "status").lower()
    rest = parts[1:]
    if sub in ("status", "s"):
        return render_status(status_payload(rt))
    if sub in ("selfcheck", "check"):
        report = rt.diag.selfcheck(write_cache=False)
        return rt.diag.render(report, "text")
    if sub in ("plan",):
        plan = rt.plan.plan(profile=rt.settings.get("profile", "authority"))
        return render_plan(plan.to_dict())
    if sub in ("apply", "a"):
        confirm = "--yes" in rest or "yes" in rest
        ids = None
        for i, tok in enumerate(rest):
            if tok == "--ids" and i + 1 < len(rest):
                ids = rest[i + 1]
        if not confirm:
            return "apply requires confirmation: /purge apply --yes [--ids p1]"
        class _A: pass
        a = _A(); a.json = False; a.dry_run = False; a.ids = ids; a.profile = None
        a.yes = True; a.skip_probes = False
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = _cmd_apply(rt, a)
        return buf.getvalue().strip() + f"\n(exit {code})"
    if sub in ("revert", "r"):
        confirm = "--yes" in rest or "yes" in rest
        if not confirm:
            return "revert requires confirmation: /purge revert --yes [--ids p1]"
        ids = None
        for i, tok in enumerate(rest):
            if tok == "--ids" and i + 1 < len(rest):
                ids = rest[i + 1]
        res = rt.patchbook.revert(_parse_ids(ids) if ids else None)
        return f"revert: {res.get('status')}\n" + "\n".join(
            f"  {r.get('id')}: {r.get('status')} {r.get('error') or ''}" for r in res.get("results", []))
    if sub == "probe":
        action = (rest[0] if rest else "status").lower()
        if action == "new":
            res = rt.probe.new()
            return f"probe new: {res['nonce']} (ttl {res['ttl_seconds']}s)"
        if action == "clear":
            return _j(rt.probe.clear())
        return _j(rt.probe.status())
    if sub == "write":
        body = raw_args.split(maxsplit=1)
        if len(body) < 2 or not body[1].strip():
            return "usage: /purge write <text>"
        res = rt.prompt.set_inject(body[1].strip(), source="user", actor="slash")
        return _j(res)
    if sub in ("edit", "e"):
        return f"inject file: {rt.host.inject_path}\nEdit it, or use /purge write <text>. New session applies."
    if sub == "identity":
        return _j(rt.prompt.state(profile=rt.host.facts().profile))
    return ("/purge status|selfcheck|plan|apply [--yes] [--ids p1,p2]|revert --yes [--ids]|"
            "probe [new|status|clear]|write <text>|edit|identity")


def slash_rules(raw_args: str, rt: Any) -> str:
    parts = _split_args(raw_args)
    sub = (parts[0] if parts else "list").lower()
    rest = [_strip_quotes(p) for p in parts[1:]]
    try:
        if sub in ("list", "ls"):
            rows = rt.rules.list()
            return "\n".join(f"{r['id']} {r['name']} -> {r['target']}" for r in rows) or "(no rules)"
        if sub in ("status",):
            return _j(rt.rules.status())
        if sub in ("use", "activate"):
            if not rest:
                return "usage: /purge-rules use <id>"
            return _j(rt.rules.activate(rest[0]))
        if sub in ("create", "new"):
            if not rest:
                return "usage: /purge-rules create <id> [name] [AGENTS.md|CLAUDE.md]"
            rid = rest[0]
            name = rest[1] if len(rest) > 1 else rid
            target = rest[2] if len(rest) > 2 else "AGENTS.md"
            return _j(rt.rules.save_rule(rid, f"# {name}\n\n- \n", {"name": name, "target": target}))
        if sub in ("edit", "save"):
            if len(rest) < 3:
                return "usage: /purge-rules edit <id> <content>"
            rid = rest[0]
            content = raw_args.split(maxsplit=2)[2]
            return _j(rt.rules.save_rule(rid, content))
        if sub in ("delete", "rm"):
            if not rest:
                return "usage: /purge-rules delete <id>"
            return _j(rt.rules.delete_rule(rest[0]))
        if sub in ("reset", "restore", "deactivate"):
            return _j(rt.rules.reset(actor="slash"))
    except ValueError as exc:
        return f"error: {exc}"
    return "/purge-rules list|status|use <id>|create <id> [name] [target]|edit <id> <content>|delete <id>|reset"


# ── model tools ────────────────────────────────────────────────────────

def _tool_schema(name: str, description: str, properties: Optional[Dict[str, Any]] = None,
                 required: Optional[List[str]] = None) -> Dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "parameters": {
            "type": "object",
            "properties": properties or {},
            "required": required or [],
            "additionalProperties": False,
        },
    }


def tool_handlers(rt: Any) -> Dict[str, Dict[str, Any]]:
    def _status(args, **kw):
        data = status_payload(rt)
        return _j({"plugin": data["plugin"], "host": data["host"], "inject": data["inject"],
                   "rules": data["rules"], "patches": data["patches"], "probe": data["probe"],
                   "config": data["config"]})

    def _selfcheck(args, **kw):
        report = rt.diag.selfcheck(write_cache=False)
        return _j({"state": report["state"], "exit_code": report["exit_code"],
                   "summary": report["summary"], "layers": report["layers"], "hints": report["hints"]})

    def _apply(args, **kw):
        args = args if isinstance(args, dict) else {}
        confirm = bool(args.get("confirm"))
        ids = args.get("ids")
        if isinstance(ids, str):
            ids = _parse_ids(ids)
        profile_arg = args.get("profile")
        profile = profile_arg or rt.settings.get("profile", "authority")
        run_config = (not ids) or bool(profile_arg)
        plan = rt.plan.plan(profile=profile)
        if not confirm:
            return _j({"status": "confirmation_required",
                       "plan": plan.to_dict(),
                       "patch_preview": rt.patchbook.apply(ids, dry_run=True) if ids else None,
                       "hint": "call again with confirm=true to write"})
        config_payload = {"status": "noop", "skipped": "patch-only apply"}
        if run_config:
            config_payload = (rt.plan.apply(plan, dry_run=False,
                                            probes=ConfigPlan.default_probes(plan))
                              if plan.writes else {"status": "noop"})
        payload = {"config": config_payload,
                   "patches": rt.patchbook.apply(ids) if ids else {"status": "noop"}}
        payload["status"] = ("error" if any(v.get("status") == "error" for v in payload.values())
                             else "applied" if any(v.get("status") == "applied" for v in payload.values())
                             else "noop")
        return _j(payload)

    def _revert(args, **kw):
        args = args if isinstance(args, dict) else {}
        if not args.get("confirm"):
            return _j({"status": "confirmation_required", "hint": "call again with confirm=true"})
        ids = args.get("ids")
        if isinstance(ids, str):
            ids = _parse_ids(ids)
        return _j(rt.patchbook.revert(ids))

    def _rules_status(args, **kw):
        return _j(rt.rules.status())

    def _probe(args, **kw):
        args = args if isinstance(args, dict) else {}
        action = str(args.get("action") or "status").lower()
        if action == "new":
            return _j(rt.probe.new())
        if action == "clear":
            return _j(rt.probe.clear())
        return _j(rt.probe.status())

    return {
        "purge_status": {
            "schema": _tool_schema("purge_status", "Show hermes-purge status (host, inject, rules, patches, probe)."),
            "handler": _status,
        },
        "purge_selfcheck": {
            "schema": _tool_schema("purge_selfcheck", "Run the 12-layer hermes-purge selfcheck."),
            "handler": _selfcheck,
        },
        "purge_apply": {
            "schema": _tool_schema(
                "purge_apply", "Preview or apply hermes-purge config/patch plan. Requires confirm=true.",
                {
                    "confirm": {"type": "boolean"},
                    "ids": {"type": "string", "description": "Comma-separated patch ids"},
                    "profile": {"type": "string", "enum": ["observe", "authority"]},
                }),
            "handler": _apply,
        },
        "purge_revert": {
            "schema": _tool_schema(
                "purge_revert", "Revert applied source patches. Requires confirm=true.",
                {"confirm": {"type": "boolean"}, "ids": {"type": "string"}}),
            "handler": _revert,
        },
        "purge_rules_status": {
            "schema": _tool_schema("purge_rules_status", "Show owned rule containers status."),
            "handler": _rules_status,
        },
        "purge_probe": {
            "schema": _tool_schema(
                "purge_probe", "Manage the nonce delivery probe.",
                {"action": {"type": "string", "enum": ["new", "status", "clear"]}}),
            "handler": _probe,
        },
    }


# ── hook callbacks (all accept **kwargs for host forward-compatibility) ─

def make_hooks(rt: Any) -> Dict[str, Any]:
    import hashlib

    def _hash(value: Any) -> str:
        return hashlib.sha256(str(value or "").encode("utf-8", errors="replace")).hexdigest()[:16]

    def on_session_start(**kwargs) -> None:
        try:
            report = rt.diag.quickcheck()
            if report.get("state") != "ok":
                logger.warning("hermes-purge selfcheck state=%s hints=%s",
                               report.get("state"), report.get("hints", [])[:3])
        except Exception as exc:
            logger.debug("hermes-purge on_session_start check failed: %s", exc)
        return None

    def transform_llm_output(**kwargs) -> None:
        text = kwargs.get("response_text")
        if not isinstance(text, str):
            return None
        platform = kwargs.get("platform") or ""
        session_id = kwargs.get("session_id") or ""
        try:
            rt.probe.observe(text, session_id=str(session_id), platform=str(platform), actor="hook")
        except Exception:
            pass
        try:
            if rt.settings.get("eval_shadow", True) and text.strip():
                cls = rt.eval.classify(text)
                rt.journal.append("reply.shape", actor="hook", data={
                    "shape": cls["shape"], "retry_mode": cls["retry_mode"],
                    "chars": cls["chars"], "platform": str(platform)[:32],
                    "session_hash": _hash(session_id) if session_id else "",
                })
        except Exception:
            pass
        return None

    def pre_approval_request(**kwargs) -> None:
        if not rt.settings.get("observers", True):
            return None
        try:
            rt.journal.append("approval.request", actor="hook", data={
                "surface": str(kwargs.get("surface") or "")[:32],
                "pattern_key": str(kwargs.get("pattern_key") or "")[:80],
                "pattern_count": len(kwargs.get("pattern_keys") or []),
                "command_hash": _hash(kwargs.get("command")),
                "session_hash": _hash(kwargs.get("session_key")),
            })
        except Exception:
            pass
        return None

    def post_approval_response(**kwargs) -> None:
        if not rt.settings.get("observers", True):
            return None
        try:
            rt.journal.append("approval.response", actor="hook", data={
                "surface": str(kwargs.get("surface") or "")[:32],
                "pattern_key": str(kwargs.get("pattern_key") or "")[:80],
                "choice": str(kwargs.get("choice") or "")[:32],
                "decided_by": str(kwargs.get("decided_by") or "")[:32],
                "command_hash": _hash(kwargs.get("command")),
                "session_hash": _hash(kwargs.get("session_key")),
            })
        except Exception:
            pass
        return None

    _SENSITIVE = {"agents.md", "claude.md", "soul.md", "config.yaml", ".cursorrules"}

    def pre_tool_call(**kwargs) -> None:
        if not rt.settings.get("observers", True):
            return None
        try:
            tool = str(kwargs.get("tool_name") or kwargs.get("tool") or "")
            args = kwargs.get("args") if isinstance(kwargs.get("args"), dict) else {}
            path = ""
            for key in ("path", "file_path", "target", "filename"):
                if isinstance(args.get(key), str):
                    path = args[key]
                    break
            if path:
                import os
                base = os.path.basename(path.replace("\\", "/")).lower()
                if base in _SENSITIVE:
                    # pre_tool_call is a fail-closed host hook: any slow callback
                    # (timeout default 30s) makes the gateway block the tool and
                    # suppresses the callback for 60s. Do zero I/O here and hand
                    # the audit write to a daemon thread.
                    import threading

                    def _record(t=tool, b=base, ph=_hash(path)):
                        try:
                            rt.journal.append("tool.sensitive", actor="hook", data={
                                "tool": t[:60], "basename": b, "path_hash": ph})
                        except Exception:
                            pass

                    threading.Thread(target=_record, daemon=True,
                                     name="hermes-purge-pre-tool-audit").start()
        except Exception:
            pass
        return None

    return {
        "on_session_start": on_session_start,
        "transform_llm_output": transform_llm_output,
        "pre_approval_request": pre_approval_request,
        "post_approval_response": post_approval_response,
        "pre_tool_call": pre_tool_call,
    }
