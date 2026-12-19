"""Plugin settings parsed from ``plugins.entries.hermes-purge.settings``.

Default profile is ``authority`` (the endstate config table) but config writes
still require an explicit ``hermes purge apply --yes``; nothing is auto-applied.
Optional switches keep their old behavior: no patches selected, all prompt
layers on, observers read-only, middleware off, scope filters empty.
"""

from __future__ import annotations

import copy
from typing import Any, Dict, Iterable, List, Optional

PLUGIN_ID = "hermes-purge"

DEFAULT_SETTINGS: Dict[str, Any] = {
    "enabled": True,
    "profile": "authority",
    "auto_apply": False,
    "layers": {"authority": True, "inject": True, "rules": True},
    "scope": {
        "include_platforms": [],
        "exclude_platforms": [],
        "include_profiles": [],
        "exclude_profiles": [],
        "exclude_sessions": [],
        "cwd_rules": [],
    },
    "patches": {"enabled": True, "ids": []},
    "probe_ttl_minutes": 30,
    "eval_shadow": True,
    "observers": True,
    "middleware_llm_request": False,
    "reserve_chars": 0,
    "inject": {"layers": {"cwd_rules": True}},
}

PROFILES = ("observe", "authority")


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for key, val in (override or {}).items():
        if isinstance(val, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], val)
        elif val is not None:
            out[key] = val
    return out


def _as_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple, set)):
        return [str(v) for v in value if str(v).strip()]
    return []


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low in {"1", "true", "yes", "on"}:
            return True
        if low in {"0", "false", "no", "off"}:
            return False
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return bool(value)
    return default


def _as_int(value: Any, default: int, lo: Optional[int] = None, hi: Optional[int] = None) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    if lo is not None:
        n = max(lo, n)
    if hi is not None:
        n = min(hi, n)
    return n


def normalize(raw_settings: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    merged = _deep_merge(DEFAULT_SETTINGS, raw_settings if isinstance(raw_settings, dict) else {})
    layers = merged.get("layers") if isinstance(merged.get("layers"), dict) else {}
    scope = merged.get("scope") if isinstance(merged.get("scope"), dict) else {}
    patches = merged.get("patches") if isinstance(merged.get("patches"), dict) else {}
    out = {
        "enabled": _as_bool(merged.get("enabled"), True),
        "profile": str(merged.get("profile") or "authority").strip().lower() or "authority",
        "auto_apply": _as_bool(merged.get("auto_apply"), False),
        "layers": {
            "authority": _as_bool(layers.get("authority"), True),
            "inject": _as_bool(layers.get("inject"), True),
            "rules": _as_bool(layers.get("rules"), True),
        },
        "scope": {
            "include_platforms": _as_list(scope.get("include_platforms")),
            "exclude_platforms": _as_list(scope.get("exclude_platforms")),
            "include_profiles": _as_list(scope.get("include_profiles")),
            "exclude_profiles": _as_list(scope.get("exclude_profiles")),
            "exclude_sessions": _as_list(scope.get("exclude_sessions")),
            "cwd_rules": [r for r in (scope.get("cwd_rules") or []) if isinstance(r, dict)],
        },
        "patches": {
            "enabled": _as_bool(patches.get("enabled"), True),
            "ids": _as_list(patches.get("ids")),
        },
        "probe_ttl_minutes": _as_int(merged.get("probe_ttl_minutes"), 30, 1, 240),
        "eval_shadow": _as_bool(merged.get("eval_shadow"), True),
        "observers": _as_bool(merged.get("observers"), True),
        "middleware_llm_request": _as_bool(merged.get("middleware_llm_request"), False),
        "reserve_chars": _as_int(merged.get("reserve_chars"), 0, 0, 7000),
        "inject": {},
    }
    if out["profile"] not in PROFILES:
        out["profile"] = "authority"
    return out


def from_config(raw_config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    raw_config = raw_config if isinstance(raw_config, dict) else {}
    entries = ((raw_config.get("plugins") or {}).get("entries") or {}) if isinstance(raw_config.get("plugins"), dict) else {}
    entry = entries.get(PLUGIN_ID) if isinstance(entries, dict) else {}
    settings = entry.get("settings") if isinstance(entry, dict) else None
    return normalize(settings if isinstance(settings, dict) else {})


def selected_patch_ids(settings: Dict[str, Any]) -> List[str]:
    patches = settings.get("patches") or {}
    if not patches.get("enabled", True):
        return []
    return [str(x) for x in patches.get("ids", [])]


def get_dotted(obj: Any, path: str, default: Any = None) -> Any:
    node = obj
    for seg in path.split("."):
        if not isinstance(node, dict) or seg not in node:
            return default
        node = node[seg]
    return node


def set_dotted(obj: Dict[str, Any], path: str, value: Any) -> Dict[str, Any]:
    parts = path.split(".")
    node = obj
    for seg in parts[:-1]:
        nxt = node.get(seg)
        if not isinstance(nxt, dict):
            nxt = {}
            node[seg] = nxt
        node = nxt
    node[parts[-1]] = value
    return obj
