"""Detect long waits in the THMUTEX (and THSEM) states."""

from __future__ import annotations

from ..model import Finding, Trace

WAIT_STATES = {"THMUTEX": "mutex", "THSEM": "semaphore", "THCONDVAR": "condvar"}


def detect_mutex_contention(
    trace: Trace, min_wait_ns: float = 50_000, pids: set[int] | None = None
) -> list[Finding]:
    findings: list[Finding] = []
    waiting: dict[tuple[int, int], tuple[str, int, int, int | None]] = {}
    # key -> (state, start_cycles, line_no, priority)

    for ev in trace.events:
        if ev.class_name != "THREAD":
            continue
        key = ev.thread_key
        if key is None:
            continue
        state = ev.event_name
        if pids is not None and key[0] not in pids:
            continue
        if state in WAIT_STATES:
            waiting[key] = (state, ev.cycles, ev.line_no, ev.priority)
            continue
        if key not in waiting:
            continue
        # Any other THREAD state ends the wait
        prev_state, start, line, prio = waiting.pop(key)
        dur = trace.duration_ns(start, ev.cycles)
        if dur is None or dur < min_wait_ns:
            continue
        kind_word = WAIT_STATES[prev_state]
        name = trace.process_name(key[0]) or f"pid {key[0]}"
        prio_s = f", prio {prio}" if prio is not None else ""
        rec = (
            "If this is a mutex, confirm the critical section is short and that "
            "priority inheritance is enabled (QNX default for mutexes). "
            "If this is a semaphore, switch to a mutex so a high-priority waiter "
            "can boost the holder. Look for the holder thread in the same window."
            if prev_state in {"THMUTEX", "THSEM"}
            else "A thread waited on a condition variable; check the signalling path."
        )
        findings.append(
            Finding(
                kind="mutex_contention",
                severity="medium" if dur < 1e6 else "high",
                summary=(
                    f"{kind_word.capitalize()} contention: {name} tid {key[1]}{prio_s} "
                    f"waited {dur/1e6:.3f} ms in {prev_state}"
                ),
                detail=f"wait_state={prev_state} end_state={state}",
                start_cycles=start,
                end_cycles=ev.cycles,
                evidence=(line, ev.line_no),
                recommendation=rec,
            )
        )
    return findings
