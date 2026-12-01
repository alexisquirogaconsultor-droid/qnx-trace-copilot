# qnx-trace-copilot

A host-side tool that reads a **QNX 8.0 kernel trace** (the text output of
`traceprinter`) and explains real-time faults: **priority inversion**,
**missed deadlines**, **mutex / semaphore contention**, and **interrupt
occupancy**, with a concrete fix for each finding.

This is a [QNX Global Hackathon](https://qnx.devpost.com/) project in the
**Developer Tooling & Host Tools** category. It is a Linux host analyzer
plus small QNX target programs that deliberately trigger those faults so
the trace is reproducible on QEMU. No target hardware is required.

The Software Development Platform is **not** bundled here (QNX Everywhere
is a non-commercial license; the SDP is downloaded through QNX Software
Center after a myQNX login). Until that license is in place, the analyzer
is developed and tested against **hand-written synthetic traces** clearly
labeled in `testdata/synthetic/`.

## What works today (no SDP)

```sh
PYTHONPATH=src python3 -m qnx_trace_copilot.cli testdata/synthetic/priority_inversion.trace.txt
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

The CLI reads traceprinter **text**, not the binary `.kev` file.
`traceprinter` itself is part of the SDP and checks a QNX license.

## What happens after SDP 8.0 is installed

1. Build a QNX 8.0 QEMU image with `mkqnximage --type=qemu --arch=x86_64`
   and boot it (`docs/QEMU_SETUP.md`).
2. Cross-compile `target/priority_inversion.c` and `target/missed_deadline.c`
   with `qcc` (`source ~/qnx800/qnxsdp-env.sh && make -C target`).
3. On the guest, as root: `tracelogger -f /tmp/demo.kev -s 5 -w`, run a
   demo, copy the `.kev` out, then
   `traceprinter -f demo.kev -o demo.trace.txt`.
4. Analyze: `python3 -m qnx_trace_copilot.cli demo.trace.txt`.

Details of flags, event fields, and the detectors: `docs/TRACE_PIPELINE.md`.

## Repository layout

```
src/qnx_trace_copilot/   Host analyzer (Python 3.11+, stdlib only)
tests/                   Unit tests against synthetic traces
testdata/synthetic/      Hand-written traces; not captured on QNX
target/                  C programs for QNX (built later with qcc)
docs/                    Pipeline and QEMU setup notes
```

## License

MIT. See `LICENSE`.

## Status

Scaffold and tested analyzer. Real QEMU captures, the Devpost submission,
and a short codelab are still to do. The official video must be under
three minutes and in English.
