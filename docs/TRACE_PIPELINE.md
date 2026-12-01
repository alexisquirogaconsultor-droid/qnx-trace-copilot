# QNX 8.0 kernel trace pipeline

`qtc run` automates the same pipeline you can run by hand.

## Capture (on the QNX target)

```bash
tracelogger -f /data/home/root/run.kev -s 8 -w &
sleep 1
./demo
wait
```

- `-w` wide mode is required: `THREAD` events then carry `priority`.
- `-s` is the duration in seconds (guest time).
- `-f` writes a `.kev` kernel event file.

User-defined marks use `trace_logf()` from `<sys/trace.h>` (codes in
`_NTO_TRACE_USERFIRST` .. `_NTO_TRACE_USERLAST`). `traceprinter` prints
them as official `USREVENT` lines, for example:

```text
t:0x... CPU:00 USREVENT :EVENT:1 STR:"DEADLINE_MISS pid:1310742 tid:1 overdue_ns:9232655 job:16"
```

`target/missed_deadline.c` emits `DEADLINE_START`, `DEADLINE_DONE`, and
`DEADLINE_MISS` both on stderr and via `trace_logf()`, so deadline
detection is on real trace data, not on the program log.

## Decode (on the host)

```bash
source ~/qnx800/qnxsdp-env.sh
traceprinter -f run.kev > run.traceprinter.txt
```

The copilot parser reads **traceprinter text**, not the binary `.kev`.
It accepts the official `USREVENT:EVENT:N STR:"..."` form and the
synthetic `USER :DEADLINE_*` form used in unit tests.

Timestamps are reconstructed from `t:0x...` plus `CONTROL :TIME` MSB
and converted with `TRACE_CYCLES_PER_SEC` from the header.

## Analyze (on the host)

```bash
qtc analyze run.traceprinter.txt
# or the closed loop, which also fixes and recaptures:
qtc run ./demo
```

### Detectors

- **priority_inversion** — a high-priority thread *enters* `THSEM` or
  `THMUTEX`, and a mid-priority thread runs *while the low-priority
  holder is runnable* (`THREADY` / `THRUNNING`). Mid running only while
  Low is asleep holding the lock is a legitimate remaining hold, not
  inversion (the 401.660 ms after-fix window on the inversion demo).
  Intra-process only; kernel helper priority 254 is ignored.
- **deadline_miss** — `DEADLINE_MISS` user events, or a later
  `DEADLINE_START` / `DEADLINE_DONE` past the declared `period_ns`.
- **mutex_contention** — `THMUTEX` / `THSEM` waits longer than the
  threshold. `qtc run` scopes this to the demo pid (discovered from
  `PROCCREATE_NAME`) and defaults the threshold to 1000 µs.
- **interrupt_latency** — module name for historical reasons; it measures **interrupt occupancy** above a threshold, not interrupt-entry latency.

Fixes are applied to a **copy** of the demo source:

- Semaphore inversion → `#define QTC_FIX_PRIO_INHERIT_MUTEX 1`
  (`pthread_mutexattr_setprotocol(..., PTHREAD_PRIO_INHERIT)`).
  On QNX, mutexes inherit priority by default; semaphores do not.
- Deadline overrun from `HEAVY_MS > PERIOD_MS` →
  `#define QTC_FIX_FIT_PERIOD 1` (shorten the work). Raising priority
  cannot fix a job that is larger than its period.
