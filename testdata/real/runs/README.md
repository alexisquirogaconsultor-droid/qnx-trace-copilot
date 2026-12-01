# Real detect → fix → prove captures

These files were produced by `qtc run` against a live QNX 8.0.0 QEMU
guest (TCG, `-cpu max,vendor=GenuineIntel`) on 1 Dec 2026. They are not
synthetic.

Each demo directory contains:

- `before/{before.kev,before.traceprinter.txt,before.log}` — faulted build
- `after/{after.kev,after.traceprinter.txt,after.log}` — fixed copy, same guest
- `fixed/*.fixed.c` — source copy the copilot actually compiled
- `timeline.html` — self-contained timeline (per-thread lanes, evidence lines)
- `SUMMARY.md` — Markdown report with the real before/after numbers

Guest `TRACE_DATE` is UTC. Europe/Madrid (UTC+1) local times:

| Capture | TRACE_DATE (guest UTC) | Europe/Madrid |
|---|---|---|
| priority_inversion before | Tue Dec 1 19:24:38 2026 | 20:24:38 |
| priority_inversion after | Tue Dec 1 19:24:49 2026 | 20:24:49 |
| missed_deadline before | Tue Dec 1 19:26:17 2026 | 20:26:17 |
| missed_deadline after | Tue Dec 1 19:26:25 2026 | 20:26:25 |
| ipc_deadlock before / after | Tue Dec 1 20:23:10 / 20:23:18 2026 | 21:23:10 / 21:23:18 |
| ipc_prio_inversion before / after | Tue Dec 1 20:23:26 / 20:23:34 2026 | 21:23:26 / 21:23:34 |
| slow_resmgr before / after | Tue Dec 1 20:23:42 / 20:23:50 2026 | 21:23:42 / 21:23:50 |
| pulse_drop before / after | Tue Dec 1 20:23:59 / 20:24:07 2026 | 21:23:59 / 21:24:07 |

`TRACE_CYCLES_PER_SEC=2394432116` (IPC runs: `2397190010`, after a guest reboot), `TRACE_CPU_NUM=1`, `TRACE_SYS_RELEASE=8.0.0`.

Headline numbers are in the repo `README.md` and in each `SUMMARY.md`.

The committed `missed_deadline` logs record `DEMO_EXIT:0` on the faulted
run (there were misses) and `DEMO_EXIT:1` on the fixed run (zero misses).
That inversion was a bug in `target/missed_deadline.c` (the process exit
status was backwards). The source now exits 0 when there are no misses
and 1 when there are. The log files themselves are unchanged historical
captures.
