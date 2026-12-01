# qnx-trace-copilot: detect → fix → prove (pulse_drop)

All timings below come from a real QNX 8.0 `tracelogger -w` capture
decoded by `traceprinter`. They are not synthetic and not invented.

- Guest CPU mode: `tcg (max,vendor=GenuineIntel)`
- Before trace: `testdata/real/runs/pulse_drop/before/before.traceprinter.txt` (14530 events, cps=2397190010)
- After trace: `testdata/real/runs/pulse_drop/after/after.traceprinter.txt` (15552 events, cps=2397190010)
- Finding counts before: pulse_dropped=1
- Finding counts after: none

## Before

qnx-trace-copilot report for testdata/real/runs/pulse_drop/before/before.traceprinter.txt
events=14530 cpus=1 machine=x86pc release=8.0.0 cycles_per_sec=2397190010
Findings: pulse_dropped=1

1. [high] pulse_dropped @ 1021.294 ms (203.885 ms)
   96 of 129 pulses to pid 5836822 chid 1 were refused by the kernel (errno 11 (EAGAIN) x96); receiver got 33. Peak backlog demanded 32, at most 8 were ever queued
   channel flags=_NTO_CHF_PULSE_POOL|_NTO_CHF_PRIVATE; senders=[(5836822, 1)]; peak_demand=32
   evidence lines: 14039, 14045, 14051, 14057, 14063, 14069, 14075, 14081, 14087, 14093, 14099, 14105
   fix: The channel's private pulse pool is too small for the burst. Size nto_channel_config.num_pulses above the measured peak backlog (32), drain faster (receiver priority), and never ignore MsgSendPulse() errors.


## Proposed fix

**Size the channel's private pulse pool from the measured backlog**

MsgSendPulse() calls failed with EAGAIN because the pulse pool was smaller than the burst. The trace shows a peak backlog of 32 pulses; the copy sizes nto_channel_config.num_pulses accordingly.

Applied to a copy of the demo: `testdata/real/runs/pulse_drop/fixed/pulse_drop.fixed.c`.

## After

qnx-trace-copilot report for testdata/real/runs/pulse_drop/after/after.traceprinter.txt
events=15552 cpus=1 machine=x86pc release=8.0.0 cycles_per_sec=2397190010
No findings with the current rules and thresholds.


## Before / after (real numbers)

- No before blocked-time number was computed.
- After the fix, the analyzer reported **no** pulse_dropped finding.

## Microkernel IPC numbers (measured from the kernel trace)

- **before**: pulses to pid 5836822 chid 1: 129 MsgSendPulse(), **96 refused**, 33 received, peak backlog 32 (max queued 8)
- **after**: pulses to pid 6037526 chid 1: 129 MsgSendPulse(), **0 refused**, 129 received, peak backlog 32 (max queued 32)
