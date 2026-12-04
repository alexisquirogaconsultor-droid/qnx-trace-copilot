"""Command-line entry: analyze a trace, or `qtc run` the detect→fix→prove loop."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .detectors import DEFAULT_IRQ_LATENCY_NS, analyze
from .parser import parse_traceprinter
from .report import format_report


def _add_analyze_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("trace", type=Path, help="traceprinter text file")
    parser.add_argument(
        "--irq-threshold-us",
        type=float,
        default=DEFAULT_IRQ_LATENCY_NS / 1e3,
        help="interrupt occupancy threshold in microseconds (default: 100)",
    )
    parser.add_argument(
        "--mutex-threshold-us",
        type=float,
        default=50.0,
        help="mutex/sem wait threshold in microseconds (default: 50; qtc run uses 1000)",
    )
    parser.add_argument(
        "--pid",
        type=int,
        action="append",
        dest="pids",
        help="limit mutex-contention findings to this pid (repeatable). "
        "qtc run scopes to the demo pid by default",
    )
    parser.add_argument("--json", action="store_true", help="emit JSON instead of text")


def _cmd_analyze(args: argparse.Namespace) -> int:
    if not args.trace.exists():
        print(f"error: {args.trace} not found", file=sys.stderr)
        return 2
    trace = parse_traceprinter(args.trace)
    findings = analyze(
        trace,
        irq_latency_ns=args.irq_threshold_us * 1e3,
        mutex_wait_ns=args.mutex_threshold_us * 1e3,
        pids=set(args.pids) if args.pids else None,
    )
    if args.json:
        payload = {
            "source": trace.source,
            "synthetic": trace.synthetic,
            "header": trace.header,
            "event_count": len(trace.events),
            "findings": [
                {
                    "kind": f.kind,
                    "severity": f.severity,
                    "summary": f.summary,
                    "detail": f.detail,
                    "start_cycles": f.start_cycles,
                    "end_cycles": f.end_cycles,
                    "duration_ns": f.duration_ns(trace),
                    "evidence_lines": list(f.evidence),
                    "recommendation": f.recommendation,
                }
                for f in findings
            ],
        }
        json.dump(payload, sys.stdout, indent=2)
        sys.stdout.write("\n")
    else:
        sys.stdout.write(format_report(trace, findings))
    return 0 if not findings else 1


def _cmd_run(args: argparse.Namespace) -> int:
    from .qemu_target import TargetError
    from .runloop import run_demo

    try:
        dest = run_demo(
            args.demo,
            out_dir=args.out,
            duration_s=args.duration,
            mutex_threshold_us=args.mutex_threshold_us,
            skip_fix=args.detect_only,
        )
    except TargetError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"wrote {dest / 'timeline.html'}")
    print(f"wrote {dest / 'SUMMARY.md'}")
    print((dest / "SUMMARY.md").read_text(encoding="utf-8"))
    return 0


def _cmd_evidence_pack(args: argparse.Namespace) -> int:
    from .evidence_pack import write_pack

    try:
        json_path, md_path = write_pack(
            args.run_dir,
            args.output or args.run_dir / "evidence-pack",
            pids=set(args.pids) if args.pids else None,
        )
    except (FileNotFoundError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"wrote {json_path}")
    print(f"wrote {md_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    # Windows consoles may default to cp1252; the CLI help intentionally uses
    # a Unicode arrow, so prefer UTF-8 when the stream supports reconfigure.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8")
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(
        prog="qtc",
        description=(
            "Analyze QNX 8.0 kernel traces (traceprinter text) and run the "
            "detect → fix → prove loop on a QEMU target."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="cmd")

    p_an = sub.add_parser("analyze", help="analyze a traceprinter text file")
    _add_analyze_args(p_an)
    p_an.set_defaults(func=_cmd_analyze)

    p_run = sub.add_parser(
        "run",
        help="boot/use the QNX QEMU target, upload a demo, trace, analyze, fix, re-run, report",
    )
    p_run.add_argument("demo", help="demo name or path (e.g. ./priority_inversion or target/missed_deadline.c)")
    p_run.add_argument("--out", type=Path, default=None, help="output directory")
    p_run.add_argument("--duration", type=float, default=None, help="tracelogger -s seconds")
    p_run.add_argument(
        "--mutex-threshold-us",
        type=float,
        default=1000.0,
        help="mutex/sem wait threshold in microseconds (default: 1000; scoped to the demo pid)",
    )
    p_run.add_argument("--detect-only", action="store_true", help="do not apply a fix or capture an after trace")
    p_run.set_defaults(func=_cmd_run)

    p_pack = sub.add_parser(
        "evidence-pack",
        help="build a hashed before/after evidence pack from a QNX run directory",
    )
    p_pack.add_argument("run_dir", type=Path, help="directory containing before/ and/or after/")
    p_pack.add_argument(
        "--output",
        type=Path,
        default=None,
        help="output directory (default: <run_dir>/evidence-pack)",
    )
    p_pack.add_argument(
        "--pid",
        type=int,
        action="append",
        dest="pids",
        help="limit findings to target pid(s); repeat for before/after process IDs",
    )
    p_pack.set_defaults(func=_cmd_evidence_pack)

    # Backward compatible: `qtc TRACEFILE` or `python -m qnx_trace_copilot.cli TRACEFILE`
    if argv and argv[0] not in {"analyze", "run", "-h", "--help", "--version"} and not argv[0].startswith("-"):
        maybe = Path(argv[0])
        if maybe.exists() or (len(argv) >= 1 and not argv[0] in sub.choices):
            argv = ["analyze", *argv]

    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
