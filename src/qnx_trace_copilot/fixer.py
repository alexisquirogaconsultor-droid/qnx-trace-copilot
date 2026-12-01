"""Propose and apply concrete C fixes for detector findings (rule-based)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .model import Finding

PREAMBLE_MUTEX = """\
/* Applied by qnx-trace-copilot.
 * Finding: a high-priority thread blocked on a semaphore (THSEM) while a
 * medium-priority thread ran — classic inversion. Semaphores do not inherit
 * priority on QNX; pthread mutexes with PTHREAD_PRIO_INHERIT do.
 * This copy enables that mutex path; the bug version is unchanged.
 */
#define QTC_FIX_PRIO_INHERIT_MUTEX 1

"""

PREAMBLE_DEADLINE = """\
/* Applied by qnx-trace-copilot.
 * Finding: a periodic job's work exceeded its period (USER DEADLINE_MISS).
 * This copy shortens the heavy job so it fits in PERIOD_MS. Raising
 * priority would not help: the same thread is doing too much work.
 */
#define QTC_FIX_FIT_PERIOD 1

"""


PREAMBLE_SEND_HIERARCHY = """\
/* Applied by qnx-trace-copilot.
 * Finding: ipc_deadlock - two servers MsgSend() to each other and ended up
 * SEND-blocked on each other forever (a cycle in the wait-for graph).
 * QNX rule: messages flow down a send hierarchy; the lower server notifies
 * upward with a non-blocking pulse instead of a blocking MsgSend().
 */
#define QTC_FIX_SEND_HIERARCHY 1

"""

PREAMBLE_MSG_PRIO = """\
/* Applied by qnx-trace-copilot.
 * Finding: ipc_priority_inversion - a prio-40 client waited on a server that
 * stayed at prio 10 because its channel was created with
 * _NTO_CHF_FIXED_PRIORITY, so a prio-15 thread starved the server.
 * This copy creates the channel with default flags: QNX client-driven
 * priority inheritance through messages is back on.
 */
#define QTC_FIX_MSG_PRIO_INHERIT 1

"""

PREAMBLE_RESMGR = """\
/* Applied by qnx-trace-copilot.
 * Finding: ipc_send_blocked - a high-priority client was SEND-queued behind
 * slow requests on a single-threaded resource manager.
 * This copy runs several receive threads on the channel and drops the iofunc
 * attribute lock around the slow device work (more threads alone would
 * still serialize on that lock).
 */
#define QTC_FIX_RESMGR_POOL 1

