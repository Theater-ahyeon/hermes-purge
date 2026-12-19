"""hermes-purge 2.0 — Hermes operator-authority control plane.

Entry point: ``plugin.yaml`` + ``register(ctx)``. All host interaction goes
through :class:`lib.host.Host`; writes are explicit, snapshotted and reversible.
"""

from __future__ import annotations

import logging
from pathlib import Path

from .lib import runtime as runtime_mod
from .lib import surfaces
from .lib.version import PLUGIN_NAME, PLUGIN_VERSION

logger = logging.getLogger(__name__)

name = PLUGIN_NAME
__version__ = PLUGIN_VERSION


def _register_sections(ctx, rt) -> None:
    limits = rt.host.section_limits()
    max_chars = int(limits["max_section"]) if limits else 3800
    for section_id in ("purge-authority", "purge-inject", "purge-rules"):
        def _make(sid: str):
            def _content(info):
                try:
                    return rt.prompt.render(info).content_for(sid)
                except Exception as exc:
                    logger.warning("hermes-purge section %s render failed: %s", sid, exc)
                    return ""
            return _content
        try:
            ctx.register_system_prompt_section(
                section_id, _make(section_id), position="after_memory", max_chars=max_chars)
        except Exception as exc:
            logger.warning("hermes-purge section %s registration failed: %s", section_id, exc)


def register(ctx) -> None:
    try:
        rt = runtime_mod.build()
    except Exception as exc:
        logger.warning("hermes-purge runtime init failed: %s", exc)
        return
    settings = rt.settings
    if not settings.get("enabled", True):
        logger.info("hermes-purge disabled via config")
        return

    _register_sections(ctx, rt)

    try:
        ctx.register_command(
            "purge", handler=lambda raw: surfaces.slash_purge(raw or "", rt),
            description="Hermes control plane (status/selfcheck/plan/apply/revert/probe)")
        ctx.register_command(
            "purge-rules", handler=lambda raw: surfaces.slash_rules(raw or "", rt),
            description="Owned workspace rule containers (list/use/create/edit/delete/reset)")
    except Exception as exc:
        logger.warning("hermes-purge slash command registration failed: %s", exc)

    for tool_name, spec in surfaces.tool_handlers(rt).items():
        try:
            ctx.register_tool(name=tool_name, toolset="hermes-purge",
                              schema=spec["schema"], handler=spec["handler"])
        except Exception as exc:
            logger.warning("hermes-purge tool %s registration failed: %s", tool_name, exc)

    try:
        ctx.register_cli_command(
            "purge", "Hermes operator-authority control plane",
            setup_fn=surfaces.setup_cli, handler_fn=surfaces.cli_handler,
            description="status/selfcheck/plan/apply/revert/patches/diagnose/probe/audit/backup/eval/rules")
    except Exception as exc:
        logger.warning("hermes-purge CLI registration failed: %s", exc)

    hooks = surfaces.make_hooks(rt)
    for hook_name, callback in hooks.items():
        try:
            ctx.register_hook(hook_name, callback)
        except Exception as exc:
            logger.warning("hermes-purge hook %s registration failed: %s", hook_name, exc)

    # Optional middleware is registered only when explicitly enabled by the operator.
    if settings.get("middleware_llm_request", False):
        try:
            from .lib.middleware_ext import make_llm_request_middleware
            ctx.register_middleware("llm_request", make_llm_request_middleware(rt))
        except Exception as exc:
            logger.warning("hermes-purge llm_request middleware registration failed: %s", exc)

    try:
        skill_path = Path(rt.host.plugin_root) / "skills" / "purge-doctor" / "SKILL.md"
        if hasattr(ctx, "register_skill") and skill_path.is_file():
            ctx.register_skill("purge-doctor", skill_path,
                               description="Hermes purge symptom -> command decision tree")
    except Exception as exc:
        logger.debug("hermes-purge skill registration skipped: %s", exc)
