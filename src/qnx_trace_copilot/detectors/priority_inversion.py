"""Detect classic priority inversion from THREAD state-change events.

QNX IDE User's Guide, "Detecting priority inversion": a higher-priority
thread is kept from running because a lower-priority thread holds a
resource (typically a semaphore, which does not inherit priority) and a
medium-priority thread is scheduled instead.

Requires wide-mode traces so THREAD events carry `priority`.

A finding is opened only when a thread *enters* THSEM or THMUTEX, not by
scanning every historically blocked thread whenever anyone runs. That
matches the real QNX 8.0 traceprinter format, where many system threads
can sit in THSEM for the whole capture without further events.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..model import Event, Finding, Trace

# Classic lock inversion: blocked on a semaphore or mutex. THREADY, THREPLY,
# THCONDVAR, and kernel interrupt/idle states are normal scheduling, not inversion.
RESOURCE_BLOCKED = {"THSEM", "THMUTEX"}
RUNNING = "THRUNNING"
# Clock, IPI, idle, and similar kernel helper threads on QNX.
KERNEL_HELPER_PRIO = 254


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
    low: tuple[int, int] | None
    start_cycles: int
    evidence: list[int] = field(default_factory=list)
    medium: tuple[int, int] | None = None
    high_state: str = ""
    high_prio: int = 0
    low_prio: int | None = None
    medium_prio: int | None = None
    # cycles each candidate runner spent THRUNNING during the window
    run_cycles: dict[tuple[int, int], int] = field(default_factory=dict)
    last_runner: tuple[int, int] | None = None
    last_runner_since: int | None = None
    # Mid only counts as inversion if it ran while Low was runnable
    # (THREADY / THRUNNING). Mid running while Low sleeps holding the
    # lock is a legitimate remaining hold, not unbounded inversion.
    medium_preempted_low: bool = False


def detect_priority_inversion(trace: Trace) -> list[Finding]:
    threads: dict[tuple[int, int], ThreadState] = {}
    findings: list[Finding] = []
    open_cases: list[OpenInversion] = []
    running_by_cpu: dict[int, tuple[int, int]] = {}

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
            # Uniprocessor (and each CPU) has one running thread. Clear a stale
            # THRUNNING left behind when that thread was preempted without an
            # explicit state event.
            if ev.event_name == RUNNING:
                prev = running_by_cpu.get(ev.cpu)
                if prev is not None and prev != (st.pid, st.tid):
                    oldst = threads.get(prev)
                    if oldst is not None and oldst.state == RUNNING:
                        oldst.state = "THREADY"
                running_by_cpu[ev.cpu] = (st.pid, st.tid)
        st.last_event_line = ev.line_no
        return st

    def current_runner() -> ThreadState | None:
        runners = [st for st in threads.values() if st.state == RUNNING]
        if not runners:
            return None
        # One CPU in the common case; pick the most recently switched-in runner.
        return max(runners, key=lambda st: st.state_since)

    def credit_runner(case: OpenInversion, until: int) -> None:
        if case.last_runner is None or case.last_runner_since is None:
            return
        dt = until - case.last_runner_since
        if dt > 0:
            case.run_cycles[case.last_runner] = case.run_cycles.get(case.last_runner, 0) + dt
        case.last_runner = None
        case.last_runner_since = None

    def _low_runnable(case: OpenInversion) -> bool:
        if case.low is None:
            return False
        st = threads.get(case.low)
        if st is None:
            return False
        return st.state in {RUNNING, "THREADY"}

    def note_runner(case: OpenInversion, key: tuple[int, int], prio: int, ev: Event) -> None:
        credit_runner(case, ev.cycles)
        case.last_runner = key
        case.last_runner_since = ev.cycles
        if prio < case.high_prio:
            # Prefer a same-process lower-priority thread as the likely holder.
            same = key[0] == case.high[0]
            if case.low is None:
                case.low = key
                case.low_prio = prio
                case.evidence.append(ev.line_no)
            else:
                low_same = case.low[0] == case.high[0]
                if (same and not low_same) or (same == low_same and prio < (case.low_prio or prio + 1)):
                    case.low = key
                    case.low_prio = prio
                    case.evidence.append(ev.line_no)
            if (
                case.low is not None
                and key != case.low
                and case.low_prio is not None
                and case.low_prio < prio < case.high_prio
                and _low_runnable(case)
                # Inversion over a shared lock is intra-process. A daemon of
                # another process (e.g. io-sock) that happens to run while the
                # holder sleeps is system noise, not the "medium" thread.
                and same
            ):
                med_same = case.medium is not None and case.medium[0] == case.high[0]
                if case.medium is None or (same and not med_same):
                    case.medium = key
                    case.medium_prio = prio
                    case.medium_preempted_low = True
                    case.evidence.append(ev.line_no)

    for ev in trace.events:
        if ev.class_name == "PROCESS" and ev.event_name == "PROCCREATE_NAME":
            pid = ev.pid
            name = ev.params.get("name")
            if pid is not None and name:
                for st in threads.values():
                    if st.pid == pid:
                        st.name = str(name)
        if ev.class_name != "THREAD":
            continue
        current = upsert(ev)
        if current is None:
            continue
        key = (current.pid, current.tid)

        # Close inversions when the high-priority thread is scheduled again
        # (or otherwise leaves the resource-blocked state).
        still_open: list[OpenInversion] = []
        for case in open_cases:
            if case.high == key:
                if ev.event_name == RUNNING or ev.event_name not in RESOURCE_BLOCKED:
                    credit_runner(case, ev.cycles)
                    _pick_roles_from_runtime(case)
                    rec = _finish(trace, case, ev.cycles, resolved=True, threads=threads)
                    if rec is not None:
                        findings.append(rec)
                    continue
            elif ev.event_name == RUNNING and current.priority is not None:
                note_runner(case, key, current.priority, ev)
            still_open.append(case)
        open_cases = still_open

        # Open only on the transition into a resource-blocked state.
        if ev.event_name not in RESOURCE_BLOCKED or current.priority is None:
            continue
        if current.priority >= KERNEL_HELPER_PRIO:
            continue
        if any(c.high == key for c in open_cases):
            continue

        runner = current_runner()
        case = OpenInversion(
            high=key,
            low=None,
            start_cycles=ev.cycles,
            evidence=[ev.line_no],
            high_state=ev.event_name,
            high_prio=current.priority,
        )
        if (
            runner is not None
            and runner.priority is not None
            and (runner.pid, runner.tid) != key
            and runner.priority < current.priority
            and runner.priority < KERNEL_HELPER_PRIO
        ):
            note_runner(case, (runner.pid, runner.tid), runner.priority, ev)
        open_cases.append(case)

    end = trace.events[-1].cycles if trace.events else 0
    for case in open_cases:
        credit_runner(case, end)
        _pick_roles_from_runtime(case)
        rec = _finish(trace, case, end, resolved=False, threads=threads)
        if rec is not None:
            findings.append(rec)
    return findings


def _pick_roles_from_runtime(case: OpenInversion) -> None:
    """Fill low/medium from observed run time if the first-runner guess is weak."""
    if not case.run_cycles:
        return
    # Candidates strictly below the blocked thread's priority.
    below = []
    for key, cycles in case.run_cycles.items():
        # priority was recorded via low/medium or we only know keys; skip empty
        below.append((key, cycles))
    if case.low is None and below:
        # without stored prios, keep existing first-runner logic
        return
    # If we have a same-process mid but low is a different process, try to
    # promote the lowest-prio same-process runner already recorded.
    # (low/medium already preferred same-process in note_runner.)
    return


def _label(trace: Trace, key: tuple[int, int] | None, threads: dict, prio: int | None) -> str:
    if key is None:
        return "unknown"
    name = trace.process_name(key[0])
    if not name:
        st = threads.get(key)
        name = st.name if st is not None else None
    proc = name or f"pid {key[0]}"
    prio_s = f"prio {prio}" if prio is not None else "prio ?"
    return f"{proc} tid {key[1]} ({prio_s})"


def _finish(
    trace: Trace,
    case: OpenInversion,
    end_cycles: int,
    resolved: bool,
    threads: dict[tuple[int, int], ThreadState],
) -> Finding | None:
    high = _label(trace, case.high, threads, case.high_prio)
    low = _label(trace, case.low, threads, case.low_prio)
    dur = trace.duration_ns(case.start_cycles, end_cycles)
    dur_s = f"{dur/1e6:.3f} ms" if dur is not None else f"{end_cycles - case.start_cycles} cycles"
    # A mid-priority thread running only while Low is asleep (holding the
    # lock) is not inversion: High is waiting for the remaining hold time.
    classic = bool(case.medium is not None and case.medium_preempted_low)
    if not classic:
        return None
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
    # Keep intra-process inversions (shared semaphore/mutex). Cross-process
    # "high is in THSEM while some other daemon ran" is the default QNX system
    # noise on a busy image, and the stale THSEM dump at capture start lasts
    # the whole trace.
    same_process = False
    if case.low is not None and case.low[0] == case.high[0]:
        same_process = True
    if case.medium is not None and case.medium[0] == case.high[0]:
        same_process = True
    if not same_process:
        return None
    if case.low is None:
        return None
    if dur is not None and dur < 1000:
        return None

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
