# Kernel trace pipeline (QNX 8.0)

Public documentation (pages updated 5 November 2026):

- [tracelogger](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.utilities/topic/t/tracelogger.html)
- [traceprinter](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.utilities/topic/t/traceprinter.html)
- [How kernel event tracing works](https://qnx.com/developers/docs/8.0/com.qnx.doc.ide.userguide/topic/kernel_tracing_process.html)
- [Detecting priority inversion](https://qnx.com/developers/docs/8.0/com.qnx.doc.ide.userguide/topic/detecting_priority_inversion.html)
- [Current Trace Events and Data](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.sat/topic/kercall_table.html)
- [Thread class](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.sat/topic/events_Thread_class.html)

## Capture (on the QNX target, as root)

The kernel must be the instrumented `procnto` (QNX documents that they ship
only instrumented versions). `tracelogger` copies kernel buffers into a
`.kev` file (kernel events). Default path: `/dev/shmem/tracebuffer.kev`.

Useful options:

| Option | Meaning |
| --- | --- |
| `-f file` | Output path (`-` streams to stdout; a FIFO is also allowed) |
| `-s N` | Log for N seconds |
| `-n N` | Stop after N buffers (default 32; `-n0` unlimited) |
| `-c` | Continuous (same as `-n0`) |
| `-w` | **Wide** events. Required for priority: THREAD events then carry `pid, tid, priority, policy`. Fast mode (the default) only has `pid, tid`. |
| `-F1` … `-F7` | Drop a class (1 kernel calls, 2 interrupts, 3 process, 4 thread, 6 communication, 7 system). Do not drop thread or interrupt for this tool. |
| `-d1` / `-E` | Daemon mode; the application starts/stops tracing with `TraceEvent(_NTO_TRACE_START/_STOP)` |
| `-r` | Ring buffer; flush on SIGINT or STOP |
| `-b`, `-k` | Buffer counts (each buffer is about 16 KB) |

Example:

```sh
tracelogger -f /tmp/demo.kev -s 5 -w
```

Copy the `.kev` off the target (scp from the QEMU guest, or any file
transfer you already use).

## Decode (on the host, after SDP is installed)

`traceprinter` runs on QNX, Linux, or Windows, but **checks for a valid QNX
license key**. It does not run as a generic open-source tool.

```sh
source ~/qnx800/qnxsdp-env.sh
traceprinter -f demo.kev -o demo.trace.txt
```

Output shape (from the Utilities Reference):

```
t:clk_time CPU:cpu CLASS :EVENT [params]
```

`clk_time` is a CPU-cycle offset, 64-bit, printed as hex, usually only the
low 32 bits except at start or rollover. A `CONTROL :TIME` event carries
`msb` and `lsb(offset)`. The header includes `TRACE_CYCLES_PER_SEC`, which
this analyzer uses to convert cycles to nanoseconds.

PROCESS events often put `pid` / `name` on indented continuation lines.
Interrupt events look like `INT_ENTR:0x2b (43) inkernel:…`.

The System Profiler IDE opens `.kev` graphically; this project does not
depend on it. The SAT also documents `traceparser*()` C APIs, which ship
with the SDP. This repository parses **traceprinter text**, not the binary
`.kev` format. There is no official open-source `.kev` parser; third-party
ones exist, and we do not vend or copy them.

## Analyze (this repository, no SDP required)

```sh
PYTHONPATH=src python3 -m qnx_trace_copilot.cli demo.trace.txt
```

or, once installed, `qnx-trace-copilot demo.trace.txt`.

Detectors (rule-based, not a model):

1. **Priority inversion** — a higher-priority thread is `THSEM` / `THMUTEX`
   / `THSEND` (or `THREADY`) while a lower-priority thread is `THRUNNING`.
   A medium-priority runner between them is the classic three-task case.
2. **Deadline miss** — `USER :DEADLINE_START` / `DEADLINE_DONE` /
   `DEADLINE_MISS` markers (see `target/missed_deadline.c`), or a new
   period that starts after the declared `period_ns`.
3. **Mutex / semaphore contention** — time spent in `THMUTEX` or `THSEM`
   above a configurable threshold (default 50 µs).
4. **Interrupt occupancy** — `INT_ENTR` → `INT_EXIT` on the same CPU and
   IRQ above a configurable threshold (default 100 µs). This is handler
   time on that CPU, not IST wake latency.

Thresholds are flags, not QNX-specified limits.
