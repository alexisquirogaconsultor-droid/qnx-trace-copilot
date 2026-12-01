# Codelab: detect, fix, and prove a priority inversion on QNX 8.0

This walkthrough teaches one QNX 8.0 task: capture a wide-mode kernel
trace of a classic three-task inversion, read it with `traceprinter`,
replace a POSIX semaphore with a mutex that uses `PTHREAD_PRIO_INHERIT`,
and prove with a second real `.kev` that the high-priority thread's
blocked time dropped from the mid-priority burn window to the remaining
legitimate hold.

You can do every step by hand. `qtc run ./priority_inversion` performs
the same loop in one command. The numbers below are from a real capture
on QNX 8.0.0 in QEMU (1 Dec 2026); yours will be close but not identical.

## What you need

- QNX SDP 8.0 on Linux (`qcc`, `traceprinter`, `mkqnximage`, `tracelogger`
  in the target image)
- A QEMU image as in `docs/QEMU_SETUP.md` (TCG,
  `-cpu max,vendor=GenuineIntel` is the supported path documented there)
- This repository, so you have `target/priority_inversion.c`

## 1. Build the broken demo

```bash
source ~/qnx800/qnxsdp-env.sh
make -C target
```

The default build uses a `sem_t`. On QNX, **mutexes propagate a waiter's
priority to the holder; semaphores do not.** That is the bug.

## 2. Capture a wide-mode trace

On the guest (SSH as root):

```bash
tracelogger -f /data/home/root/before.kev -s 8 -w &
sleep 1
./priority_inversion.before
wait
```

Copy `before.kev` back and decode:

```bash
traceprinter -f before.kev > before.traceprinter.txt
qtc analyze before.traceprinter.txt --pid <demo pid>
```

On the Phase 2 capture, High (tid 3, prio 40) entered `THSEM` at
1060.597 ms and stayed there for **1532.579 ms** while Low (tid 2, prio
10) held the semaphore and Mid (tid 4, prio 15) ran. That 1.5 s window
is Mid's CPU burn, not the 400 ms legitimate hold.

## 3. Apply the QNX-specific fix

On a *copy* of the source, create a mutex with inheritance:

```c
pthread_mutexattr_t attr;
pthread_mutexattr_init(&attr);
pthread_mutexattr_setprotocol(&attr, PTHREAD_PRIO_INHERIT);
pthread_mutex_init(&lock, &attr);
```

(`PTHREAD_PRIO_INHERIT` is 0 on QNX; it is also the default for
mutexes. The point of the fix is to stop using a semaphore around a
critical section that a high-priority thread will wait on.)

Rebuild with `qcc -Wall -Wextra -O2` and capture a second `.kev` the
same way.

## 4. Prove it with numbers

On the Phase 2 after-capture, High waited **401.660 ms** in `THMUTEX`
and the inversion detector was **silent**. 401.660 ms is the remaining
`HOLD_MS=400` sleep while Low still holds the lock — Mid may run during
that sleep, but it no longer stretches High's wait out to 1.5 s. The
after-log order also flips: High obtains the lock *before* Mid finishes
its 1500 ms burn.

Delta: **1130.919 ms** less blocked time for the high-priority thread.

## 5. Optional: missed deadlines

`target/missed_deadline.c` shows a different QNX-visible fault. It logs
`DEADLINE_*` via `trace_logf()` so `traceprinter` emits official
`USREVENT` strings. A job of 18 ms cannot meet a 10 ms period; raising
priority will not help. Shorten the work or lengthen the period, recapture,
and the `DEADLINE_MISS` events disappear (Phase 2: 4 analyzer findings,
longest job 19.041 ms, then zero findings and `misses=0` in the log).

`qtc run ./missed_deadline` is the one-command version of that loop.
