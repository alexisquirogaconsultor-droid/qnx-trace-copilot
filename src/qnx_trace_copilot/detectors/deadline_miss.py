"""Detect missed deadlines from USER markers or declared periods.

Convention (also used by target/missed_deadline.c):

- USER :DEADLINE_START  pid:P tid:T period_ns:N  — start of a period
- USER :DEADLINE_DONE   pid:P tid:T              — work finished in time
- USER :DEADLINE_MISS   pid:P tid:T overdue_ns:N — the program itself logged a miss

A miss is also inferred when a later DEADLINE_START for the same thread
arrives more than period_ns after the previous START (the previous job
overran), or when DEADLINE_DONE is later than start + period.
"""

from __future__ import annotations

from ..model import Finding, Trace, _as_int


def detect_deadline_misses(
    trace: Trace,
    periods_ns: dict[tuple[int, int], int] | None = None,
) -> list[Finding]:
    findings: list[Finding] = []
    periods = dict(periods_ns or {})
    open_start: dict[tuple[int, int], tuple[int, int, int]] = {}
    # key -> (start_cycles, line_no, period_ns)

    for ev in trace.events:
        if ev.class_name != "USER":
            continue
        key = ev.thread_key
        name = ev.event_name.upper()
        declared = _as_int(ev.params.get("period_ns"))
        if key is not None and declared:
            periods[key] = declared

        if name == "DEADLINE_START":
            if key is None:
                continue
            period = periods.get(key)
            prev = open_start.get(key)
            if prev is not None and period:
                start_cycles, start_line, prev_period = prev
                window = prev_period or period
                dur = trace.duration_ns(start_cycles, ev.cycles)
                if dur is not None and dur > window:
                    findings.append(
                        _miss(
                            trace,
                            key,
                            start_cycles,
                            ev.cycles,
                            window,
                            dur,
                            (start_line, ev.line_no),
                            "A new period started before the previous job completed; "
                            "the interval exceeded the declared period.",
                        )
                    )
            period = declared or periods.get(key) or 0
            open_start[key] = (ev.cycles, ev.line_no, period)
        elif name == "DEADLINE_DONE":
            if key is None or key not in open_start:
                continue
            start_cycles, start_line, period = open_start.pop(key)
            if not period:
                continue
            dur = trace.duration_ns(start_cycles, ev.cycles)
            if dur is not None and dur > period:
                findings.append(
                    _miss(
                        trace,
                        key,
                        start_cycles,
                        ev.cycles,
                        period,
                        dur,
                        (start_line, ev.line_no),
                        "DEADLINE_DONE arrived after the declared period.",
                    )
                )
        elif name == "DEADLINE_MISS":
            if key is None:
                continue
            start = open_start.pop(key, None)
            start_cycles = start[0] if start else ev.cycles
            start_line = start[1] if start else ev.line_no
            period = (start[2] if start else 0) or periods.get(key) or 0
            overdue = ev.params.get("overdue_ns")
            dur = trace.duration_ns(start_cycles, ev.cycles)
            findings.append(
                _miss(
                    trace,
                    key,
                    start_cycles,
                    ev.cycles,
                    period,
                    dur,
                    (start_line, ev.line_no),
                    f"Program emitted DEADLINE_MISS"
                    + (f" (overdue_ns={overdue})" if overdue else "")
                    + ".",
                )
            )
    return findings


def _miss(
    trace: Trace,
    key: tuple[int, int],
    start: int,
    end: int,
    period_ns: int,
    actual_ns: float | None,
    evidence: tuple[int, ...],
    why: str,
) -> Finding:
    name = trace.process_name(key[0]) or f"pid {key[0]}"
    actual_s = f"{actual_ns/1e6:.3f} ms" if actual_ns is not None else "unknown duration"
    period_s = f"{period_ns/1e6:.3f} ms" if period_ns else "undeclared period"
    return Finding(
        kind="deadline_miss",
        severity="high",
        summary=f"Missed deadline: {name} tid {key[1]} took {actual_s} (period {period_s})",
        detail=why,
        start_cycles=start,
        end_cycles=end,
        evidence=evidence,
        recommendation=(
            "Shorten the work in the periodic thread, raise its priority, "
            "or lengthen the period. Check for priority inversion or interrupt "
            "load in the same window (run the other detectors on this trace). "
            "On QNX, use a CLOCK_MONOTONIC absolute clock_nanosleep (TIMER_ABSTIME) "
            "so delays do not accumulate, and avoid unbounded work while the lock "
            "or server of a higher-rate thread is held."
        ),
    )
