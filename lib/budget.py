"""Budget — host-measured prompt section allocation.

Never assumes 4000/8000. Limits and per-section framing come from the host
adaptor (``Host.section_limits`` / ``Host.section_framing``). When the host
cannot report limits, the layout state is ``unknown`` instead of quietly
claiming a fit.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Dict, List, Optional


@dataclass
class Section:
    id: str
    content: str
    priority: int = 0
    source: str = ""
    path: str = ""
    truncation_note: str = "[hermes-purge: 截断 {n} 字符]"
    cap: Optional[int] = None
    truncated: bool = False
    used: int = 0
    limit: int = 0
    rendered: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id, "chars": len(self.content), "used": self.used,
            "limit": self.limit, "rendered": self.rendered,
            "truncated": self.truncated, "source": self.source, "path": self.path,
        }


@dataclass
class Layout:
    state: str
    limits_source: str
    sections: List[Dict[str, Any]] = field(default_factory=list)
    rendered_total: Optional[int] = None
    host_total_limit: Optional[int] = None
    max_section: Optional[int] = None
    other_plugins: Dict[str, Any] = field(default_factory=dict)
    truncated: List[str] = field(default_factory=list)
    detail: str = ""
    hint: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @property
    def ok(self) -> bool:
        return self.state == "ok"


def _truncate_with_note(text: str, budget: int, note_tpl: str, path: str) -> tuple[str, int]:
    if budget <= 0:
        return "", len(text)
    if len(text) <= budget:
        return text, 0
    # Reserve room for a note whose own length depends on the dropped count; iterate twice.
    dropped = len(text) - budget
    for _ in range(3):
        note = note_tpl.format(n=dropped)
        if path and "{path}" not in note_tpl:
            note = f"[hermes-purge: 截断 {dropped} 字符，剩余内容见 {path}]"
        keep = max(0, budget - len(note))
        new_dropped = len(text) - keep
        if new_dropped == dropped:
            break
        dropped = new_dropped
    note = note_tpl.format(n=dropped)
    if path and "{path}" not in note_tpl:
        note = f"[hermes-purge: 截断 {dropped} 字符，剩余内容见 {path}]"
    keep = max(0, budget - len(note))
    return text[:keep] + note, len(text) - keep


class Budget:
    """Allocate host section budget across named sections."""

    def __init__(self, host: Any, *, reserve_chars: int = 0, other_sections: Optional[List[str]] = None):
        self.host = host
        self.reserve_chars = max(0, int(reserve_chars or 0))
        self.other_sections = list(other_sections or [])

    def allocate(self, sections: List[Section]) -> Layout:
        limits = None
        try:
            limits = self.host.section_limits()
        except Exception:
            limits = None
        if not isinstance(limits, dict):
            return Layout(
                state="unknown", limits_source="unavailable",
                sections=[s.to_dict() for s in sections],
                detail="host section limits unavailable",
                hint="host compatibility layer could not read plugins_dispatch constants",
            )
        max_section = int(limits.get("max_section") or 0)
        max_total = int(limits.get("max_total") or 0)
        container = int(limits.get("container") or 0)
        separator = int(limits.get("separator", 2))
        if max_section <= 0 or max_total <= 0:
            return Layout(
                state="unknown", limits_source=str(limits.get("source") or "host"),
                sections=[s.to_dict() for s in sections],
                detail="host reported non-positive section limits",
            )
        framing_fn: Callable[[str, int], int] = self.host.section_framing
        other_overhead = 0
        for sid in self.other_sections:
            try:
                other_overhead += framing_fn(sid, 0) + separator
            except Exception:
                other_overhead += 0
        total_available = max_total - container - other_overhead - self.reserve_chars
        # Iterate once to account for the digit count inside each section's char marker.
        used_total = 0
        layout_sections: List[Dict[str, Any]] = []
        truncated: List[str] = []
        overflow = False
        for idx, sec in enumerate(sections):
            content = sec.content
            remaining = total_available - used_total
            if idx > 0:
                remaining -= separator
            section_cap = max_section if sec.cap is None else max(0, min(max_section, int(sec.cap)))
            budget = max(0, min(section_cap, remaining))
            rendered_overhead = framing_fn(sec.id, len(content))
            content_budget = max(0, budget - rendered_overhead)
            if len(content) > content_budget:
                content, dropped = _truncate_with_note(content, content_budget, sec.truncation_note, sec.path)
                sec.truncated = True
                truncated.append(sec.id)
                rendered_overhead = framing_fn(sec.id, len(content))
                content_budget = max(0, budget - rendered_overhead)
            sec.content = content
            sec.used = len(content)
            sec.limit = content_budget
            sec.rendered = framing_fn(sec.id, len(content)) + len(content)
            used_total += sec.rendered + (separator if idx > 0 else 0)
            layout_sections.append(sec.to_dict())
        rendered_total = container + used_total
        if rendered_total > max_total:
            overflow = True
        return Layout(
            state="broken" if overflow else "ok",
            limits_source=str(limits.get("source") or "host"),
            sections=layout_sections,
            rendered_total=rendered_total,
            host_total_limit=max_total,
            max_section=max_section,
            other_plugins={"sections": len(self.other_sections), "ids": self.other_sections,
                           "reserved_chars": other_overhead + self.reserve_chars},
            truncated=truncated,
            detail=(f"section budget ok ({rendered_total}/{max_total})" if not overflow
                    else f"section budget overflow ({rendered_total}/{max_total})"),
            hint="" if not overflow else "reduce inject/rules text or disable a layer",
        )