"""


def preamble_pulse_pool(peak: int) -> str:
    pool = max(16, 1 << max(0, (2 * max(peak, 1) - 1).bit_length()))
    return (
        "/* Applied by qnx-trace-copilot.\n"
        " * Finding: pulse_dropped - MsgSendPulse() failed with EAGAIN: the channel's\n"
        f" * private pulse pool ran dry. Peak backlog measured in the trace: {peak}.\n"
        f" * This copy sizes the pool at {pool} (power of two >= 2x the peak).\n"
        " */\n"
        "#define QTC_FIX_PULSE_POOL 1\n"
        f"#define POOL {pool}\n\n"
    )


def _peak_demand(findings: list[Finding]) -> int:
    peak = 0
    for f in findings:
        if f.kind == "pulse_dropped":
            m = re.search(r"peak_demand=(\d+)", f.detail)
            if m:
                peak = max(peak, int(m.group(1)))
    return peak


@dataclass
class FixPlan:
    fix_id: str
    title: str
    explanation: str
    source: Path
    dest: Path
    preamble: str
    finding_kinds: tuple[str, ...]


def propose(findings: list[Finding], source: Path, dest_dir: Path) -> list[FixPlan]:
    """Return concrete fix plans for *source* given the findings."""
    kinds = {f.kind for f in findings}
    plans: list[FixPlan] = []
    text = source.read_text(encoding="utf-8", errors="replace")
    dest_dir.mkdir(parents=True, exist_ok=True)
    stem = source.stem
    if "priority_inversion" in kinds or "sem_t" in text or "sem_wait" in text:
        if "sem_wait" in text or "THSEM" in " ".join(f.detail + f.summary for f in findings):
            plans.append(
                FixPlan(
                    fix_id="prio_inherit_mutex",
                    title="Replace the semaphore with a PTHREAD_PRIO_INHERIT mutex",
                    explanation=(
                        "On QNX, mutexes propagate the waiter's priority to the holder; "
                        "semaphores do not. After this change, Mid (prio 15) cannot keep "
                        "the boosted Low (now 40) from releasing the lock, so High's "
                        "blocked time should fall from the inversion window to roughly "
                        "the remaining legitimate hold time."
                    ),
                    source=source,
                    dest=dest_dir / f"{stem}.fixed.c",
                    preamble=PREAMBLE_MUTEX,
                    finding_kinds=("priority_inversion", "mutex_contention"),
                )
            )
    if "deadline_miss" in kinds or "DEADLINE_MISS" in text or "HEAVY_MS" in text:
        if "missed_deadline" in stem or "deadline_miss" in kinds:
            plans.append(
                FixPlan(
                    fix_id="fit_period",
                    title="Shorten the heavy job so it fits in the period",
                    explanation=(
                        "The thread missed its own deadline because HEAVY_MS was longer "
                        "than PERIOD_MS. Raising priority cannot make 18 ms of work fit "
                        "in a 10 ms period. The fix sets QTC_FIX_FIT_PERIOD (HEAVY_MS=4)."
                    ),
                    source=source,
                    dest=dest_dir / f"{stem}.fixed.c",
                    preamble=PREAMBLE_DEADLINE,
                    finding_kinds=("deadline_miss",),
                )
            )
    ipc_rules = (
        ("ipc_deadlock", "QTC_FIX_SEND_HIERARCHY", "send_hierarchy",
         "Break the IPC cycle: the lower server notifies upward with a pulse",
         "The trace shows two server threads SEND-blocked on each other while both clients "
         "stay REPLY-blocked. The copy keeps A -> B as a blocking MsgSend() but turns "
         "B -> A into MsgSendPulse(), so messages only flow down the hierarchy.",
         PREAMBLE_SEND_HIERARCHY),
        ("ipc_priority_inversion", "QTC_FIX_MSG_PRIO_INHERIT", "msg_prio_inherit",
         "Drop _NTO_CHF_FIXED_PRIORITY so the server inherits the client's priority",
         "The server thread stayed at its own priority while a higher-priority client "
         "waited on it, so a mid-priority thread ran instead. With default channel flags "
         "QNX runs the request at the sender's priority.",
         PREAMBLE_MSG_PRIO),
        ("ipc_send_blocked", "QTC_FIX_RESMGR_POOL", "resmgr_pool",
         "Serve the resource manager from several threads and unlock the attr during slow I/O",
         "The high-priority client was queued (THSEND) behind bulk requests from a "
         "low-priority client. More receive threads let QNX hand its request to a free "
         "thread at its own priority; releasing the iofunc attribute lock stops the "
         "threads from serializing again.",
         PREAMBLE_RESMGR),
    )
    for kind, macro, fix_id, title, why, pre in ipc_rules:
        if kind in kinds and macro in text:
            plans.append(FixPlan(fix_id=fix_id, title=title, explanation=why, source=source,
                                 dest=dest_dir / f"{stem}.fixed.c", preamble=pre,
                                 finding_kinds=(kind,)))
    if "pulse_dropped" in kinds and "QTC_FIX_PULSE_POOL" in text:
        peak = _peak_demand(findings)
        plans.append(FixPlan(
            fix_id="pulse_pool",
            title="Size the channel's private pulse pool from the measured backlog",
            explanation=(
                f"MsgSendPulse() calls failed with EAGAIN because the pulse pool was smaller "
                f"than the burst. The trace shows a peak backlog of {peak} pulses; the copy "
                f"sizes nto_channel_config.num_pulses accordingly."
            ),
            source=source, dest=dest_dir / f"{stem}.fixed.c",
            preamble=preamble_pulse_pool(peak), finding_kinds=("pulse_dropped",)))
    return plans


def apply_plan(plan: FixPlan) -> Path:
    """Write a copy of the source with the fix preamble prepended."""
    body = plan.source.read_text(encoding="utf-8", errors="replace")
    if plan.preamble.strip() in body:
        plan.dest.write_text(body, encoding="utf-8")
        return plan.dest
    # Avoid double-defining if the source already starts with a fix flag at 0.
    plan.dest.write_text(plan.preamble + body, encoding="utf-8")
    return plan.dest
