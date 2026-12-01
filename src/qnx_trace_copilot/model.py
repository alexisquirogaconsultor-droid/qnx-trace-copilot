from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Event:
    """One kernel event, after timestamps have been reconstructed."""

    line_no: int
    cycles: int
    cpu: int
    class_name: str
    event_name: str
    params: dict[str, Any]
    raw: str

    @property
    def pid(self) -> int | None:
        return _as_int(self.params.get("pid"))

    @property
    def tid(self) -> int | None:
        return _as_int(self.params.get("tid"))

    @property
    def priority(self) -> int | None:
        for key in ("priority", "prio"):
            if key in self.params:
                return _as_int(self.params[key])
        return None

    @property
    def thread_key(self) -> tuple[int, int] | None:
        if self.pid is None or self.tid is None:
            return None
        return (self.pid, self.tid)


@dataclass
class Trace:
    """A parsed traceprinter document."""

    header: dict[str, str] = field(default_factory=dict)
    events: list[Event] = field(default_factory=list)
    source: str = ""
    synthetic: bool = False

    @property
    def cycles_per_sec(self) -> int | None:
        raw = self.header.get("TRACE_CYCLES_PER_SEC")
        return _as_int(raw) if raw is not None else None

    def ns(self, cycles: int, origin: int | None = None) -> float | None:
        """Convert a cycle count to nanoseconds from origin (default: first event)."""
        cps = self.cycles_per_sec
        if not cps:
            return None
        if origin is None:
            origin = self.events[0].cycles if self.events else 0
        return (cycles - origin) * 1e9 / cps

    def duration_ns(self, start_cycles: int, end_cycles: int) -> float | None:
        cps = self.cycles_per_sec
        if not cps:
            return None
        return (end_cycles - start_cycles) * 1e9 / cps

    def process_name(self, pid: int) -> str | None:
        """Return the latest process name (exec updates PROCCREATE_NAME)."""
        name = None
        for ev in self.events:
            if ev.class_name == "PROCESS" and ev.event_name == "PROCCREATE_NAME":
                ev_pid = ev.pid if ev.pid is not None else _as_int(ev.params.get("pid"))
                if ev_pid == pid:
                    n = ev.params.get("name")
                    if n:
                        name = str(n)
        return name


@dataclass(frozen=True)
class Finding:
    kind: str
    severity: str
    summary: str
    detail: str
    start_cycles: int
    end_cycles: int
    evidence: tuple[int, ...]  # event line numbers
    recommendation: str

    def duration_ns(self, trace: Trace) -> float | None:
        return trace.duration_ns(self.start_cycles, self.end_cycles)


def _as_int(value: Any) -> int | None:
    if value is None:
        return None
    if isinstance(value, int):
        return value
    text = str(value).strip().rstrip(",")
    try:
        if text.lower().startswith("0x"):
            return int(text, 16)
        return int(text, 10)
    except ValueError:
        return None
