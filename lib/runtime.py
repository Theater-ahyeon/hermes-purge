"""Composition root: build the control-plane modules from one Host + settings."""

from __future__ import annotations

from typing import Any, Dict, Optional

from . import settings as settings_mod
from .configplan import ConfigPlan
from .diag import Diag
from .eval import Eval
from .host import Host
from .journal import Journal
from .patchbook import PatchBook
from .probe import Probe
from .prompt import Prompt
from .rules import Rules
from .vault import Vault


class Runtime:
    def __init__(self, host: Optional[Host] = None, settings: Optional[Dict[str, Any]] = None):
        self.host = host or Host()
        if settings is None:
            raw = self.host.config_api().read_raw()
            settings = settings_mod.from_config(raw if isinstance(raw, dict) else {})
        self.settings = settings
        self.journal = Journal(self.host.journal_path)
        self.vault = Vault(self.host.vault_dir, self.host)
        self.patchbook = PatchBook(self.host, self.settings, vault=self.vault, journal=self.journal)
        self.rules = Rules(self.host, vault=self.vault, journal=self.journal)
        ttl = int(self.settings.get("probe_ttl_minutes") or 30) * 60
        self.probe = Probe(self.host, ttl_seconds=ttl, journal=self.journal)
        self.prompt = Prompt(
            self.host, self.settings, vault=self.vault, journal=self.journal,
            rules_text_fn=self.rules.active_text, probe_nonce_fn=self.probe.active_nonce,
        )
        self.plan = ConfigPlan(self.host, vault=self.vault, journal=self.journal)
        self.eval = Eval(self.host, journal=self.journal)
        self.diag = Diag(
            self.host, self.settings, journal=self.journal, vault=self.vault,
            prompt=self.prompt, patchbook=self.patchbook, rules=self.rules, probe=self.probe,
        )


def build() -> Runtime:
    return Runtime()
