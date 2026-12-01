"""Self-contained HTML timeline report for a (before, after) pair of traces."""

from __future__ import annotations

import html
from collections import defaultdict
from pathlib import Path

from .model import Event, Finding, Trace

# States we draw as lane segments
LANE_STATES = {
    "THRUNNING": "#3dd68c",
    "THSEM": "#ff5d5d",
    "THMUTEX": "#ff8a4c",
    "THREADY": "#7aa2ff",
    "THNANOSLEEP": "#8b8fa3",
    "THREPLY": "#c084fc",
    "THRECEIVE": "#67e8f9",
    "THJOIN": "#f9a8d4",
    "THCONDVAR": "#fbbf24",
}


def _ms(trace: Trace, cycles: int) -> float | None:
    ns = trace.ns(cycles)
    return None if ns is None else ns / 1e6


def _thread_segments(trace: Trace, pids: set[int] | None) -> dict[tuple[int, int], list[tuple[float, float, str]]]:
    """Return per-thread (start_ms, end_ms, state) segments."""
    cur: dict[tuple[int, int], tuple[float, str]] = {}
    segs: dict[tuple[int, int], list[tuple[float, float, str]]] = defaultdict(list)
    last_ms = 0.0
    for ev in trace.events:
        t = _ms(trace, ev.cycles)
        if t is None:
            continue
        last_ms = t
        if ev.class_name != "THREAD" or ev.thread_key is None:
            continue
        key = ev.thread_key
        if pids is not None and key[0] not in pids:
            continue
        if key in cur:
            t0, st = cur[key]
            if t > t0:
                segs[key].append((t0, t, st))
        cur[key] = (t, ev.event_name)
    for key, (t0, st) in cur.items():
        if last_ms > t0:
            segs[key].append((t0, last_ms, st))
    return segs


def _thread_prios(trace: Trace) -> dict[tuple[int, int], int]:
    """Last priority seen per thread (wide-mode THREAD events carry it).

    Threads start with their creator's priority and set their own right
    after, so the last value is closest to the thread's base priority."""
    out: dict[tuple[int, int], int] = {}
    for ev in trace.events:
        if ev.class_name == "THREAD" and ev.thread_key is not None and ev.priority is not None:
            out[ev.thread_key] = ev.priority
    return out


def _window(trace: Trace, findings: list[Finding]) -> tuple[float, float] | None:
    interesting = [f for f in findings if f.kind in {"priority_inversion", "deadline_miss"}]
    if not interesting:
        interesting = findings
    if not interesting:
        return None
    starts = [_ms(trace, f.start_cycles) for f in interesting]
    ends = [_ms(trace, f.end_cycles) for f in interesting]
    if any(x is None for x in starts + ends):
        return None
    return (min(x for x in starts if x is not None), max(x for x in ends if x is not None))


def _finding_block(trace: Trace, findings: list[Finding], title: str) -> str:
    if not findings:
        return f"<h3>{html.escape(title)}</h3><p class='ok'>No findings with the current rules and thresholds.</p>"
    rows = []
    for i, f in enumerate(findings, 1):
        t0 = _ms(trace, f.start_cycles)
        dur = f.duration_ns(trace)
        t0s = f"{t0:.3f} ms" if t0 is not None else "n/a"
        durs = f"{dur/1e6:.3f} ms" if dur is not None else "n/a"
        ev = ", ".join(str(n) for n in f.evidence)
        rows.append(
            "<div class='finding'>"
            f"<div class='fh'><span class='sev {html.escape(f.severity)}'>{html.escape(f.severity)}</span> "
            f"{i}. {html.escape(f.kind)} @ {html.escape(t0s)} ({html.escape(durs)})</div>"
            f"<p>{html.escape(f.summary)}</p>"
            f"<p class='detail'>{html.escape(f.detail)}</p>"
            f"<p class='ev'>evidence lines: {html.escape(ev)}</p>"
            f"<p class='fix'><strong>fix:</strong> {html.escape(f.recommendation)}</p>"
            "</div>"
        )
    return f"<h3>{html.escape(title)}</h3>" + "\n".join(rows)


