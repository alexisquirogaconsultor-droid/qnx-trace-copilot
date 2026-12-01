from __future__ import annotations

from .model import Finding, Trace


def format_report(trace: Trace, findings: list[Finding]) -> str:
    lines: list[str] = []
    src = trace.source or "(unnamed)"
    cps = trace.cycles_per_sec
    ncpu = trace.header.get("TRACE_CPU_NUM", "?")
    machine = trace.header.get("TRACE_MACHINE", trace.header.get("TRACE_SYSNAME", "?"))
    release = trace.header.get("TRACE_SYS_RELEASE", "")
    lines.append(f"qnx-trace-copilot report for {src}")
    if trace.synthetic:
        lines.append("NOTE: this input is a SYNTHETIC trace (not captured on QNX).")
    header_bits = [f"events={len(trace.events)}", f"cpus={ncpu}", f"machine={machine}"]
    if release:
        header_bits.append(f"release={release}")
    if cps:
        header_bits.append(f"cycles_per_sec={cps}")
    lines.append(" ".join(header_bits))
    if not findings:
        lines.append("No findings with the current rules and thresholds.")
        return "\n".join(lines) + "\n"

    by_kind: dict[str, int] = {}
    for f in findings:
        by_kind[f.kind] = by_kind.get(f.kind, 0) + 1
    lines.append("Findings: " + ", ".join(f"{k}={v}" for k, v in sorted(by_kind.items())))
    lines.append("")
    for i, f in enumerate(findings, 1):
        dur = f.duration_ns(trace)
        dur_s = f"{dur/1e6:.3f} ms" if dur is not None else "duration n/a"
        t0 = trace.ns(f.start_cycles)
        t0_s = f"{t0/1e6:.3f} ms" if t0 is not None else f"cyc {f.start_cycles}"
        lines.append(f"{i}. [{f.severity}] {f.kind} @ {t0_s} ({dur_s})")
        lines.append(f"   {f.summary}")
        if f.detail:
            lines.append(f"   {f.detail}")
        if f.evidence:
            lines.append("   evidence lines: " + ", ".join(str(n) for n in f.evidence))
        lines.append(f"   fix: {f.recommendation}")
        lines.append("")
    return "\n".join(lines)
