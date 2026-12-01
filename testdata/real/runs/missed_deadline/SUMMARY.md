# qnx-trace-copilot: detect → fix → prove (missed_deadline)

All timings below come from a real QNX 8.0 `tracelogger -w` capture
decoded by `traceprinter`. They are not synthetic and not invented.

- Guest CPU mode: `tcg (max,vendor=GenuineIntel)`
- Before trace: `testdata/real/runs/missed_deadline/before/before.traceprinter.txt` (17383 events, cps=2394432116)
- After trace: `testdata/real/runs/missed_deadline/after/after.traceprinter.txt` (18149 events, cps=2394432116)
- Finding counts before: deadline_miss=4
- Finding counts after: none

## Before

qnx-trace-copilot report for testdata/real/runs/missed_deadline/before/before.traceprinter.txt
events=17383 cpus=1 machine=x86pc release=8.0.0 cycles_per_sec=2394432116
Findings: deadline_miss=4

1. [high] deadline_miss @ 1085.188 ms (19.041 ms)
   Missed deadline: data/home/root/missed_deadline.before tid 1 took 19.041 ms (period 10.000 ms)
   A new period started before the previous job completed; the interval exceeded the declared period.
   evidence lines: 17728, 17947
   fix: Shorten the work in the periodic thread, raise its priority, or lengthen the period. Check for priority inversion or interrupt load in the same window (run the other detectors on this trace). On QNX, use a CLOCK_MONOTONIC absolute clock_nanosleep (TIMER_ABSTIME) so delays do not accumulate, and avoid unbounded work while the lock or server of a higher-rate thread is held.

2. [high] deadline_miss @ 1165.328 ms (18.383 ms)
   Missed deadline: data/home/root/missed_deadline.before tid 1 took 18.383 ms (period 10.000 ms)
   Program emitted DEADLINE_MISS (overdue_ns=9232655).
   evidence lines: 19535, 19659
   fix: Shorten the work in the periodic thread, raise its priority, or lengthen the period. Check for priority inversion or interrupt load in the same window (run the other detectors on this trace). On QNX, use a CLOCK_MONOTONIC absolute clock_nanosleep (TIMER_ABSTIME) so delays do not accumulate, and avoid unbounded work while the lock or server of a higher-rate thread is held.

3. [high] deadline_miss @ 1183.998 ms (2.362 ms)
   Missed deadline: data/home/root/missed_deadline.before tid 1 took 2.362 ms (period 10.000 ms)
   Program emitted DEADLINE_MISS (overdue_ns=1900493).
   evidence lines: 19755, 19852
   fix: Shorten the work in the periodic thread, raise its priority, or lengthen the period. Check for priority inversion or interrupt load in the same window (run the other detectors on this trace). On QNX, use a CLOCK_MONOTONIC absolute clock_nanosleep (TIMER_ABSTIME) so delays do not accumulate, and avoid unbounded work while the lock or server of a higher-rate thread is held.

4. [high] deadline_miss @ 1245.401 ms (18.419 ms)
   Missed deadline: data/home/root/missed_deadline.before tid 1 took 18.419 ms (period 10.000 ms)
   Program emitted DEADLINE_MISS (overdue_ns=9305980).
   evidence lines: 21375, 21505
   fix: Shorten the work in the periodic thread, raise its priority, or lengthen the period. Check for priority inversion or interrupt load in the same window (run the other detectors on this trace). On QNX, use a CLOCK_MONOTONIC absolute clock_nanosleep (TIMER_ABSTIME) so delays do not accumulate, and avoid unbounded work while the lock or server of a higher-rate thread is held.


## Proposed fix

**Shorten the heavy job so it fits in the period**

The thread missed its own deadline because HEAVY_MS was longer than PERIOD_MS. Raising priority cannot make 18 ms of work fit in a 10 ms period. The fix sets QTC_FIX_FIT_PERIOD (HEAVY_MS=4).

Applied to a copy of the demo: `testdata/real/runs/missed_deadline/fixed/missed_deadline.fixed.c`.

## After

qnx-trace-copilot report for testdata/real/runs/missed_deadline/after/after.traceprinter.txt
events=18149 cpus=1 machine=x86pc release=8.0.0 cycles_per_sec=2394432116
No findings with the current rules and thresholds.


## Before / after (real numbers)

- High-priority blocked / miss window **before**: **19.041 ms**
  - 4 deadline miss(es); longest Missed deadline: data/home/root/missed_deadline.before tid 1 took 19.041 ms (period 10.000 ms)
- After the fix, the analyzer reported **no** priority-inversion or deadline-miss finding.
- The 19.041 ms inversion/miss window is **gone** from the after report.