def _lanes_svg(
    trace: Trace,
    segments: dict[tuple[int, int], list[tuple[float, float, str]]],
    window: tuple[float, float] | None,
    width: int = 960,
    row_h: int = 26,
) -> str:
    if not segments:
        return "<p>No THREAD segments for the selected pid.</p>"
    # x range: prefer a padded finding window, else full span
    all_t = [t for segs in segments.values() for t0, t1, _ in segs for t in (t0, t1)]
    if not all_t:
        return "<p>No timed THREAD segments.</p>"
    xmin, xmax = min(all_t), max(all_t)
    if window:
        pad = max(20.0, (window[1] - window[0]) * 0.25)
        xmin = max(xmin, window[0] - pad)
        xmax = min(xmax, window[1] + pad)
        if xmax <= xmin:
            xmin, xmax = window[0], window[1] + 1
    span = max(xmax - xmin, 0.001)
    keys = sorted(segments, key=lambda k: (k[0], k[1]))
    prios = _thread_prios(trace)
    label_w = 300
    plot_w = width - label_w - 16
    height = 40 + row_h * len(keys)
    parts = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" role="img" aria-label="thread timeline">'
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="#0b1220"/>'
    ]
    if window:
        x0 = label_w + (window[0] - xmin) / span * plot_w
        x1 = label_w + (window[1] - xmin) / span * plot_w
        parts.append(
            f'<rect x="{x0:.1f}" y="28" width="{max(x1-x0, 1):.1f}" height="{row_h*len(keys)+4}" '
            f'fill="#ff5d5d22" stroke="#ff5d5d" stroke-dasharray="4 3"/>'
        )
        parts.append(
            f'<text x="{x0:.1f}" y="18" fill="#ffb4b4" font-size="11" font-family="ui-sans-serif,system-ui">'
            f'finding window {window[0]:.1f}–{window[1]:.1f} ms</text>'
        )
    for i, key in enumerate(keys):
        y = 32 + i * row_h
        name = (trace.process_name(key[0]) or f"pid {key[0]}").rsplit("/", 1)[-1]
        prio = prios.get(key)
        label = f"{name} tid {key[1]}" + (f" prio {prio}" if prio is not None else "")
        parts.append(
            f'<text x="8" y="{y+14}" fill="#d7dde8" font-size="12" font-family="ui-monospace,monospace">'
            f"{html.escape(label)}</text>"
        )
        for t0, t1, st in segments[key]:
            if t1 < xmin or t0 > xmax:
                continue
            a = label_w + (max(t0, xmin) - xmin) / span * plot_w
            b = label_w + (min(t1, xmax) - xmin) / span * plot_w
            color = LANE_STATES.get(st, "#445")
            parts.append(
                f'<rect x="{a:.1f}" y="{y+3}" width="{max(b-a, 0.8):.1f}" height="{row_h-6}" '
                f'rx="2" fill="{color}"><title>{html.escape(st)} {t0:.3f}–{t1:.3f} ms</title></rect>'
            )
    # axis
    parts.append(
        f'<text x="{label_w}" y="{height-6}" fill="#8b8fa3" font-size="10" font-family="ui-monospace,monospace">'
        f"{xmin:.1f} ms</text>"
        f'<text x="{width-8}" y="{height-6}" fill="#8b8fa3" font-size="10" text-anchor="end" '
        f'font-family="ui-monospace,monospace">{xmax:.1f} ms</text>'
    )
    parts.append("</svg>")
    legend = " ".join(
        f'<span class="swatch" style="background:{c}"></span>{html.escape(s)}'
        for s, c in LANE_STATES.items()
    )
    return '<div class="legend">' + legend + "</div>\n" + "".join(parts)


