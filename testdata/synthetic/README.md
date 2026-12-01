# Synthetic traces

**Every file in this directory is SYNTHETIC.** None of them were captured on
a QNX system. They were hand-written to resemble the text format documented
in the QNX SDP 8.0 Utilities Reference (`traceprinter`) so that the host
analyzer can be unit-tested without the SDP or a target.

Do not present these as real measurements. Real `.kev` captures will be added
later, after the QNX 8.0 QEMU image is running, and stored separately (if
they are committed at all, they will not live in this directory).

The first lines of each file are `#` comments that the parser skips. Cycle
counts use `TRACE_CYCLES_PER_SEC:: 1000000000` so that 1 cycle = 1 ns, which
simplifies expected values in tests; a real trace will have a different
frequency, taken from the header.
