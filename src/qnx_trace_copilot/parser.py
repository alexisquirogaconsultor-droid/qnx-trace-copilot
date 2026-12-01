"""Parser for the text format emitted by QNX traceprinter.

The layout is documented in the QNX SDP 8.0 Utilities Reference
(traceprinter). This parser reads that text; it does not decode binary .kev
files. Lines starting with '#' are ignored so that hand-written synthetic
fixtures can be annotated.
"""

from __future__ import annotations

import re
from pathlib import Path

from .model import Event, Trace, _as_int

_HEADER_RE = re.compile(r"^\s*([A-Z][A-Z0-9_]*)::\s*(.*)\s*$")
# t:0x1310da15 CPU:01 CONTROL :TIME msb:0x0000000f, lsb(offset):0x1310d81c
# t:0x1310eee4 CPU:00 THREAD  :THCREATE      pid:1 tid:1
_EVENT_RE = re.compile(
    r"^t:(?:0x)?([0-9a-fA-F]+)\s+CPU:(\d+)\s+"
    r"([A-Z][A-Z0-9_]*)\s*:\s*([A-Z][A-Z0-9_]*)?\s*(.*)$"
)
_PARAM_RE = re.compile(
    r"""
    ([A-Za-z_][A-Za-z0-9_]*(?:\([^)]+\))?)   # key, e.g. lsb(offset)
    \s*:\s*
    ([^\s,]+(?:,(?!\s*[A-Za-z_][A-Za-z0-9_]*\s*:)[^\s,]+)*)  # value
    """,
    re.VERBOSE,
)
_SYNTHETIC_MARKERS = (
    "SYNTHETIC TRACE",
    "SYNTHETIC —",
    "SYNTHETIC -",
    "hand-written",
    "hand written",
    "not captured from a QNX",
)


def parse_traceprinter(source: str | Path) -> Trace:
    path = Path(source) if not isinstance(source, str) or "\n" not in source and Path(source).exists() else None
    if path is not None and path.exists():
        text = path.read_text(encoding="utf-8", errors="replace")
        origin = str(path)
    else:
        text = source if isinstance(source, str) else Path(source).read_text(encoding="utf-8", errors="replace")
        origin = "<string>"
    return parse_traceprinter_text(text, source=origin)


