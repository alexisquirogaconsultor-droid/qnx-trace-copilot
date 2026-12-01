# Real QNX 8.0 traces (not synthetic)

These files were captured on 1 December 2026 from a QNX Software Development
Platform 8.0 guest (`QNX noname 8.0.0 2026/10/30-09:10:05EDT x86pc x86_64`)
booted under QEMU on this Linux host. They are **not** hand-written fixtures.

## Capture

- Image: `mkqnximage --type=qemu --arch=x86_64 --cpu=2 --ram=2G` at
  `~/qnx-target`, plus the two demo binaries copied in over SSH.
- The guest was run with TCG (`-cpu max,vendor=GenuineIntel`, 1 vCPU, 2 GiB).
  On this host, QEMU 10.0.13 with KVM (`--enable-kvm --cpu host`) started the
  vCPU thread and then died with SIGSEGV, so KVM was not used for the capture.
- Command on the guest, as root, while `./priority_inversion` ran:

      tracelogger -f /data/home/root/pi.kev -s 8 -w

- Host conversion (licensed SDP tools):

      traceprinter -f testdata/real/pi.kev -o testdata/real/pi.traceprinter.txt

Header values from that file (not invented):

- `TRACE_DATE`: Tue Dec  1 19:10:23 2026 (guest clock, UTC)
- `TRACE_CYCLES_PER_SEC`: 2395738864
- `TRACE_CPU_NUM`: 1
- `TRACE_SYS_RELEASE`: 8.0.0
- `TRACE_TRACELOGGER_ARGS`: tracelogger -f /data/home/root/pi.kev -s 8 -w

`pi.log` is the stdout/stderr of the demo (Low=10, Mid=15, High=40, semaphore).

## Analyzer result (do not treat as a fixture to edit)

After parsing this real `traceprinter` text, `qnx-trace-copilot` reports one
priority-inversion finding (numbers taken from the trace, not rounded up):

- Start: 1051.285 ms from the first kernel event
- Duration: 1542.546 ms
- `./priority_inversion` tid 3 (prio 40) was `THSEM` while tid 2 (prio 10)
  held the CPU path and tid 4 (prio 15) ran in between
- pid 847894, resolved when tid 3 ran again
- Evidence lines in `pi.traceprinter.txt`: 27631, 27632, 31352, 31490

The same interval is also reported as semaphore contention: tid 3, prio 40,
waited 1542.546 ms in `THSEM` (evidence lines 27631, 38707).
