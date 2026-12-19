"""Optional llm_request middleware (default off).

Per X7 evidence, request-local middleware cannot corrupt the persisted frozen
prompt, but rewriting system incorrectly can drop cache_control markers or
change the stable prefix. This implementation only ever APPENDS the canonical
plugin container at the very end of the system content when it is missing; it
never touches content that already carries our sections, preserves message
content parts and their cache_control markers, and produces deterministic
bytes (probe nonce omitted from the middleware render).
"""

from __future__ import annotations

import copy
import types
from typing import Any, Dict, Optional

_START = "<!-- hermes-plugin-sections:start -->"
_END = "<!-- hermes-plugin-sections:end -->"


def _flatten(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "\n".join(parts)
    return ""


def _canonical_container(rt: Any, sections: list) -> str:
    pairs = [(s.id, s.content) for s in sections if str(s.content).strip()]
    if not pairs:
        return ""
    host_mod = rt.host.import_host("hermes_cli.plugins_dispatch")
    fn = getattr(host_mod, "format_system_prompt_sections", None) if host_mod is not None else None
    if callable(fn):
        try:
            objs = [types.SimpleNamespace(id=sid, content=content) for sid, content in pairs]
            rendered = fn(objs)
            if isinstance(rendered, str) and rendered.startswith(_START) and rendered.endswith(_END):
                return rendered
        except Exception:
            pass
    blocks = []
    for sid, content in pairs:
        blocks.append(f"## Plugin Context: {sid}\n"
                      f"<!-- hermes-plugin-section-chars:{len(content)} -->\n\n{content}")
    return f"{_START}\n" + "\n\n".join(blocks) + f"\n{_END}"


def make_llm_request_middleware(rt: Any):
    def middleware(request: Optional[Dict[str, Any]] = None, **kwargs):
        if not isinstance(request, dict):
            return None
        messages = request.get("messages")
        if not isinstance(messages, list):
            return None
        sys_index = None
        for idx, msg in enumerate(messages):
            if isinstance(msg, dict) and msg.get("role") == "system":
                sys_index = idx
                break
        if sys_index is None:
            return None
        sys_msg = messages[sys_index]
        content = sys_msg.get("content")
        text = _flatten(content)
        # Idempotent: never touch a system prompt that already carries our sections.
        if _START in text or "## Plugin Context: purge-" in text:
            return None
        info = {
            "session_id": str(kwargs.get("session_id") or ""),
            "platform": str(kwargs.get("platform") or ""),
            "profile_name": str(kwargs.get("profile_name") or rt.host.facts().profile),
            "cwd": str(kwargs.get("cwd") or ""),
        }
        try:
            rendered = rt.prompt.render(info, include_nonce=False)
        except Exception:
            return None
        container = _canonical_container(rt, rendered.sections)
        if not container:
            return None
        new_req = copy.deepcopy(request)
        new_messages = new_req.get("messages")
        new_sys = new_messages[sys_index]
        new_content = new_sys.get("content")
        if isinstance(new_content, str):
            new_sys["content"] = new_content + ("\n\n" if new_content else "") + container
        elif isinstance(new_content, list):
            appended = False
            for item in reversed(new_content):
                if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str):
                    item["text"] = item["text"] + ("\n\n" if item["text"] else "") + container
                    appended = True
                    break
            if not appended:
                new_content.append({"type": "text", "text": container})
        else:
            return None
        try:
            rt.journal.append("middleware.llm_request", actor="hook", data={
                "sections": [s.id for s in rendered.sections],
                "chars": len(container),
            })
        except Exception:
            pass
        return {"request": new_req, "source": "hermes-purge",
                "reason": "restore missing purge sections at system end"}

    return middleware
