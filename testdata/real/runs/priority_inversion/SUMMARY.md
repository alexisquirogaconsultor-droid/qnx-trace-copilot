# qnx-trace-copilot: detect → fix → prove (priority_inversion)

All timings below come from a real QNX 8.0 `tracelogger -w` capture
decoded by `traceprinter`. They are not synthetic and not invented.

- Guest CPU mode: `tcg (max,vendor=GenuineIntel)`
- Before trace: `testdata/real/runs/priority_inversion/before/before.traceprinter.txt` (21439 events, cps=2394432116)
- After trace: `testdata/real/runs/priority_inversion/after/after.traceprinter.txt` (21170 events, cps=2394432116)
- Finding counts before: mutex_contention=2, priority_inversion=1
- Finding counts after: mutex_contention=2

## Before

qnx-trace-copilot report for testdata/real/runs/priority_inversion/before/before.traceprinter.txt
events=21439 cpus=1 machine=x86pc release=8.0.0 cycles_per_sec=2394432116
Findings: mutex_contention=2, priority_inversion=1

1. [high] mutex_contention @ 1054.550 ms (5.772 ms)
   Mutex contention: data/home/root/priority_inversion.before tid 3, prio 40 waited 5.772 ms in THMUTEX
   wait_state=THMUTEX end_state=THREADY
   evidence lines: 13576, 15496
   fix: If this is a mutex, confirm the critical section is short and that priority inheritance is enabled (QNX default for mutexes). If this is a semaphore, switch to a mutex so a high-priority waiter can boost the holder. Look for the holder thread in the same window.

2. [high] mutex_contention @ 1060.597 ms (1532.579 ms)
   Semaphore contention: data/home/root/priority_inversion.before tid 3, prio 40 waited 1532.579 ms in THSEM
   wait_state=THSEM end_state=THREADY
   evidence lines: 15548, 23069
   fix: If this is a mutex, confirm the critical section is short and that priority inheritance is enabled (QNX default for mutexes). If this is a semaphore, switch to a mutex so a high-priority waiter can boost the holder. Look for the holder thread in the same window.

3. [high] priority_inversion @ 1060.597 ms (1532.579 ms)
   Priority inversion: data/home/root/priority_inversion.before tid 3 (prio 40) was THSEM while data/home/root/priority_inversion.before tid 2 (prio 10) held the CPU path and data/home/root/priority_inversion.before tid 4 (prio 15) ran in between (1532.579 ms)
   high=(888854, 3) state=THSEM prio=40; low=(888854, 2) prio=10; medium=(888854, 4) prio=15; resolved=True
   evidence lines: 15548, 15549, 18718
   fix: On QNX, prefer mutexes over semaphores around critical sections: mutexes propagate priority (priority inheritance); semaphores do not. Confirm inheritance was not disabled on the mutex or channel. If this is a client/server design, give the server a priority at least as high as its highest client, or rely on message-passing priority inheritance.


## Proposed fix

**Replace the semaphore with a PTHREAD_PRIO_INHERIT mutex**

On QNX, mutexes propagate the waiter's priority to the holder; semaphores do not. After this change, Mid (prio 15) cannot keep the boosted Low (now 40) from releasing the lock, so High's blocked time should fall from the inversion window to roughly the remaining legitimate hold time.

Applied to a copy of the demo: `testdata/real/runs/priority_inversion/fixed/priority_inversion.fixed.c`.

## After

qnx-trace-copilot report for testdata/real/runs/priority_inversion/after/after.traceprinter.txt
events=21170 cpus=1 machine=x86pc release=8.0.0 cycles_per_sec=2394432116
Findings: mutex_contention=2

1. [high] mutex_contention @ 1027.999 ms (5.761 ms)
   Mutex contention: data/home/root/priority_inversion.after tid 3, prio 40 waited 5.761 ms in THMUTEX
   wait_state=THMUTEX end_state=THREADY
   evidence lines: 13286, 15209
   fix: If this is a mutex, confirm the critical section is short and that priority inheritance is enabled (QNX default for mutexes). If this is a semaphore, switch to a mutex so a high-priority waiter can boost the holder. Look for the holder thread in the same window.

2. [high] mutex_contention @ 1033.956 ms (401.660 ms)
   Mutex contention: data/home/root/priority_inversion.after tid 3, prio 40 waited 401.660 ms in THMUTEX
   wait_state=THMUTEX end_state=THREADY
   evidence lines: 15261, 22124
   fix: If this is a mutex, confirm the critical section is short and that priority inheritance is enabled (QNX default for mutexes). If this is a semaphore, switch to a mutex so a high-priority waiter can boost the holder. Look for the holder thread in the same window.


## Before / after (real numbers)

- High-priority blocked / miss window **before**: **1532.579 ms**
  - Priority inversion: data/home/root/priority_inversion.before tid 3 (prio 40) was THSEM while data/home/root/priority_inversion.before tid 2 (prio 10) held the CPU path and data/home/root/priority_inversion.before tid 4 (prio 15) ran in between (1532.579 ms)
- High-priority blocked / miss window **after**: **401.660 ms**
  - Mutex contention: data/home/root/priority_inversion.after tid 3, prio 40 waited 401.660 ms in THMUTEX
- Delta: **1130.919 ms** (shorter after the fix)
