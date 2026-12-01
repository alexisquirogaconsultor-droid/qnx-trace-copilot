"""`qtc run`: detect -> fix -> prove on the QNX QEMU target."""

from __future__ import annotations

import re
from pathlib import Path

from .detectors import analyze
from .explain import maybe_explain
from .fixer import FixPlan, apply_plan, propose
from .html_report import write_html
from .model import Finding, Trace
from .parser import parse_traceprinter
from .qemu_target import QnxTarget, TargetError
from .report import format_report

REPO = Path(__file__).resolve().parents[2]


def resolve_demo(spec: str) -> Path:
    p = Path(spec)
    if p.suffix == ".c" and p.exists():
        return p
    if p.exists() and p.is_file() and p.suffix == "":
        # maybe a built binary sitting next to a .c
        cand = p.with_suffix(".c")
        if cand.exists():
            return cand
    name = p.name.removesuffix(".c")
    for c in (REPO / "target" / f"{name}.c", Path(f"{name}.c")):
        if c.exists():
            return c
    raise TargetError(f"cannot find demo source for {spec!r} (looked in target/)")


def infer_pids(trace: Trace, source: Path) -> set[int]:
    stem = source.stem
    pids: set[int] = set()
    for ev in trace.events:
        if ev.class_name == "PROCESS" and ev.event_name == "PROCCREATE_NAME":
            name = str(ev.params.get("name") or "")
            if stem in name or name.endswith(stem) or f"./{stem}" in name:
                if ev.pid is not None:
                    pids.add(ev.pid)
    return pids


def high_block_ms(trace: Trace, findings: list[Finding]) -> tuple[float | None, str]:
    """Best blocked-time number for the before/after headline."""
    inv = [f for f in findings if f.kind == "priority_inversion"]
    if inv:
        # the longest resolved inversion
        inv.sort(key=lambda f: f.duration_ns(trace) or 0, reverse=True)
        dur = inv[0].duration_ns(trace)
        return (None if dur is None else dur / 1e6, inv[0].summary)
    miss = [f for f in findings if f.kind == "deadline_miss"]
    if miss:
        miss.sort(key=lambda f: f.duration_ns(trace) or 0, reverse=True)
        dur = miss[0].duration_ns(trace)
        return (None if dur is None else dur / 1e6, f"{len(miss)} deadline miss(es); longest {miss[0].summary}")
    waits = [f for f in findings if f.kind == "mutex_contention"]
    if waits:
        waits.sort(key=lambda f: f.duration_ns(trace) or 0, reverse=True)
        dur = waits[0].duration_ns(trace)
        return (None if dur is None else dur / 1e6, waits[0].summary)
    return None, "no matching finding"


def markdown_compare(
    *,
    demo: str,
    before: Trace,
    after: Trace | None,
    before_findings: list[Finding],
    after_findings: list[Finding] | None,
    plan: FixPlan | None,
    cpu_mode: str,
) -> str:
    b_ms, b_why = high_block_ms(before, before_findings)
    lines = [
        f"# qnx-trace-copilot: detect → fix → prove ({demo})",
        "",
        "All timings below come from a real QNX 8.0 `tracelogger -w` capture",
        "decoded by `traceprinter`. They are not synthetic and not invented.",
        "",
        f"- Guest CPU mode: `{cpu_mode}`",
        f"- Before trace: `{before.source}` ({len(before.events)} events, "
        f"cps={before.cycles_per_sec})",
    ]
    if after is not None:
        lines.append(
            f"- After trace: `{after.source}` ({len(after.events)} events, "
            f"cps={after.cycles_per_sec})"
        )

    def _counts(findings: list[Finding]) -> str:
        if not findings:
            return "none"
        tallies: dict[str, int] = {}
        for f in findings:
            tallies[f.kind] = tallies.get(f.kind, 0) + 1
        return ", ".join(f"{k}={v}" for k, v in sorted(tallies.items()))

    lines.append(f"- Finding counts before: {_counts(before_findings)}")
    if after is not None:
        lines.append(f"- Finding counts after: {_counts(after_findings or [])}")
    lines += ["", "## Before", "", format_report(before, before_findings)]
    if plan:
        lines += ["", "## Proposed fix", "", f"**{plan.title}**", "", plan.explanation, ""]
        lines.append(f"Applied to a copy of the demo: `{plan.dest}`.")
    if after is not None:
        lines += ["", "## After", "", format_report(after, after_findings or [])]
        a_ms, a_why = high_block_ms(after, after_findings or [])
        lines += ["", "## Before / after (real numbers)", ""]
        if b_ms is not None:
            lines.append(f"- High-priority blocked / miss window **before**: **{b_ms:.3f} ms**")
            lines.append(f"  - {b_why}")
        else:
            lines.append("- No before blocked-time number was computed.")
        if a_ms is not None:
            lines.append(f"- High-priority blocked / miss window **after**: **{a_ms:.3f} ms**")
            lines.append(f"  - {a_why}")
        else:
            inv_after = [f for f in (after_findings or []) if f.kind == "priority_inversion"]
            miss_after = [f for f in (after_findings or []) if f.kind == "deadline_miss"]
            if not inv_after and not miss_after:
                lines.append(
                    "- After the fix, the analyzer reported **no** priority-inversion "
                    "or deadline-miss finding."
                )
            else:
                lines.append(f"- After: {a_why}")
        if b_ms is not None and a_ms is not None:
            lines.append(f"- Delta: **{b_ms - a_ms:.3f} ms** ({'shorter' if a_ms < b_ms else 'longer'} after the fix)")
        elif b_ms is not None and not [f for f in (after_findings or []) if f.kind in {"priority_inversion", "deadline_miss"}]:
            lines.append(
                f"- The {b_ms:.3f} ms inversion/miss window is **gone** from the after report."
            )
    return "\n".join(lines) + "\n"


