# QNX target demo programs

These C programs are meant to be **cross-compiled with `qcc` from QNX SDP 8.0**
and run on a QNX 8.0 target (QEMU is enough). They deliberately cause the
faults that the host analyzer looks for, then you capture a kernel trace with
`tracelogger` and decode it with `traceprinter` on the host.

They are **not built yet**. The SDP is not installed on this machine. Do not
try to compile them with host `gcc` and expect a QNX binary; the Makefile
only invokes `qcc` when `QNX_HOST` is set (after `source ~/qnx800/qnxsdp-env.sh`).

## Programs

- `priority_inversion.c` — three threads, a **semaphore** (which does not
  inherit priority on QNX) and a CPU-burning medium-priority thread. This
  follows the scenario in the QNX IDE guide "Detecting priority inversion".
- `missed_deadline.c` — a periodic thread that sometimes does more work than
  its period. It logs USER-style markers to stdout (and, once the SDP is
  available, will call `TraceEvent()` for `USER :DEADLINE_*` if that hook
  compiles cleanly).

## Capture recipe (after the QEMU target is up)

```sh
# as root on the QNX target, wide mode so THREAD events include priority
tracelogger -f /tmp/demo.kev -s 5 -w &
# run the demo, then wait for tracelogger to finish (or SIGINT if using -c)
# copy /tmp/demo.kev to the host, then:
traceprinter -f demo.kev -o demo.trace.txt
python3 -m qnx_trace_copilot demo.trace.txt
```

`tracelogger` must run as root on an instrumented `procnto` (QNX ships
instrumented kernels). Prefer `-w`.
