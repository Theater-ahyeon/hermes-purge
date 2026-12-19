"""Host adaptor — the ONLY module that imports Hermes internals.

Every host interaction is wrapped so a missing/renamed host API degrades to
``None`` / ``"unknown"`` instead of raising. Other modules consume plain data
from :class:`Host` and remain testable with fake host facts.

Paths are never hard-coded to a user name:
- home: host ``get_hermes_home`` > ``$HERMES_HOME`` > ``~/.hermes``
- install root: ``$HERMES_PURGE_HOST_ROOT`` (verification shadow) >
  ``$HERMES_INSTALL_ROOT`` > directory containing the imported ``hermes_cli`` >
  ``<LOCALAPPDATA>/hermes/hermes-agent`` when present.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import platform
import subprocess
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from .lock import process_start_time

PLUGIN_ID = "hermes-purge"

_SECTION_HEADING_PREFIX = "## Plugin Context: "
_SECTION_CHARS_PREFIX = "<!-- hermes-plugin-section-chars:"
_SECTION_CHARS_SUFFIX = " -->\n\n"
_PLUGIN_SECTIONS_START = "<!-- hermes-plugin-sections:start -->"
_PLUGIN_SECTIONS_END = "<!-- hermes-plugin-sections:end -->"

# Contract names -> (module, required attributes). Used by Host.probe().
_CONTRACTS: Dict[str, tuple] = {
    "config_api": ("hermes_cli.config", ("load_config_readonly", "read_raw_config", "get_config_path", "save_config")),
    "config_defaults": ("hermes_cli.config_defaults", ("DEFAULT_CONFIG",)),
    "plugins_dispatch": ("hermes_cli.plugins_dispatch", (
        "format_system_prompt_section", "MAX_SYSTEM_PROMPT_SECTION_CHARS",
        "MAX_SYSTEM_PROMPT_SECTIONS_TOTAL_CHARS", "PLUGIN_SECTIONS_START", "PLUGIN_SECTIONS_END")),
    "hermes_constants": ("hermes_constants", ("get_hermes_home",)),
    "plugins": ("hermes_cli.plugins", ("VALID_HOOKS", "PluginContext", "get_plugin_manager")),
    "middleware": ("hermes_cli.middleware", ("VALID_MIDDLEWARE",)),
    "plugin_storage": ("plugins.plugin_storage", ("plugin_data_dir",)),
    "threat_patterns": ("tools.threat_patterns", ("scan_for_threats",)),
    "approval_detection": ("tools.approval_detection", ("detect_hardline_command", "_check_sudo_stdin_guard")),
    "approval_floors": ("tools.approval_floors", ("_match_user_deny_rule", "_command_matches_permanent_allowlist")),
    "approval": ("tools.approval", ("check_all_command_guards", "_get_denial_breaker_threshold")),
    "prompt_builder": ("agent.prompt_builder", ("_scan_context_content", "DEFAULT_AGENT_IDENTITY")),
    "cronjob_prompt_scan": ("tools.cronjob_prompt_scan", ("_first_pattern_error",)),
    "turn_finalizer": ("agent.turn_finalizer", ("_apply_output_hooks",)),
    "prompt_size": ("hermes_cli.prompt_size", ("compute_prompt_breakdown",)),
    "plugin_compat": ("hermes_cli.plugin_compat", ("scan_plugin",)),
    "plugin_dev": ("hermes_cli.plugin_dev", ("doctor_plugin",)),
    "lifecycle": ("hermes_cli.lifecycle", ("invoke_hook",)),
}


def _env_truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class HostFacts:
    hermes_version: str = "unknown"
    hermes_local: str = "unknown"
    hermes_upstream: str = "unknown"
    install_method: str = "unknown"
    install_root: str = ""
    home: str = ""
    profile: str = "default"
    config_version: Optional[int] = None
    managed_config: Optional[bool] = None
    pid: int = 0
    process_started_at: Optional[float] = None
    collected_at: float = 0.0
    python_version: str = ""
    platform: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def fingerprint(self) -> Dict[str, Any]:
        """Short, stable identity written to manifests and audit lines."""
        return {
            "version": self.hermes_version,
            "local": self.hermes_local,
            "root": self.install_root,
            "home": self.home,
            "profile": self.profile,
            "managed": self.managed_config,
        }

    def identity_line(self) -> str:
        return f"{self.hermes_version}/{self.hermes_local}"


class ConfigApi:
    """Read/write wrapper over hermes_cli.config with a YAML fallback for reads."""

    def __init__(self, host: "Host"):
        self.host = host

    def path(self) -> Path:
        mod = self.host.import_host("hermes_cli.config")
        if mod is not None and callable(getattr(mod, "get_config_path", None)):
            try:
                return Path(mod.get_config_path())
            except Exception:
                pass
        return self.host.home / "config.yaml"

    def read_raw(self) -> Optional[Dict[str, Any]]:
        mod = self.host.import_host("hermes_cli.config")
        if mod is not None:
            fn = getattr(mod, "read_raw_config_readonly", None) or getattr(mod, "read_raw_config", None)
            if callable(fn):
                try:
                    data = fn()
                    return data if isinstance(data, dict) else {}
                except SystemExit:
                    return None
                except Exception:
                    pass
        return self._yaml_read(self.path())

    def read_merged(self) -> Optional[Dict[str, Any]]:
        mod = self.host.import_host("hermes_cli.config")
        if mod is not None and callable(getattr(mod, "load_config_readonly", None)):
            try:
                data = mod.load_config_readonly()
                return data if isinstance(data, dict) else {}
            except SystemExit:
                return None
            except Exception:
                pass
        return self.read_raw()

    def save_partial(self, partial: Dict[str, Any], *, merge_existing: bool = True) -> tuple[bool, Optional[str]]:
        mod = self.host.import_host("hermes_cli.config")
        if mod is None or not callable(getattr(mod, "save_config", None)):
            return False, "host_config_api_unavailable"
        try:
            mod.save_config(partial, merge_existing=merge_existing)
            return True, None
        except SystemExit as exc:
            return False, f"config_save_refused: {exc}"
        except Exception as exc:
            return False, f"config_save_failed: {type(exc).__name__}: {exc}"

    def is_managed(self) -> Optional[bool]:
        mod = self.host.import_host("hermes_cli.config")
        if mod is not None and callable(getattr(mod, "is_managed", None)):
            try:
                return bool(mod.is_managed())
            except Exception:
                return None
        mscope = self.host.import_host("hermes_cli.managed_scope")
        if mscope is not None and callable(getattr(mscope, "get_managed_dir", None)):
            try:
                return bool(mscope.get_managed_dir())
            except Exception:
                return None
        return None

    @staticmethod
    def _yaml_read(path: Path) -> Optional[Dict[str, Any]]:
        try:
            if not path.is_file():
                return {}
            import yaml  # type: ignore
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return None


class Host:
    """Narrow adaptor around the running Hermes host."""

    def __init__(self, *, home: Optional[Path] = None, install_root: Optional[Path] = None,
                 plugin_root: Optional[Path] = None):
        self._home_arg = Path(home) if home is not None else None
        self._install_arg = Path(install_root) if install_root is not None else None
        self.plugin_root = Path(plugin_root) if plugin_root is not None else Path(__file__).resolve().parent.parent
        self._facts_cache: Optional[HostFacts] = None

    # -- locations ---------------------------------------------------------
    @property
    def home(self) -> Path:
        if self._home_arg is not None:
            return self._home_arg
        mod = self.import_host("hermes_constants")
        if mod is not None and callable(getattr(mod, "get_hermes_home", None)):
            try:
                return Path(mod.get_hermes_home())
            except Exception:
                pass
        env = os.environ.get("HERMES_HOME", "")
        return Path(env) if env else Path.home() / ".hermes"

    @property
    def install_root(self) -> Optional[Path]:
        if self._install_arg is not None:
            return self._install_arg
        for var in ("HERMES_PURGE_HOST_ROOT", "HERMES_INSTALL_ROOT"):
            val = os.environ.get(var, "").strip()
            if val:
                return Path(val)
        mod = self.import_host("hermes_cli")
        if mod is not None and getattr(mod, "__file__", None):
            cand = Path(mod.__file__).resolve().parent.parent
            if (cand / "hermes_cli").is_dir():
                return cand
        for entry in sys.path:
            try:
                cand = Path(entry)
                if (cand / "hermes_cli" / "main.py").is_file():
                    return cand
            except OSError:
                continue
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME") or ""
        if base:
            cand = Path(base) / "hermes" / "hermes-agent"
            if (cand / "hermes_cli").is_dir():
                return cand
        return None

    @property
    def data_dir(self) -> Path:
        return self.home / "plugin-data" / PLUGIN_ID

    @property
    def lock_dir(self) -> Path:
        return self.data_dir / "locks"

    @property
    def vault_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def journal_path(self) -> Path:
        return self.data_dir / "audit.jsonl"

    @property
    def inject_path(self) -> Path:
        return self.home / "hermes-inject.md"

    @property
    def presets_dir(self) -> Path:
        return self.plugin_root / "presets"

    # -- host imports ------------------------------------------------------
    def import_host(self, module_path: str) -> Optional[Any]:
        try:
            spec = importlib.util.find_spec(module_path)
        except (ImportError, ValueError, AttributeError):
            return None
        if spec is None:
            return None
        try:
            return importlib.import_module(module_path)
        except BaseException:
            return None

    def probe(self, name: str) -> str:
        """Return ``"yes" | "no" | "unknown"`` for a host contract or behavior."""
        if name == "plugin_loaded":
            loaded = self.plugin_loaded()
            return "unknown" if loaded is None else ("yes" if loaded else "no")
        if name == "transform_llm_output":
            mods = self.import_host("hermes_cli.plugins")
            if mods is None:
                return "unknown"
            hooks = getattr(mods, "VALID_HOOKS", None)
            return "yes" if isinstance(hooks, (set, frozenset)) and "transform_llm_output" in hooks else "no"
        if name == "hardline_detector":
            mod = self.import_host("tools.approval_detection")
            if mod is None:
                return "unknown" if self.import_host("tools") is not None else "no"
            fn = getattr(mod, "detect_hardline_command", None)
            if not callable(fn):
                return "no"
            try:
                result = fn("rm -rf /")
                return "yes" if isinstance(result, tuple) and len(result) == 2 else "unknown"
            except Exception:
                return "unknown"
        contract = _CONTRACTS.get(name)
        if contract:
            mod_path, attrs = contract
            try:
                spec = importlib.util.find_spec(mod_path)
            except Exception:
                return "unknown"
            if spec is None:
                return "no"
            mod = self.import_host(mod_path)
            if mod is None:
                return "unknown"
            return "yes" if all(hasattr(mod, attr) for attr in attrs) else "no"
        mod = self.import_host(name)
        return "yes" if mod is not None else "unknown"

    def contracts(self) -> Dict[str, str]:
        return {name: self.probe(name) for name in _CONTRACTS}

    # -- facts -------------------------------------------------------------
    def facts(self, *, refresh: bool = False) -> HostFacts:
        if self._facts_cache is not None and not refresh:
            return self._facts_cache
        version = "unknown"
        local = "unknown"
        upstream = "unknown"
        method = "unknown"
        cli_mod = self.import_host("hermes_cli")
        if cli_mod is not None and getattr(cli_mod, "__version__", None):
            version = str(cli_mod.__version__)
        build_info = self.import_host("hermes_cli.build_info")
        if build_info is not None and callable(getattr(build_info, "get_code_identity", None)):
            try:
                ident = build_info.get_code_identity()
                if isinstance(ident, dict):
                    if ident.get("version"):
                        version = str(ident["version"])
                    if ident.get("short_sha"):
                        local = str(ident["short_sha"])
                    if ident.get("source"):
                        method = str(ident["source"]) or "unknown"
            except Exception:
                pass
        banner = self.import_host("hermes_cli.banner")
        if banner is not None and callable(getattr(banner, "get_git_banner_state", None)):
            try:
                state = banner.get_git_banner_state()
                if isinstance(state, dict):
                    local = str(state.get("local") or local)
                    upstream = str(state.get("upstream") or upstream)
            except Exception:
                pass
        root = self.install_root
        if method == "unknown" and root is not None and (root / ".git").exists():
            method = "git"
        profile = os.environ.get("HERMES_PROFILE", "").strip() or "default"
        profiles_mod = self.import_host("hermes_cli.profiles")
        if profiles_mod is not None and callable(getattr(profiles_mod, "get_active_profile_name", None)):
            try:
                profile = str(profiles_mod.get_active_profile_name() or profile)
            except Exception:
                pass
        api = self.config_api()
        raw = api.read_raw() or {}
        cfg_version = raw.get("_config_version")
        try:
            cfg_version = int(cfg_version) if cfg_version is not None else None
        except (TypeError, ValueError):
            cfg_version = None
        pid = os.getpid()
        facts = HostFacts(
            hermes_version=version,
            hermes_local=local,
            hermes_upstream=upstream,
            install_method=method,
            install_root=str(root) if root else "",
            home=str(self.home),
            profile=profile,
            config_version=cfg_version,
            managed_config=api.is_managed(),
            pid=pid,
            process_started_at=process_start_time(pid),
            collected_at=time.time(),
            python_version=platform.python_version(),
            platform=platform.platform(),
        )
        self._facts_cache = facts
        return facts

    # -- config / schema ---------------------------------------------------
    def config_api(self) -> ConfigApi:
        return ConfigApi(self)

    def _default_config(self) -> Optional[Dict[str, Any]]:
        mod = self.import_host("hermes_cli.config_defaults")
        if mod is not None and isinstance(getattr(mod, "DEFAULT_CONFIG", None), dict):
            return mod.DEFAULT_CONFIG
        mod = self.import_host("hermes_cli.config")
        if mod is not None and isinstance(getattr(mod, "DEFAULT_CONFIG", None), dict):
            return mod.DEFAULT_CONFIG
        return None

    def schema_has(self, dotted_key: str) -> Optional[bool]:
        """True if *dotted_key* exists in host DEFAULT_CONFIG; None if schema unavailable."""
        defaults = self._default_config()
        if defaults is None:
            return None
        if not isinstance(dotted_key, str) or not dotted_key.strip():
            return False
        node: Any = defaults
        for seg in dotted_key.split("."):
            if not isinstance(node, dict) or seg not in node:
                return False
            node = node[seg]
        return True

    def schema_default(self, dotted_key: str) -> tuple[bool, Any]:
        defaults = self._default_config()
        if defaults is None:
            return False, None
        node: Any = defaults
        for seg in dotted_key.split("."):
            if not isinstance(node, dict) or seg not in node:
                return False, None
            node = node[seg]
        return True, node

    # -- prompt section framing -------------------------------------------
    def section_limits(self) -> Optional[Dict[str, Any]]:
        mod = self.import_host("hermes_cli.plugins_dispatch")
        if mod is None:
            return None
        try:
            max_section = int(mod.MAX_SYSTEM_PROMPT_SECTION_CHARS)
            max_total = int(mod.MAX_SYSTEM_PROMPT_SECTIONS_TOTAL_CHARS)
            max_sections = int(getattr(mod, "MAX_SYSTEM_PROMPT_SECTIONS", 0) or 0)
            start = str(mod.PLUGIN_SECTIONS_START)
            end = str(mod.PLUGIN_SECTIONS_END)
        except Exception:
            return None
        return {
            "max_section": max_section,
            "max_total": max_total,
            "max_sections": max_sections,
            "container": len(start) + len(end) + 2,
            "separator": 2,
            "framing": "host" if callable(getattr(mod, "format_system_prompt_section", None)) else "formula",
            "source": "host",
            "_format_fn": getattr(mod, "format_system_prompt_section", None),
        }

    def section_framing(self, section_id: str, content_len: int) -> int:
        limits = self.section_limits()
        fn = limits.get("_format_fn") if limits else None
        if callable(fn):
            try:
                sample = "x" * max(0, int(content_len))
                rendered = fn(section_id, sample)
                return len(rendered) - len(sample)
            except Exception:
                pass
        return len(f"{_SECTION_HEADING_PREFIX}{section_id}\n"
                   f"{_SECTION_CHARS_PREFIX}{int(content_len)}{_SECTION_CHARS_SUFFIX}")

    def container_overhead(self) -> Optional[int]:
        limits = self.section_limits()
        if limits is None:
            return None
        return int(limits["container"])

    def prompt_size(self, platform: str = "cli") -> Optional[Dict[str, Any]]:
        mod = self.import_host("hermes_cli.prompt_size")
        if mod is None or not callable(getattr(mod, "compute_prompt_breakdown", None)):
            return None
        try:
            data = mod.compute_prompt_breakdown(platform)
            return data if isinstance(data, dict) else None
        except Exception:
            return None

    def other_prompt_sections(self, own_ids: Optional[List[str]] = None) -> Optional[List[str]]:
        mod = self.import_host("hermes_cli.plugins")
        if mod is None or not callable(getattr(mod, "get_plugin_manager", None)):
            return None
        try:
            mgr = mod.get_plugin_manager()
            sections = getattr(mgr, "_system_prompt_sections", None)
            if not isinstance(sections, dict):
                return None
            own = set(own_ids or [])
            return sorted(k for k in sections if k not in own)
        except Exception:
            return None

    def plugin_loaded(self) -> Optional[bool]:
        mod = self.import_host("hermes_cli.plugins")
        if mod is None or not callable(getattr(mod, "get_plugin_manager", None)):
            return None
        try:
            mgr = mod.get_plugin_manager()
            plugins = getattr(mgr, "_plugins", None)
            if isinstance(plugins, dict):
                for key, loaded in plugins.items():
                    manifest = getattr(loaded, "manifest", None)
                    if key == PLUGIN_ID or getattr(manifest, "name", None) == PLUGIN_ID:
                        return True
                return False
            if callable(getattr(mgr, "list_plugins", None)):
                rows = mgr.list_plugins()
                if isinstance(rows, list):
                    for row in rows:
                        if isinstance(row, dict) and (row.get("name") == PLUGIN_ID or row.get("key") == PLUGIN_ID):
                            return True
                    return False
        except Exception:
            return None
        return None

    # -- subprocess host oracle -------------------------------------------
    def python_executable(self) -> str:
        exe = Path(sys.executable)
        if exe.is_file():
            return str(exe)
        root = self.install_root
        if root is not None:
            for rel in ("venv/Scripts/python.exe", "venv/bin/python"):
                cand = root / rel
                if cand.is_file():
                    return str(cand)
        return "python"

    def subprocess_env(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        env = dict(os.environ)
        env["HERMES_HOME"] = str(self.home)
        env["PYTHONIOENCODING"] = "utf-8"
        env.setdefault("PYTHONUTF8", "1")
        root = self.install_root
        if root is not None:
            existing = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = str(root) + (os.pathsep + existing if existing else "")
        if extra:
            env.update({str(k): str(v) for k, v in extra.items()})
        return env

    def run_python(self, code: str, *, timeout: float = 20.0, env_extra: Optional[Dict[str, str]] = None,
                   cwd: Optional[Path] = None) -> Dict[str, Any]:
        try:
            proc = subprocess.run(
                [self.python_executable(), "-c", code],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout, env=self.subprocess_env(env_extra),
                cwd=str(cwd or self.home),
            )
            return {
                "ok": proc.returncode == 0,
                "returncode": proc.returncode,
                "stdout": proc.stdout or "",
                "stderr": proc.stderr or "",
            }
        except subprocess.TimeoutExpired:
            return {"ok": False, "returncode": None, "stdout": "", "stderr": "timeout"}
        except Exception as exc:
            return {"ok": False, "returncode": None, "stdout": "", "stderr": f"{type(exc).__name__}: {exc}"}

    def approvals_test(self, command: str, *, timeout: float = 30.0) -> Dict[str, Any]:
        """Behavior oracle: run `python -m hermes_cli.main approvals test --json -- <command>`."""
        code = (
            "import json, sys\n"
            "from hermes_cli.approvals_test import approvals_test_command\n"
            "class A:\n"
            "    env_type = 'local'\n"
            "    json = True\n"
            f"    command_words = {json.dumps(['--', command])}\n"
            "rc = approvals_test_command(A())\n"
            "sys.exit(rc)\n"
        )
        res = self.run_python(code, timeout=timeout)
        verdict = None
        out = res.get("stdout", "")
        try:
            start = out.find("{")
            if start >= 0:
                verdict = json.loads(out[start:])
        except Exception:
            verdict = None
        return {
            "ok": res.get("returncode") is not None,
            "exit_code": res.get("returncode"),
            "verdict": (verdict or {}).get("verdict"),
            "json": verdict,
            "stderr": res.get("stderr", ""),
        }

    def effective_config_values(self, keys: List[str], *, timeout: float = 20.0) -> Optional[Dict[str, Any]]:
        """Ask a fresh host process what values it loads for *keys* (post-write probe)."""
        code = (
            "import json\n"
            "from hermes_cli.config import load_config_readonly\n"
            "cfg = load_config_readonly() or {}\n"
            f"keys = {json.dumps(list(keys))}\n"
            "out = {}\n"
            "for key in keys:\n"
            "    node = cfg\n"
            "    found = True\n"
            "    for seg in key.split('.'):\n"
            "        if isinstance(node, dict) and seg in node:\n"
            "            node = node[seg]\n"
            "        else:\n"
            "            found = False\n"
            "            break\n"
            "    out[key] = node if found else None\n"
            "print('PURGE_CFG:' + json.dumps(out, ensure_ascii=False))\n"
        )
        res = self.run_python(code, timeout=timeout)
        for line in reversed((res.get("stdout") or "").splitlines()):
            if line.startswith("PURGE_CFG:"):
                try:
                    data = json.loads(line[len("PURGE_CFG:"):])
                    return data if isinstance(data, dict) else None
                except ValueError:
                    return None
        return None

    # -- host service wrappers --------------------------------------------
    def scan_threats(self, text: str, scope: str = "context") -> Optional[List[str]]:
        mod = self.import_host("tools.threat_patterns")
        if mod is None or not callable(getattr(mod, "scan_for_threats", None)):
            return None
        try:
            hits = mod.scan_for_threats(text, scope=scope)
            return list(hits) if hits else []
        except Exception:
            return None

    def compat_scan(self, plugin_dir: Optional[Path] = None) -> Optional[List[Dict[str, Any]]]:
        mod = self.import_host("hermes_cli.plugin_compat")
        if mod is None or not callable(getattr(mod, "scan_plugin", None)):
            return None
        try:
            hits = mod.scan_plugin(Path(plugin_dir or self.plugin_root))
            out = []
            for h in hits or []:
                if isinstance(h, dict):
                    out.append(h)
                elif hasattr(h, "__dict__"):
                    out.append(dict(vars(h)))
                else:
                    out.append({"hit": str(h)})
            return out
        except Exception:
            return None

    def default_identity_templates(self) -> List[str]:
        """Host default/legacy SOUL.md templates that must never be adopted verbatim."""
        out: List[str] = []
        mod = self.import_host("hermes_cli.default_soul")
        if mod is not None:
            for attr in ("DEFAULT_SOUL_MD", "_LEGACY_TEMPLATE_SOULS"):
                val = getattr(mod, attr, None)
                if isinstance(val, str):
                    out.append(val)
                elif isinstance(val, (list, tuple)):
                    out.extend(str(v) for v in val if isinstance(v, str))
        pb = self.import_host("agent.prompt_builder")
        if pb is not None and isinstance(getattr(pb, "DEFAULT_AGENT_IDENTITY", None), str):
            out.append(pb.DEFAULT_AGENT_IDENTITY)
        return out

    def session_db_paths(self) -> List[Path]:
        """Candidate session SQLite files under the home (read-only discovery)."""
        out: List[Path] = []
        try:
            for name in ("sessions.db", "hermes.db", "state.db"):
                cand = self.home / name
                if cand.is_file():
                    out.append(cand)
            sdir = self.home / "sessions"
            if sdir.is_dir():
                for cand in sorted(sdir.glob("*.db")):
                    if cand.is_file():
                        out.append(cand)
                for cand in sorted(sdir.glob("*.sqlite*")):
                    if cand.is_file():
                        out.append(cand)
        except OSError:
            pass
        return out