def run_demo(
    spec: str,
    *,
    out_dir: Path | None = None,
    duration_s: float | None = None,
    mutex_threshold_us: float = 1000.0,
    skip_fix: bool = False,
) -> Path:
    source = resolve_demo(spec)
    dest = out_dir or (REPO / "testdata" / "real" / "runs" / source.stem)
    dest.mkdir(parents=True, exist_ok=True)
    target = QnxTarget()
    target.boot()

    built = dest / f"{source.stem}.before"
    target.build_c(source, built)
    if duration_s is None:
        duration_s = 8.0 if "priority" in source.stem else 5.0

    before_files = target.capture(built, dest / "before", duration_s=duration_s, name="before")
    before = parse_traceprinter(before_files["trace"])
    pids = infer_pids(before, source)
    before_findings = analyze(
        before,
        mutex_wait_ns=mutex_threshold_us * 1e3,
        pids=pids or None,
    )

    plan = None
    after = None
    after_findings: list[Finding] | None = None
    pids_a: set[int] | None = None
    if not skip_fix:
        plans = propose(before_findings, source, dest / "fixed")
        if plans:
            plan = plans[0]
            apply_plan(plan)
            fixed_bin = dest / f"{source.stem}.after"
            target.build_c(plan.dest, fixed_bin)
            after_files = target.capture(
                fixed_bin, dest / "after", duration_s=duration_s, name="after"
            )
            after = parse_traceprinter(after_files["trace"])
            pids_a = infer_pids(after, source) or pids
            after_findings = analyze(
                after,
                mutex_wait_ns=mutex_threshold_us * 1e3,
                pids=pids_a or None,
            )

    md = markdown_compare(
        demo=source.stem,
        before=before,
        after=after,
        before_findings=before_findings,
        after_findings=after_findings,
        plan=plan,
        cpu_mode=target.cpu_mode,
    )
    (dest / "SUMMARY.md").write_text(md, encoding="utf-8")
    llm = maybe_explain(before, before_findings)
    meta = {
        "demo": source.stem,
        "cpu_mode": target.cpu_mode,
        "before_events": str(len(before.events)),
        "cycles_per_sec": str(before.cycles_per_sec or ""),
        "target_pids": ",".join(str(p) for p in sorted(pids)) or "(auto none)",
        "mutex_threshold_us": str(mutex_threshold_us),
    }
    write_html(
        dest / "timeline.html",
        before=before,
        before_findings=before_findings,
        after=after,
        after_findings=after_findings,
        pids=pids or None,
        after_pids=(pids_a or None),
        title=f"qnx-trace-copilot — {source.stem}",
        meta=meta,
        markdown_summary=md,
        llm_note=llm,
    )
    return dest
