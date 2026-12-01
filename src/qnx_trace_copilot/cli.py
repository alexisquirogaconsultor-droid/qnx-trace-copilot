"""Command-line entry point: parse a traceprinter text file and print findings."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .detectors import DEFAULT_IRQ_LATENCY_NS, analyze
from .parser import parse_traceprinter
from .report import format_report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="qnx-trace-copilot",
        description=(
            "Analyze QNX 8.0 kernel traces in traceprinter text form. "
            "Pass the output of `traceprinter -f trace.kev` (not the binary .kev)."
        ),
    )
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
        help="mutex/sem wait threshold in microseconds (default: 50)",
    )
    parser.add_argument("--json", action="store_true", help="emit JSON instead of text")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)

    if not args.trace.exists():
        print(f"error: {args.trace} not found", file=sys.stderr)
        return 2
    trace = parse_traceprinter(args.trace)
    findings = analyze(
        trace,
        irq_latency_ns=args.irq_threshold_us * 1e3,
        mutex_wait_ns=args.mutex_threshold_us * 1e3,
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


if __name__ == "__main__":
    raise SystemExit(main())