def write_html(
    path: Path,
    *,
    before: Trace,
    before_findings: list[Finding],
    after: Trace | None = None,
    after_findings: list[Finding] | None = None,
    pids: set[int] | None = None,
    after_pids: set[int] | None = None,
    title: str = "qnx-trace-copilot",
    meta: dict[str, str] | None = None,
    markdown_summary: str = "",
    llm_note: str | None = None,
) -> Path:
    meta = meta or {}
    win = _window(before, before_findings)
    segs_b = _thread_segments(before, pids)
    body = [
        f"<h1>{html.escape(title)}</h1>",
        "<p class='sub'>Rule-based analysis of QNX 8.0 <code>traceprinter</code> text. "
        "Numbers come from the captured trace; nothing here is invented.</p>",
    ]
    if meta:
        body.append("<dl class='meta'>" + "".join(
            f"<dt>{html.escape(k)}</dt><dd>{html.escape(v)}</dd>" for k, v in meta.items()
        ) + "</dl>")
    body.append("<h2>Before (demo with the bug)</h2>")
    body.append(_lanes_svg(before, segs_b, win))
    body.append(_finding_block(before, before_findings, "Findings before the fix"))
    if after is not None:
        # The fixed binary runs as a new process, so its pid differs from the before run.
        segs_a = _thread_segments(after, after_pids if after_pids is not None else pids)
        win_a = _window(after, after_findings or [])
        # use same window scale? show after's own window or the before window for comparison
        body.append("<h2>After (fix applied)</h2>")
        body.append(_lanes_svg(after, segs_a, win_a or win))
        body.append(_finding_block(after, after_findings or [], "Findings after the fix"))
    if llm_note:
        body.append("<h2>Optional local-model note</h2>")
        body.append(f"<p class='llm'>{html.escape(llm_note)}</p>")
    else:
        body.append(
            "<p class='muted'>Explanations are rule-based. No local LLM was used "
            "(none is required; paid APIs are never called).</p>"
        )
    if markdown_summary:
        body.append("<h2>Markdown summary</h2>")
        body.append(f"<pre class='md'>{html.escape(markdown_summary)}</pre>")
    css = """
:root { color-scheme: dark; }
body { font-family: ui-sans-serif, system-ui, sans-serif; background:#071018; color:#e8edf5;
  margin:0 auto; max-width: 1100px; padding: 24px 20px 64px; line-height:1.45; }
h1 { font-size:1.6rem; margin:0 0 .3rem; letter-spacing:-.02em; }
.sub { color:#9aa4b5; margin-top:0; }
h2 { margin-top:2rem; border-bottom:1px solid #1e2a3d; padding-bottom:.3rem; }
h3 { margin-top:1.2rem; }
.meta { display:grid; grid-template-columns: 12rem 1fr; gap:.2rem 1rem; color:#c5cdd8; }
.meta dt { color:#8b8fa3; }
.legend { display:flex; flex-wrap:wrap; gap:.5rem 1rem; font-size:.8rem; color:#c5cdd8; margin: .6rem 0; }
.swatch { display:inline-block; width:11px; height:11px; border-radius:2px; margin-right:.3rem; vertical-align:middle; }
.finding { background:#101a2b; border:1px solid #223049; border-radius:8px; padding:.8rem 1rem; margin:.6rem 0; }
.fh { font-weight:600; }
.sev { font-size:.7rem; text-transform:uppercase; padding:.1rem .4rem; border-radius:4px; margin-right:.4rem; }
.sev.high { background:#5b1a1a; color:#ffd0d0; }
.sev.medium { background:#5b3d12; color:#ffe0b0; }
.detail,.ev,.fix { color:#b7c0ce; font-size:.92rem; }
.ok { color:#3dd68c; }
.muted { color:#8b8fa3; }
.md, .llm { background:#101a2b; border:1px solid #223049; border-radius:8px; padding:1rem; overflow:auto; white-space:pre-wrap; }
code { font-family: ui-monospace, monospace; }
"""
    doc = (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        f"<title>{html.escape(title)}</title><style>{css}</style></head><body>"
        + "\n".join(body)
        + "</body></html>\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(doc, encoding="utf-8")
    return path
