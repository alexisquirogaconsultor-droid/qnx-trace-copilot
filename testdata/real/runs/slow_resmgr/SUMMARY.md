# qnx-trace-copilot: detect → fix → prove (slow_resmgr)

All timings below come from a real QNX 8.0 `tracelogger -w` capture
decoded by `traceprinter`. They are not synthetic and not invented.

- Guest CPU mode: `tcg (max,vendor=GenuineIntel)`
- Before trace: `testdata/real/runs/slow_resmgr/before/before.traceprinter.txt` (21576 events, cps=2397190010)
- After trace: `testdata/real/runs/slow_resmgr/after/after.traceprinter.txt` (18630 events, cps=2397190010)
- Finding counts before: ipc_send_blocked=1
- Finding counts after: none

## Before

qnx-trace-copilot report for testdata/real/runs/slow_resmgr/before/before.traceprinter.txt
events=21576 cpus=1 machine=x86pc release=8.0.0 cycles_per_sec=2397190010
Findings: ipc_send_blocked=1

1. [high] ipc_send_blocked @ 1058.715 ms (197.205 ms)
   Slow server: pid 5402646 tid 3 (prio 30) was SEND-queued on pid 5406743 chid 1 in 10 request(s); worst wait 197.205 ms (queued 197.046 ms, served 0.159 ms)
   server receive threads on that channel: 1; server was busy with: pid 5402646 tid 2 (prio 10) x10; server time blocked on a mutex while clients waited: 0.000 ms
   evidence lines: 14718, 15136, 15182
   fix: Don't serialize a resource manager behind slow requests: add receive threads (thread_pool_*() or several dispatch_block() loops) and release the iofunc attribute lock (iofunc_attr_unlock()) around slow device work, or reply first and finish the work asynchronously.


## Proposed fix

**Serve the resource manager from several threads and unlock the attr during slow I/O**

The high-priority client was queued (THSEND) behind bulk requests from a low-priority client. More receive threads let QNX hand its request to a free thread at its own priority; releasing the iofunc attribute lock stops the threads from serializing again.

Applied to a copy of the demo: `testdata/real/runs/slow_resmgr/fixed/slow_resmgr.fixed.c`.

## After

qnx-trace-copilot report for testdata/real/runs/slow_resmgr/after/after.traceprinter.txt
events=18630 cpus=1 machine=x86pc release=8.0.0 cycles_per_sec=2397190010
No findings with the current rules and thresholds.


## Before / after (real numbers)

- High-priority blocked / miss window **before**: **197.205 ms**
  - Slow server: pid 5402646 tid 3 (prio 30) was SEND-queued on pid 5406743 chid 1 in 10 request(s); worst wait 197.205 ms (queued 197.046 ms, served 0.159 ms)
- After the fix, the analyzer reported **no** ipc_send_blocked finding.
- The 197.205 ms window is **gone** from the after report.

## Microkernel IPC numbers (measured from the kernel trace)

- **before**: highest-priority client pid 5402646 tid 3 (prio 30): 10 MsgSend(s) to the demo's own servers, worst **197.205 ms** (SEND-queued 197.046 ms + REPLY 0.159 ms), mean 174.060 ms; IPC wait-for cycles: 0
- **after**: highest-priority client pid 5603350 tid 3 (prio 30): 10 MsgSend(s) to the demo's own servers, worst **1.116 ms** (SEND-queued 0.000 ms + REPLY 1.116 ms), mean 0.876 ms; IPC wait-for cycles: 0
