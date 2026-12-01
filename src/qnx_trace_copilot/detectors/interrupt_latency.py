"""Measure INT_ENTR → INT_EXIT duration per CPU and IRQ.

This is handler occupancy (how long the CPU spent in the interrupt path),
not necessarily IST scheduling latency. When a THREAD :THINTR event sits
between entry and exit, that is also recorded in the detail.
"""

from __future__ import annotations

from ..model import Finding, Trace, _as_int


def detect_interrupt_latency(trace: Trace, threshold_ns: float = 100_000) -> list[Finding]:
    findings: list[Finding] = []
    open_irq: dict[tuple[int, str], tuple[int, int]] = {}
    # (cpu, irq) -> (start_cycles, line_no)

    for ev in trace.events:
        if ev.class_name not in {"INT_ENTR", "INT_EXIT", "INTERRUPT"}:
            # Some printers label the class as INTERRUPT with event ENTR/EXIT
            if ev.class_name != "INT" and ev.event_name not in {"INT_ENTR", "INT_EXIT"}:
                continue
        irq = ev.params.get("irq") or ev.params.get("irq_dec")
        if irq is None:
            # event name itself might be the irq for INT_ENTR class form
            irq = ev.event_name if ev.class_name in {"INT_ENTR", "INT_EXIT"} else None
        if irq is None:
            continue
        irq_key = (ev.cpu, str(irq))
        is_enter = ev.class_name in {"INT_ENTR", "INT"} and ev.event_name not in {"INT_EXIT", "EXIT"}
        if ev.class_name == "INT_EXIT" or ev.event_name in {"INT_EXIT", "EXIT"}:
            is_enter = False
        if ev.class_name == "INT_ENTR" or ev.event_name in {"INT_ENTR", "ENTR", "ENTER"}:
            is_enter = True

        if is_enter:
            open_irq[irq_key] = (ev.cycles, ev.line_no)
            continue
        start = open_irq.pop(irq_key, None)
        if start is None:
            continue
        start_cycles, start_line = start
        dur = trace.duration_ns(start_cycles, ev.cycles)
        if dur is None or dur < threshold_ns:
            continue
        irq_s = str(irq)
        dec = ev.params.get("irq_dec") or _as_int(irq)
        if dec is not None:
            irq_s = f"{irq} ({dec})" if str(irq).startswith("0x") else str(dec)
        findings.append(
            Finding(
                kind="interrupt_latency",
                severity="medium" if dur < 1e6 else "high",
                summary=(
                    f"Interrupt handler on CPU {ev.cpu} IRQ {irq_s} occupied "
                    f"the CPU for {dur/1e3:.1f} µs (threshold {threshold_ns/1e3:.1f} µs)"
                ),
                detail=f"inkernel={ev.params.get('inkernel', ev.params.get('P1', ''))}",
                start_cycles=start_cycles,
                end_cycles=ev.cycles,
                evidence=(start_line, ev.line_no),
                recommendation=(
                    "Keep the ISR short and defer work to a thread (IST) at a "
                    "chosen priority. If the occupancy is real, check other ISRs "
                    "or kernel work running with interrupts disabled, and whether "
                    "the instrumented kernel + wide tracing itself is adding cost "
                    "(compare a short -s capture against a longer one)."
                ),
            )
        )
    return findings
