# QNX 8.0 demo programs

Build on the host, after `source ~/qnx800/qnxsdp-env.sh`:

```bash
make
```

Pthreads are in libc on QNX. Do **not** pass `-lpthread` (`qcc` will
fail to find that library).

- `priority_inversion.c` — Low (prio 10) holds a lock for `HOLD_MS=400`
  (including a sleep), High (40) waits, Mid (15) burns `BURN_MS=1500` of
  CPU. The default build uses a **POSIX semaphore** (no priority
  inheritance), so Mid starves Low and High stays in `THSEM` for the
  mid-burn window. Defining `QTC_FIX_PRIO_INHERIT_MUTEX` (what `qtc run`
  prepends on a copy) switches to a `pthread_mutex` with
  `PTHREAD_PRIO_INHERIT`. High's blocked time then falls to the
  remaining legitimate hold (~400 ms).
- `missed_deadline.c` — a `SCHED_RR` thread with a 10 ms
  `CLOCK_MONOTONIC` / `TIMER_ABSTIME` period. Every 8th job burns
  `HEAVY_MS=18` ms. Markers `DEADLINE_START` / `DEADLINE_DONE` /
  `DEADLINE_MISS` go to stderr and to the kernel trace via
  `trace_logf()`. `QTC_FIX_FIT_PERIOD` sets `HEAVY_MS=4` so every job
  fits.

Run them under `qtc run ./priority_inversion` / `qtc run ./missed_deadline`,
or copy the binaries to the guest and start `tracelogger -w` yourself
(see `docs/TRACE_PIPELINE.md`).
