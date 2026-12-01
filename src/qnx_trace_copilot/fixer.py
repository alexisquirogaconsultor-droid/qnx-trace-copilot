"""Propose and apply concrete C fixes for detector findings (rule-based)."""

from __future__ import annotations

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
