# qnx-trace-copilot

A host-side copilot for QNX 8.0 kernel traces. It boots (or reuses) a QNX
SDP 8.0 guest in QEMU, captures a real `tracelogger -w` `.kev`, decodes it
with QNX `traceprinter`, and diagnoses real-time faults: **priority
inversion**, **missed deadlines**, **mutex/semaphore contention**, and
**interrupt occupancy**.

The standout is a closed **detect → fix → prove** loop. One command
proposes a concrete source fix for each finding, applies it to a *copy* of
the demo, rebuilds with `qcc`, re-runs on the same guest, captures a new
`.kev`, and writes a before/after report with **real numbers** from guest
cycle timestamps.

```bash
# after `source ~/qnx800/qnxsdp-env.sh` and a one-time QEMU image (see docs/QEMU_SETUP.md)
pip install -e .
qtc run ./priority_inversion
qtc run ./missed_deadline
# reports: testdata/real/runs/<demo>/{timeline.html,SUMMARY.md,before,after,fixed}
```

`timeline.html` is self-contained (per-thread SVG lanes, the inversion or
miss window highlighted, evidence line numbers in the `traceprinter` text).
`SUMMARY.md` is the same story in Markdown. Explanations are rule-based by
default. An optional local Ollama model may add a paragraph *if it is
already installed*; the tool never calls a paid API and never blocks on
LLM output. This box has no Ollama, so the shipped reports are rule-based.

## Real before / after (not invented)

Captured on QNX 8.0.0 in QEMU TCG (`-cpu max,vendor=GenuineIntel`),
`TRACE_CYCLES_PER_SEC=2394432116`. Guest `TRACE_DATE` is UTC; Europe/Madrid
is UTC+1 on these dates.

### Priority inversion — `testdata/real/runs/priority_inversion/`

Guest traces: 20:24:38 and 20:24:49 Europe/Madrid (1 Dec 2026).

| | High (tid 3, prio 40) blocked | Analyzer |
|---|---|---|
| **Before** (POSIX semaphore, no inheritance) | **1532.579 ms** in `THSEM` | `priority_inversion=1`, while Low tid 2 (prio 10) held the path and Mid tid 4 (prio 15) ran in between |
| **After** (`pthread_mutex` + `PTHREAD_PRIO_INHERIT`) | **401.660 ms** in `THMUTEX` | **no** inversion finding. 401.660 ms is the remaining legitimate hold (`HOLD_MS=400`) while Low sleeps with the lock. Mid can run during that sleep; that is not unbounded inversion. |
| **Delta** | **1130.919 ms** shorter | inversion 1 → 0 |

The after demo log also changes order: High gets the lock *before* Mid
finishes burning 1500 ms of CPU — Mid can no longer starve the boosted
holder.

### Missed deadline — `testdata/real/runs/missed_deadline/`

Guest traces: 20:26:17 and 20:26:25 Europe/Madrid (1 Dec 2026). The demo
emits `DEADLINE_START` / `DEADLINE_DONE` / `DEADLINE_MISS` both on stderr
and via `trace_logf()` as `USREVENT` strings, so detection is on real
trace data.

| | Result |
|---|---|
| **Before** (`HEAVY_MS=18` in a 10 ms period) | Analyzer: **4** `deadline_miss` findings; longest job **19.041 ms** vs a **10.000 ms** period. The program log recorded 5 misses (jobs 8, 9, 16, 17, 24). The `.kev` contains `USREVENT DEADLINE_MISS` for jobs 16, 17 and 24; job 8 is inferred from a late `DEADLINE_START`. The job 8/9 `USREVENT` lines are not in this `.kev` (likely a tracelogger drop during the first overrun burst). |
| **After** (`QTC_FIX_FIT_PERIOD`, `HEAVY_MS=4`) | Analyzer: **no findings**. Program log: `misses=0` for all 24 jobs. |

Raising the thread's priority cannot make 18 ms of work fit in 10 ms; the
copilot shortens the work (or you lengthen the period).

## Commands

```bash
qtc run ./priority_inversion          # boot/reuse guest, capture, fix, recapture, report
qtc run ./missed_deadline --out DIR
qtc run ./demo --detect-only          # skip the fix/after capture
qtc run ./demo --mutex-threshold-us 1000   # default; scoped to the demo pid
qtc analyze testdata/real/runs/priority_inversion/before/before.traceprinter.txt
qtc analyze TRACE --pid 1234 --mutex-threshold-us 50 --json
# backward compatible:
qnx-trace-copilot testdata/synthetic/priority_inversion.trace.txt
```

Mutex-contention findings are scoped to the target pid by default during
`qtc run`, and ignored below `--mutex-threshold-us` (1000 µs for `qtc run`,
50 µs for `qtc analyze` so the synthetic 200 µs test still fires).

## Repository layout

- `src/qnx_trace_copilot/` — parser, detectors, fixer, QEMU target, HTML/Markdown reports, `qtc` CLI
- `target/` — QNX 8.0 C demos (built with `qcc`; pthreads live in libc, do not link `-lpthread`)
- `testdata/synthetic/` — checked-in traces, including official `USREVENT` form
- `testdata/real/` — Phase 1 inversion capture (`pi.*`) and Phase 2 before/after runs
- `docs/QEMU_SETUP.md` — TCG is the supported path; KVM probe results
- `docs/TRACE_PIPELINE.md` — tracelogger → `.kev` → traceprinter → analyzer
- `docs/CODELAB.md` — walkthrough of the detect → fix → prove loop on QNX 8.0

## Requirements

- Python 3.11+ (stdlib only)
- QNX SDP 8.0 on the host (`qcc`, `traceprinter`, `mkqnximage`) under a
  QNX Everywhere / QDL non-commercial license
- `qemu-system-x86_64` (Debian 13 ships 10.0.13). TCG with
  `-cpu max,vendor=GenuineIntel` is the supported accelerator on this
  project; see `docs/QEMU_SETUP.md` for the KVM attempts.

18 unit tests: `PYTHONPATH=src python3 -m unittest discover -s tests -v`

License: MIT.