def parse_traceprinter_text(text: str, source: str = "<string>") -> Trace:
    header: dict[str, str] = {}
    events: list[Event] = []
    in_header = False
    in_events = False
    pending: Event | None = None
    msb = 0
    last_lsb: int | None = None
    synthetic = False
    lines = text.splitlines()

    def flush_pending() -> None:
        nonlocal pending
        if pending is not None:
            events.append(pending)
            pending = None

    for idx, raw_line in enumerate(lines, start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        upper = stripped.upper()
        if stripped.startswith("#") or any(m.upper() in upper for m in _SYNTHETIC_MARKERS):
            if any(m.upper() in upper for m in _SYNTHETIC_MARKERS) or "SYNTHETIC" in upper:
                synthetic = True
            continue
        if "HEADER FILE INFORMATION" in upper:
            in_header = True
            in_events = False
            flush_pending()
            continue
        if "KERNEL EVENTS" in upper:
            in_header = False
            in_events = True
            flush_pending()
            continue

        header_match = _HEADER_RE.match(raw_line)
        if header_match and (in_header or not in_events):
            header[header_match.group(1)] = header_match.group(2).strip()
            in_header = True
            continue

        event_match = _EVENT_RE.match(raw_line)
        if event_match:
            flush_pending()
            in_events = True
            lsb = int(event_match.group(1), 16)
            if last_lsb is not None and lsb < last_lsb:
                # lsb rolled over; CONTROL:TIME may also update msb explicitly
                msb += 1
            last_lsb = lsb
            class_name = event_match.group(3)
            event_name = event_match.group(4) or ""
            rest = event_match.group(5).strip()
            params = _parse_params(rest)
            _enrich_usrevent(class_name, event_name, rest, raw_line, params)
            # CONTROL:TIME carries the official 64-bit clock (msb + lsb offset)
            if class_name == "CONTROL" and event_name == "TIME":
                declared_msb = _as_int(params.get("msb"))
                declared_lsb = _as_int(
                    params.get("lsb(offset)") or params.get("lsb") or params.get("offset")
                )
                if declared_msb is not None:
                    msb = declared_msb
                if declared_lsb is not None:
                    lsb = declared_lsb
                    last_lsb = declared_lsb
            cycles = (msb << 32) | lsb
            pending = Event(
                line_no=idx,
                cycles=cycles,
                cpu=int(event_match.group(2), 10),
                class_name=class_name,
                event_name=event_name,
                params=params,
                raw=raw_line.rstrip(),
            )
            continue

        # Continuation / indented parameter lines belong to the current event
        if pending is not None and (raw_line.startswith(" ") or raw_line.startswith("\t")):
            pending.params.update(_parse_params(stripped))
            continue

        # Bare "name: value" lines after PROCCREATE_NAME, etc.
        if pending is not None:
            extra = _parse_params(stripped)
            if extra:
                pending.params.update(extra)

    flush_pending()
    if source and "synthetic" in source.lower():
        synthetic = True
    return Trace(header=header, events=events, source=source, synthetic=synthetic)


def _parse_params(text: str) -> dict[str, str]:
    if not text:
        return {}
    params: dict[str, str] = {}
    # Interrupt events often look like: "0x2b (43)" with P1: inkernel later
    irq = re.match(r"^(0x[0-9a-fA-F]+)\s*(?:\((\d+)\))?\s*$", text)
    if irq:
        params["irq"] = irq.group(1)
        if irq.group(2):
            params["irq_dec"] = irq.group(2)
        return params
    irq2 = re.match(r"^(0x[0-9a-fA-F]+)\s*(?:\((\d+)\))?\s+(.*)$", text)
    work = text
    if irq2 and ":" in (irq2.group(3) or ""):
        params["irq"] = irq2.group(1)
        if irq2.group(2):
            params["irq_dec"] = irq2.group(2)
        work = irq2.group(3)
    for match in _PARAM_RE.finditer(work):
        key = match.group(1)
        value = match.group(2).strip().rstrip(",")
        params[key] = value
    return params

def _enrich_usrevent(
    class_name: str, event_name: str, rest: str, raw_line: str, params: dict[str, str]
) -> None:
    """Fill EVENT / STR / payload fields for official USREVENT lines.

    Official traceprinter form (SAT tutorial / System Architecture):
        t:0x... CPU:00 USREVENT:EVENT:555 STR:"Hello world"
        t:0x... CPU:00 USREVENT:EVENT:12, d0:26 d1:1975

    The formatted string from trace_logf() is in STR; our demos put
    DEADLINE_* tokens and pid/tid/period_ns there.
    """
    blob = rest or ""
    if class_name == "USREVENT" or event_name == "EVENT" or "STR:" in raw_line or "EVENT:" in blob or raw_line.startswith("t:") and "USREVENT" in raw_line:
        m = re.search(r"EVENT:(\d+)", raw_line)
        if m and "EVENT" not in params:
            params["EVENT"] = m.group(1)
        sm = re.search(r'STR:"((?:\\.|[^"\\])*)"', raw_line)
        if sm:
            params["STR"] = sm.group(1)
            # Merge key:value tokens from the user string (pid, tid, period_ns, ...)
            for k, v in _parse_params(sm.group(1)).items():
                params.setdefault(k, v)
            # Leading token (DEADLINE_START / ...)
            first = sm.group(1).split(None, 1)[0] if sm.group(1).strip() else ""
            if first and "user_kind" not in params:
                params["user_kind"] = first.rstrip(",")


