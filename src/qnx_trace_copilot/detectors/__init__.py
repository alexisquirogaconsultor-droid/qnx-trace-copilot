from __future__ import annotations

from ..model import Finding, Trace
from .deadline_miss import detect_deadline_misses
from .interrupt_latency import detect_interrupt_latency
from .ipc import detect_ipc
from .mutex_contention import detect_mutex_contention
from .priority_inversion import detect_priority_inversion

DEFAULT_IRQ_LATENCY_NS = 100_000  # 100 µs threshold, configurable; not a QNX spec limit


def analyze(
    trace: Trace,
    *,
    irq_latency_ns: float = DEFAULT_IRQ_LATENCY_NS,
    mutex_wait_ns: float = 50_000,
    period_ns: dict[tuple[int, int], int] | None = None,
    pids: set[int] | None = None,
    ipc: bool = True,
) -> list[Finding]:
    """Run all rule-based detectors. Findings are ordered by start timestamp.

    If *pids* is set, mutex-contention findings are limited to those
    processes (the default for `qtc run` is the demo pid, which cuts
    system-daemon noise). IPC client-side findings (inversion, slow server,
    dropped pulses) use the same scope; IPC deadlock cycles are always reported. Priority inversion already stays intra-process.
    """
    findings: list[Finding] = []
    findings.extend(detect_priority_inversion(trace))
    findings.extend(detect_deadline_misses(trace, periods_ns=period_ns))
    findings.extend(detect_mutex_contention(trace, min_wait_ns=mutex_wait_ns, pids=pids))
    findings.extend(detect_interrupt_latency(trace, threshold_ns=irq_latency_ns))
    if ipc:
        findings.extend(detect_ipc(trace, pids=pids))
    findings.sort(key=lambda f: (f.start_cycles, f.kind))
    return findings
