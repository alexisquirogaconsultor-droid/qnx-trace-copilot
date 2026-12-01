"""Detect classic priority inversion from THREAD state-change events.

QNX IDE User's Guide, "Detecting priority inversion": a higher-priority
thread is kept from running because a lower-priority thread holds a
resource (typically a semaphore, which does not inherit priority) and a
medium-priority thread is scheduled instead.

Requires wide-mode traces so THREAD events carry `priority`.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..model import Event, Finding, Trace

BLOCKED_STATES = {
    "THSEM",
    "THMUTEX",
    "THCONDVAR",
    "THSEND",
    "THREPLY",
    "THRECEIVE",
    "THJOIN",
    "THNANOSLEEP",
    "THINTR",
    "THSTOPPED",
    "THWAITPAGE",
    "THSIGSUSPEND",
    "THSIGWAITINFO",
    "THNET_SEND",
    "THNET_REPLY",
}
RESOURCE_BLOCKED = {"THSEM", "THMUTEX", "THCONDVAR", "THSEND", "THREPLY"}
RUNNING = "THRUNNING"
READY = "THREADY"


@dataclass
class ThreadState:
    pid: int
    tid: int
    state: str = "UNKNOWN"
    priority: int | None = None
    policy: str | None = None
    state_since: int = 0
    last_event_line: int = 0
    name: str | None = None


@dataclass
class OpenInversion:
    high: tuple[int, int]
    low: tuple[int, int]
    start_cycles: int
    evidence: list[int] = field(default_factory=list)
    medium: tuple[int, int] | None = None
    high_state: str = ""
    high_prio: int = 0
    low_prio: int = 0
    medium_prio: int | None = None


def detect_priority_inversion(trace: Trace) -> list[Finding]:
    threads: dict[tuple[int, int], ThreadState] = {}
    findings: list[Finding] = []
    open_cases: list[OpenInversion] = []

    def upsert(ev: Event) -> ThreadState | None:
        key = ev.thread_key
        if key is None:
            return None
        st = threads.get(key)
        if st is None:
            st = ThreadState(pid=key[0], tid=key[1], state_since=ev.cycles)
            threads[key] = st
        if ev.priority is not None:
            st.priority = ev.priority
        if "policy" in ev.params:
            st.policy = str(ev.params["policy"])
        if ev.class_name == "THREAD":
            st.state = ev.event_name
            st.state_since = ev.cycles
        st.last_event_line = ev.line_no
        return st

    for ev in trace.events:
        if ev.class_name == "PROCESS" and ev.event_name in {"PROCCREATE_NAME", "PROCDESTROY_NAME"}:
            pid = ev.pid
            name = ev.params.get("name")
            if pid is not None and name:
                for st in threads.values():
                    if st.pid == pid:
                        st.name = str(name)
        if ev.class_name != "THREAD":
            continue
        current = upsert(ev)
        if current is None or current.priority is None:
            continue

        # Close any inversion whose high-priority thread is running again.
        still_open: list[OpenInversion] = []
        for case in open_cases:
            high_st = threads.get(case.high)
            if high_st is not None and high_st.state == RUNNING:
                findings.append(_finish(trace, case, ev.cycles, resolved=True, threads=threads))
            else:
                # Record a medium-priority runner if we see one
                if ev.event_name == RUNNING and ev.thread_key not in {case.high, case.low}:
                    prio = ev.priority
                    if (
                        prio is not None
                        and case.low_prio < prio < case.high_prio
                        and case.medium is None
                    ):
                        case.medium = ev.thread_key
                        case.medium_prio = prio
                        case.evidence.append(ev.line_no)
                still_open.append(case)
        open_cases = still_open

        if ev.event_name != RUNNING:
            # A newly ready or still-blocked high-priority thread while a
            # lower-priority thread is running: start or extend a case.
            _maybe_open(open_cases, threads, current, ev)
            continue

        # ev is THRUNNING. If any higher-priority thread is READY or
        # resource-blocked, this runner is the "low" (or "medium") side.
        for other in threads.values():
            if (other.pid, other.tid) == (current.pid, current.tid):
                continue
            if other.priority is None or current.priority is None:
                continue
            if other.priority <= current.priority:
                continue
            if other.state not in RESOURCE_BLOCKED and other.state != READY:
                continue
            already = any(
                c.high == (other.pid, other.tid) and c.low == (current.pid, current.tid)
                for c in open_cases
            )
            if already:
                continue
            case = OpenInversion(
                high=(other.pid, other.tid),
                low=(current.pid, current.tid),
                start_cycles=ev.cycles,
                evidence=[other.last_event_line, ev.line_no],
                high_state=other.state,
                high_prio=other.priority,
                low_prio=current.priority,
            )
            # If the high thread is only READY (not blocked on a resource),
            # this is still a scheduling anomaly worth reporting.
            open_cases.append(case)

    for case in open_cases:
        end = trace.events[-1].cycles if trace.events else case.start_cycles
        findings.append(_finish(trace, case, end, resolved=False, threads=threads))
    return findings


def _maybe_open(
    open_cases: list[OpenInversion],
    threads: dict[tuple[int, int], ThreadState],
    current: ThreadState,
    ev: Event,
) -> None:
    if current.state not in RESOURCE_BLOCKED and current.state != READY:
        return
    if current.priority is None:
        return
    runners = [
        st
        for st in threads.values()
        if st.state == RUNNING
        and st.priority is not None
        and st.priority < current.priority
        and (st.pid, st.tid) != (current.pid, current.tid)
    ]
    if not runners:
        return
    low = min(runners, key=lambda s: s.priority or 0)
    if any(c.high == (current.pid, current.tid) and c.low == (low.pid, low.tid) for c in open_cases):
        return
    open_cases.append(
        OpenInversion(
            high=(current.pid, current.tid),
            low=(low.pid, low.tid),
            start_cycles=ev.cycles,
            evidence=[low.last_event_line, ev.line_no],
            high_state=current.state,
            high_prio=current.priority,
            low_prio=low.priority or 0,
        )
    )


def _label(trace: Trace, key: tuple[int, int], threads: dict, prio: int | None) -> str:
    st = threads.get(key)
    name = (st.name if st else None) or trace.process_name(key[0]) or f"pid {key[0]}"
    prio_s = f"prio {prio}" if prio is not None else "prio unknown"
    return f"{name} tid {key[1]} ({prio_s})"


def _finish(
    trace: Trace,
    case: OpenInversion,
    end_cycles: int,
    *,
    resolved: bool,
    threads: dict[tuple[int, int], ThreadState],
) -> Finding:
    high = _label(trace, case.high, threads, case.high_prio)
    low = _label(trace, case.low, threads, case.low_prio)
    dur = trace.duration_ns(case.start_cycles, end_cycles)
    dur_s = f"{dur/1e6:.3f} ms" if dur is not None else f"{end_cycles - case.start_cycles} cycles"
    classic = case.medium is not None
    if classic:
        med = _label(trace, case.medium, threads, case.medium_prio)
        summary = (
            f"Priority inversion: {high} was {case.high_state} while {low} held the "
            f"CPU path and {med} ran in between ({dur_s})"
        )
    elif case.high_state in RESOURCE_BLOCKED:
        summary = (
            f"Priority inversion: {high} was {case.high_state} while lower-priority "
            f"{low} was running ({dur_s})"
        )
    else:
        summary = (
            f"Scheduling anomaly: {high} was READY while lower-priority "
            f"{low} was running ({dur_s})"
        )
    rec = (
        "On QNX, prefer mutexes over semaphores around critical sections: "
        "mutexes propagate priority (priority inheritance); semaphores do not. "
        "Confirm inheritance was not disabled on the mutex or channel. "
        "If this is a client/server design, give the server a priority at least "
        "as high as its highest client, or rely on message-passing priority "
        "inheritance."
    )
    if not resolved:
        rec += " The trace ended before the high-priority thread ran again."
    return Finding(
        kind="priority_inversion",
        severity="high" if classic or case.high_state in RESOURCE_BLOCKED else "medium",
        summary=summary,
        detail=(
            f"high={case.high} state={case.high_state} prio={case.high_prio}; "
            f"low={case.low} prio={case.low_prio}; medium={case.medium} "
            f"prio={case.medium_prio}; resolved={resolved}"
        ),
        start_cycles=case.start_cycles,
        end_cycles=end_cycles,
        evidence=tuple(case.evidence),
        recommendation=rec,
    )
