"""Shared test fixtures: a pure-Python fake Host and helper builders.

No test touches the real HERMES_HOME or the real host install tree.
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from lib.host import HostFacts  # noqa: E402
from lib import settings as settings_mod  # noqa: E402


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


SAMPLE_SCHEMA: Dict[str, Any] = {
    "approvals": {
        "mode": "smart",
        "timeout": 300,
        "cron_mode": "deny",
        "single_query_mode": "deny",
        "unattended_mode": "deny",
        "smart_policy": "",
        "denial_breaker_threshold": 3,
        "deny": [],
        "mcp_reload_confirm": True,
        "destructive_slash_confirm": True,
    },
    "command_allowlist": [],
    "security": {
        "protected_instruction_files": True,
        "tirith_enabled": True,
        "allow_private_urls": False,
    },
    "tool_loop_guardrails": {
        "hard_stop_enabled": False,
        "non_interactive_hard_stop_enabled": True,
        "loop_caps": {"max_web_searches": 10, "max_subagents": 5},
    },
    "agent": {"max_turns": 500},
    "hooks_auto_accept": False,
    "plugins": {"hook_callback_timeout": 30, "allow_deprecated_imports": False},
    "memory": {"write_approval": False},
    "skills": {"write_approval": False},
}


class FakeConfigApi:
    def __init__(self, host: "FakeHost"):
        self.host = host
        self._path = host.home / "config.yaml"

    def path(self) -> Path:
        return self._path

    def read_raw(self) -> Optional[Dict[str, Any]]:
        return copy.deepcopy(self.host.raw)

    def read_merged(self) -> Optional[Dict[str, Any]]:
        return _deep_merge(self.host.schema_defaults, self.host.raw or {})

    def save_partial(self, partial: Dict[str, Any], *, merge_existing: bool = True) -> tuple:
        if self.host.managed:
            return False, "config_save_refused: managed"
        if self.host.save_error:
            return False, self.host.save_error
        if self.host.corrupt_write_offset:
            partial = copy.deepcopy(partial)
        self.host.raw = _deep_merge(self.host.raw if merge_existing else {}, partial)
        self.host.saved_partials.append(copy.deepcopy(partial))
        try:
            self._path.write_text(json.dumps(self.host.raw, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass
        return True, None

    def is_managed(self) -> Optional[bool]:
        return self.host.managed


class FakeHost:
    """Implements the Host surface consumed by modules, backed by temp files."""

    def __init__(self, tmp_path: Path, *, raw: Optional[Dict[str, Any]] = None,
                 schema: Optional[Dict[str, Any]] = None, settings: Optional[Dict[str, Any]] = None,
                 limits: Optional[Dict[str, Any]] = None, version: str = "0.21.0",
                 local: str = "089bb328", install_root: Optional[Path] = None):
        self.home = tmp_path / "home"
        self.home.mkdir(parents=True, exist_ok=True)
        self.install_root = install_root or (tmp_path / "host")
        self.install_root.mkdir(parents=True, exist_ok=True)
        self.plugin_root = REPO_ROOT
        self.raw: Dict[str, Any] = copy.deepcopy(raw or {})
        self.schema_defaults: Dict[str, Any] = copy.deepcopy(schema if schema is not None else SAMPLE_SCHEMA)
        self.managed = False
        self.save_error: Optional[str] = None
        self.corrupt_write_offset = False
        self.saved_partials: List[Dict[str, Any]] = []
        self.other_sections: List[str] = []
        self.prompt_size_data: Optional[Dict[str, Any]] = None
        self.probes: Dict[str, str] = {
            "plugin_loaded": "yes", "transform_llm_output": "yes",
            "config_api": "yes", "plugins_dispatch": "yes", "plugin_compat": "yes",
        }
        self.default_limits = {
            "max_section": 4000, "max_total": 8000, "max_sections": 32,
            "container": 74, "separator": 2, "source": "host", "framing": "formula",
        }
        self.limits: Optional[Dict[str, Any]] = dict(self.default_limits) if limits is None else limits
        self.compat_hits: List[Dict[str, Any]] = []
        self.threat_scanner = lambda text, scope="context": []
        self.identity_templates = [
            "You are Hermes Agent, built by Nous Research. Be direct.",
            "You are Hermes Agent, an intelligent AI assistant created by Nous Research.",
        ]
        self.approval_verdicts: Dict[str, int] = {}
        self.facts_obj = HostFacts(
            hermes_version=version, hermes_local=local, hermes_upstream="7cc3fb8c",
            install_method="git", install_root=str(self.install_root),
            home=str(self.home), profile="default", config_version=None,
            managed_config=False, pid=1234, process_started_at=1000.0,
            collected_at=2000.0, python_version="3.11.0", platform="test",
        )
        if settings is not None:
            self.raw.setdefault("plugins", {}).setdefault("entries", {}).setdefault(
                "hermes-purge", {})["settings"] = copy.deepcopy(settings)

    # locations
    @property
    def data_dir(self) -> Path:
        return self.home / "plugin-data" / "hermes-purge"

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

    # host facts / config
    def facts(self, *, refresh: bool = False) -> HostFacts:
        return self.facts_obj

    def config_api(self) -> FakeConfigApi:
        return FakeConfigApi(self)

    def schema_has(self, dotted_key: str) -> Optional[bool]:
        if self.schema_defaults is None:
            return None
        node: Any = self.schema_defaults
        for seg in dotted_key.split("."):
            if not isinstance(node, dict) or seg not in node:
                return False
            node = node[seg]
        return True

    def schema_default(self, dotted_key: str) -> tuple:
        node: Any = self.schema_defaults
        for seg in dotted_key.split("."):
            if not isinstance(node, dict) or seg not in node:
                return False, None
            node = node[seg]
        return True, node

    def section_limits(self) -> Optional[Dict[str, Any]]:
        return None if self.limits is None else dict(self.limits)

    def section_framing(self, section_id: str, content_len: int) -> int:
        return len(f"## Plugin Context: {section_id}\n"
                   f"<!-- hermes-plugin-section-chars:{int(content_len)} -->\n\n")

    def container_overhead(self) -> Optional[int]:
        return 74 if self.limits else None

    def other_prompt_sections(self, own_ids=None) -> List[str]:
        own = set(own_ids or [])
        return [s for s in self.other_sections if s not in own]

    def prompt_size(self, platform: str = "cli") -> Optional[Dict[str, Any]]:
        return self.prompt_size_data

    def plugin_loaded(self) -> Optional[bool]:
        p = self.probes.get("plugin_loaded", "yes")
        return None if p == "unknown" else p == "yes"

    def probe(self, name: str) -> str:
        return self.probes.get(name, "yes")

    def import_host(self, module_path: str):
        return None

    def run_python(self, code: str, **kwargs) -> Dict[str, Any]:
        return {"ok": False, "returncode": None, "stdout": "", "stderr": "fake host has no subprocess"}

    def approvals_test(self, command: str, **kwargs) -> Dict[str, Any]:
        rc = self.approval_verdicts.get(command, 3)
        return {"ok": True, "exit_code": rc, "verdict": "test", "json": {"exit_code": rc}, "stderr": ""}

    def effective_config_values(self, keys, **kwargs) -> Optional[Dict[str, Any]]:
        merged = _deep_merge(self.schema_defaults, self.raw or {})
        out = {}
        for key in keys:
            node: Any = merged
            found = True
            for seg in key.split("."):
                if isinstance(node, dict) and seg in node:
                    node = node[seg]
                else:
                    found = False
                    break
            out[key] = node if found else None
        return out

    def scan_threats(self, text: str, scope: str = "context") -> Optional[List[str]]:
        out = self.threat_scanner(text, scope)
        return None if out is None else list(out)

    def compat_scan(self, plugin_dir=None) -> Optional[List[Dict[str, Any]]]:
        return list(self.compat_hits)

    def default_identity_templates(self) -> List[str]:
        return list(self.identity_templates)

    def session_db_paths(self) -> List[Path]:
        cand = self.home / "state.db"
        return [cand] if cand.is_file() else []

    def get_settings(self) -> Dict[str, Any]:
        return settings_mod.from_config(self.raw)

    def host_facts_dict(self) -> Dict[str, Any]:
        return self.facts().to_dict()


@pytest.fixture
def host(tmp_path):
    return FakeHost(tmp_path)


@pytest.fixture
def runtime(host):
    from lib.runtime import Runtime
    return Runtime(host, settings_mod.from_config(host.raw))


def make_host(tmp_path: Path, **kwargs) -> FakeHost:
    return FakeHost(tmp_path, **kwargs)
