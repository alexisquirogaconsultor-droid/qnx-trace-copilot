# qnx-trace-copilot: detect → fix → prove (ipc_prio_inversion)

All timings below come from a real QNX 8.0 `tracelogger -w` capture
decoded by `traceprinter`. They are not synthetic and not invented.

- Guest CPU mode: `tcg (max,vendor=GenuineIntel)`
- Before trace: `testdata/real/runs/ipc_prio_inversion/before/before.traceprinter.txt` (17256 events, cps=2397190010)
- After trace: `testdata/real/runs/ipc_prio_inversion/after/after.traceprinter.txt` (15393 events, cps=2397190010)
- Finding counts before: ipc_priority_inversion=1
- Finding counts after: ipc_send_blocked=1

## Before

qnx-trace-copilot report for testdata/real/runs/ipc_prio_inversion/before/before.traceprinter.txt
events=17256 cpus=1 machine=x86pc release=8.0.0 cycles_per_sec=2397190010
Findings: ipc_priority_inversion=1

1. [high] ipc_priority_inversion @ 1054.547 ms (1605.329 ms)
   IPC priority inversion: pid 4972566 tid 3 (prio 40) blocked 1605.329 ms in MsgSend (SEND 1503.770 ms + REPLY 101.559 ms); server ran at prio [10] while pid 4972566 tid 4 (prio 15) ran 1497.547 ms
   server=(4972566, 2) channel=(4972566, 1) flags=_NTO_CHF_FIXED_PRIORITY; starved threads on the server path (runnable below the client): {pid 4972566 tid 2 prio 10: 1497.547 ms}; lower-than-client runners while the server path was runnable: {pid 4972566 tid 4 prio 15: 1481.810 ms, pid 163853 tid 14 prio 21: 4.165 ms, pid 282643 tid 9 prio 21: 4.055 ms, pid 163853 tid 18 prio 21: 2.587 ms, pid 163853 tid 28 prio 21: 2.018 ms} (prio-254 kernel helper time is not counted)
   evidence lines: 16900, 23630, 24489
   fix: Remove _NTO_CHF_FIXED_PRIORITY from ChannelCreate() so the server inherits the sender's priority (QNX default); QNX 8 also boosts a busy server when a higher-priority client SEND-blocks on it.


## Proposed fix

**Drop _NTO_CHF_FIXED_PRIORITY so the server inherits the client's priority**

The server thread stayed at its own priority while a higher-priority client waited on it, so a mid-priority thread ran instead. With default channel flags QNX runs the request at the sender's priority.

Applied to a copy of the demo: `testdata/real/runs/ipc_prio_inversion/fixed/ipc_prio_inversion.fixed.c`.

## After

qnx-trace-copilot report for testdata/real/runs/ipc_prio_inversion/after/after.traceprinter.txt
events=15393 cpus=1 machine=x86pc release=8.0.0 cycles_per_sec=2397190010
Findings: ipc_send_blocked=1

1. [high] ipc_send_blocked @ 1074.730 ms (191.356 ms)
   Slow server: pid 5169174 tid 3 (prio 40) was SEND-queued on pid 5169174 chid 1 in 1 request(s); worst wait 191.356 ms (queued 89.924 ms, served 101.432 ms)
   server receive threads on that channel: 1; server was busy with: pid 5169174 tid 5 (prio 10) x1; server time blocked on a mutex while clients waited: 0.000 ms
   evidence lines: 17173, 17500, 17900
   fix: Don't serialize a resource manager behind slow requests: add receive threads (thread_pool_*() or several dispatch_block() loops) and release the iofunc attribute lock (iofunc_attr_unlock()) around slow device work, or reply first and finish the work asynchronously.


## Before / after (real numbers)

- High-priority blocked / miss window **before**: **1605.329 ms**
  - IPC priority inversion: pid 4972566 tid 3 (prio 40) blocked 1605.329 ms in MsgSend (SEND 1503.770 ms + REPLY 101.559 ms); server ran at prio [10] while pid 4972566 tid 4 (prio 15) ran 1497.547 ms
- High-priority blocked / miss window **after**: **191.356 ms**
  - Slow server: pid 5169174 tid 3 (prio 40) was SEND-queued on pid 5169174 chid 1 in 1 request(s); worst wait 191.356 ms (queued 89.924 ms, served 101.432 ms)
- Delta: **1413.973 ms** (shorter after the fix)

## Microkernel IPC numbers (measured from the kernel trace)

- **before**: highest-priority client pid 4972566 tid 3 (prio 40): 1 MsgSend(s) to the demo's own servers, worst **1605.329 ms** (SEND-queued 1503.770 ms + REPLY 101.559 ms), mean 1605.329 ms; IPC wait-for cycles: 0
- **before**: pulses to pid 4972566 chid 1: 1 MsgSendPulse(), **0 refused**, 0 received, peak backlog 1 (max queued 1)
- **after**: highest-priority client pid 5169174 tid 3 (prio 40): 1 MsgSend(s) to the demo's own servers, worst **191.356 ms** (SEND-queued 89.924 ms + REPLY 101.432 ms), mean 191.356 ms; IPC wait-for cycles: 0
