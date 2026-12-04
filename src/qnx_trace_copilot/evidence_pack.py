"""Build a reviewable QNX evidence pack from before/after traceprinter files.

This is deliberately a pre-assessment artifact.  It preserves hashes and
observations without claiming certification, compliance, or absence of bugs.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .detectors import analyze
from .parser import parse_traceprinter


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _findings(path: Path, pids: set[int] | None = None) -> dict[str, Any]:
    trace = parse_traceprinter(path)
    findings = analyze(
        trace,
        irq_latency_ns=100_000,
        mutex_wait_ns=50_000,
        pids=pids,
    )
    return {
        "source": str(path),
        "sha256": _sha256(path),
        "synthetic": trace.synthetic,
        "header": trace.header,
        "event_count": len(trace.events),
        "findings": [
            {
                "kind": finding.kind,
                "severity": finding.severity,
                "summary": finding.summary,
                "detail": finding.detail,
                "duration_ns": finding.duration_ns(trace),
                "evidence_lines": list(finding.evidence),
                "recommendation": finding.recommendation,
            }
            for finding in findings
        ],
    }


def build_pack(run_dir: Path, pids: set[int] | None = None) -> dict[str, Any]:
    """Return a JSON-serializable evidence pack for one run directory."""
    run_dir = run_dir.resolve()
    before = sorted((run_dir / "before").glob("*.traceprinter.txt"))
    after = sorted((run_dir / "after").glob("*.traceprinter.txt"))
    if not before and not after:
        raise FileNotFoundError(
            f"no before/after *.traceprinter.txt files under {run_dir}"
        )

    pack: dict[str, Any] = {
        "schema": "qtc-evidence-pack/v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "tool": {"name": "qnx-trace-copilot", "version": __version__},
        "scope": {
            "purpose": "QNX trace pre-assessment and release evidence",
            "claims": "observational only; not a certification or guarantee of absence of defects",
            "pids": sorted(pids) if pids else None,
            "required_client_inputs": [
                "QNX version and target configuration",
                "symptom or requirement being assessed",
                "authorization for supplied traces and build fragments",
            ],
        },
        "run_dir": str(run_dir),
        "before": [_findings(path, pids) for path in before],
        "after": [_findings(path, pids) for path in after],
        "artifacts": [],
        "limitations": [
            "The pack analyzes only supplied traceprinter text files.",
            "The pack is not a certification and does not establish regulatory compliance.",
            "It does not perform hardware, JTAG, SPI, UART, wireless, or production testing.",
            "A clean trace is not proof that the system has no vulnerability or timing defect.",
        ],
    }
    for path in sorted(run_dir.rglob("*")):
        if path.is_file() and path.suffix in {".kev", ".txt", ".md", ".c", ".log"}:
            pack["artifacts"].append(
                {
                    "path": str(path.relative_to(run_dir)),
                    "sha256": _sha256(path),
                    "bytes": path.stat().st_size,
                }
            )
    return pack


def markdown(pack: dict[str, Any]) -> str:
    """Render the pack to a concise reviewer-facing Markdown report."""
    lines = [
        "# QNX Evidence Pack",
        "",
        f"Generated: `{pack['generated_at']}`",
        f"Schema: `{pack['schema']}`",
        "",
        "> Observational pre-assessment only; this is not a certification or a guarantee of absence of defects.",
        "",
        "## Scope",
        "",
        "- Purpose: QNX trace pre-assessment and release evidence.",
        "- Inputs required: QNX version/target, symptom or requirement, and authorization for supplied artifacts.",
        "",
    ]
    for label in ("before", "after"):
        rows = pack[label]
        lines += [f"## {label.title()}", ""]
        if not rows:
            lines.append("No trace supplied.")
            lines.append("")
            continue
        for row in rows:
            lines += [
                f"- Source: `{row['source']}`",
                f"- SHA-256: `{row['sha256']}`",
                f"- Events: `{row['event_count']}`; synthetic: `{row['synthetic']}`",
                f"- Findings: `{len(row['findings'])}`",
            ]
            for finding in row["findings"]:
                lines.append(
                    f"  - **{finding['severity']}** `{finding['kind']}` — {finding['summary']}"
                )
        lines.append("")
    lines += ["## Limitations", ""]
    lines.extend(f"- {item}" for item in pack["limitations"])
    lines.append("")
    lines += ["## Artifact hashes", ""]
    lines.append("| Path | SHA-256 | Bytes |")
    lines.append("|---|---|---:|")
    for artifact in pack["artifacts"]:
        lines.append(
            f"| `{artifact['path']}` | `{artifact['sha256']}` | {artifact['bytes']} |"
        )
    lines.append("")
    return "\n".join(lines)


def write_pack(
    run_dir: Path, output_dir: Path, pids: set[int] | None = None
) -> tuple[Path, Path]:
    pack = build_pack(run_dir, pids=pids)
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "evidence-pack.json"
    md_path = output_dir / "evidence-pack.md"
    json_path.write_text(json.dumps(pack, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    md_path.write_text(markdown(pack), encoding="utf-8")
    return json_path, md_path
