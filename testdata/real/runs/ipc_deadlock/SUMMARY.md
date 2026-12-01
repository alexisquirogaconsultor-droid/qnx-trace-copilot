# qnx-trace-copilot: detect → fix → prove (ipc_deadlock)

All timings below come from a real QNX 8.0 `tracelogger -w` capture
decoded by `traceprinter`. They are not synthetic and not invented.

- Guest CPU mode: `tcg (max,vendor=GenuineIntel)`
- Before trace: `testdata/real/runs/ipc_deadlock/before/before.traceprinter.txt` (19067 events, cps=2397190010)
- After trace: `testdata/real/runs/ipc_deadlock/after/after.traceprinter.txt` (15929 events, cps=2397190010)
- Finding counts before: ipc_deadlock=1
- Finding counts after: none

## Before

qnx-trace-copilot report for testdata/real/runs/ipc_deadlock/before/before.traceprinter.txt
events=19067 cpus=1 machine=x86pc release=8.0.0 cycles_per_sec=2397190010
Findings: ipc_deadlock=1

1. [critical] ipc_deadlock @ 1073.034 ms (1500.421 ms)
   IPC deadlock: 2-thread SEND/REPLY cycle (pid 4542486 tid 2, pid 4542486 tid 3) held 1500.421 ms until a member was unblocked or destroyed
   cycle: pid 4542486 tid 2 SEND-blocked on chid 2 -> pid 4542486 tid 3 SEND-blocked on chid 1 -> (back to start); clients stuck behind it: pid 4542486 tid 4, pid 4542486 tid 5
   evidence lines: 15159, 15251, 33366
   fix: Enforce a send hierarchy: servers may only MsgSend() 'down' to lower-level servers. Notify upward with a non-blocking pulse (MsgSendPulse()/MsgDeliverEvent()) or move the call out of the receive loop.


## Proposed fix

**Break the IPC cycle: the lower server notifies upward with a pulse**

The trace shows two server threads SEND-blocked on each other while both clients stay REPLY-blocked. The copy keeps A -> B as a blocking MsgSend() but turns B -> A into MsgSendPulse(), so messages only flow down the hierarchy.

Applied to a copy of the demo: `testdata/real/runs/ipc_deadlock/fixed/ipc_deadlock.fixed.c`.

## After

qnx-trace-copilot report for testdata/real/runs/ipc_deadlock/after/after.traceprinter.txt
events=15929 cpus=1 machine=x86pc release=8.0.0 cycles_per_sec=2397190010
No findings with the current rules and thresholds.


## Before / after (real numbers)

- High-priority blocked / miss window **before**: **1500.421 ms**
  - IPC deadlock: 2-thread SEND/REPLY cycle (pid 4542486 tid 2, pid 4542486 tid 3) held 1500.421 ms until a member was unblocked or destroyed
- After the fix, the analyzer reported **no** ipc_deadlock finding.
- The 1500.421 ms window is **gone** from the after report.

## Microkernel IPC numbers (measured from the kernel trace)

- **before**: highest-priority client pid 4542486 tid 4 (prio 20): 4 MsgSend(s) to the demo's own servers, worst **1502.403 ms** (SEND-queued 0.000 ms + REPLY 1502.403 ms), mean 1501.192 ms; IPC wait-for cycles: 1
- **after**: highest-priority client pid 4739094 tid 4 (prio 20): 3 MsgSend(s) to the demo's own servers, worst **3.823 ms** (SEND-queued 0.000 ms + REPLY 3.823 ms), mean 1.325 ms; IPC wait-for cycles: 0
- **after**: pulses to pid 4739094 chid 1: 1 MsgSendPulse(), **0 refused**, 1 received, peak backlog 1 (max queued 1)
