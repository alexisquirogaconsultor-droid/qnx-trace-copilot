# qnx-trace-copilot

A host-side copilot for QNX 8.0 kernel traces. It boots (or reuses) a QNX
SDP 8.0 guest in QEMU, captures a real `tracelogger -w` `.kev`, decodes it
with QNX `traceprinter`, and diagnoses real-time faults: **priority
inversion**, **missed deadlines**, **mutex/semaphore contention**,
**interrupt occupancy**, and — specific to the QNX microkernel — **message-
passing faults**: MsgSend/MsgReceive/MsgReply **deadlock cycles**,
**priority inversion through messages**, **slow resource managers** that
queue high-priority clients, and **pulses refused by an exhausted pulse
pool** (see [Microkernel IPC detectors](#microkernel-ipc-detectors-qnx-specific)).

The standout is a closed **detect → fix → prove** loop. One command
proposes a concrete source fix for each finding, applies it to a *copy* of
the demo, rebuilds with `qcc`, re-runs on the same guest, captures a new
`.kev`, and writes a before/after report with **real numbers** from guest
cycle timestamps.

```bash
# after `source ~/qnx800/qnxsdp-env.sh` and a one-time QEMU image (see docs/QEMU_SETUP.md)
pip install -e .
qtc run ./priority_inversion
qtc run ./missed_deadline
qtc run ./ipc_deadlock          # MsgSend cycle between two servers
qtc run ./ipc_prio_inversion    # _NTO_CHF_FIXED_PRIORITY channel starves a prio-40 client
qtc run ./slow_resmgr           # single-threaded resource manager queues a prio-30 client
qtc run ./pulse_drop            # private pulse pool refuses MsgSendPulse() (EAGAIN)
# reports: testdata/real/runs/<demo>/{timeline.html,SUMMARY.md,before,after,fixed}

# Build a reviewer-ready, hashed evidence pack from an existing run. Supply
# the before/after demo PIDs to exclude unrelated system processes:
qtc evidence-pack testdata/real/runs/priority_inversion \
  --pid 888854 --pid 1081366 \
  --output outputs/demo-evidence-targeted
# outputs: evidence-pack.json and evidence-pack.md
```

On Windows, the same flow is wrapped by `scripts/build-evidence-pack.ps1`:

```powershell
.\scripts\build-evidence-pack.ps1 .\testdata\real\runs\priority_inversion `
  -Output .\outputs\demo-evidence-targeted `
  -TargetPid 888854,1081366
```

`timeline.html` is self-contained (per-thread SVG lanes, the inversion or
miss window highlighted, evidence line numbers in the `traceprinter` text).

![Before/after timeline for priority inversion on a real QNX 8.0 trace](docs/img/timeline-priority-inversion.png)

`SUMMARY.md` is the same story in Markdown. Explanations are rule-based by
default. An optional local Ollama model may add a paragraph *if it is
already installed*; the tool never calls a paid API and never blocks on
LLM output. This box has no Ollama, so the shipped reports are rule-based.

## QNX version, target, toolchain

| | |
|---|---|
| **QNX** | QNX Software Development Platform (SDP) **8.0** — baseline `com.qnx.qnx800`, patch **8.0.6** (installed with QNX Software Center 2.0.4, QNX Everywhere non-commercial license). Guest reports `release=8.0.0` in the trace header. |
| **Target** | `mkqnximage --type=qemu --arch=x86_64` image (QSTI `com.qnx.qnx800.quickstart.qemu`) run under **QEMU TCG** with `-cpu max,vendor=GenuineIntel` (1 vCPU, 2 GB RAM, user-mode networking, SSH on host port 2222). KVM is not used; see `docs/QEMU_SETUP.md`. |
| **Toolchain** | `qcc` **12.2.0**, target `gcc_ntox86_64` (`qcc -V` default). Guest tools: `tracelogger -w` (wide mode). Host tool: `traceprinter`. |
| **Host** | Debian 13 x86_64, `qemu-system-x86_64` 10.0.13, Python 3.11+ (stdlib only). |


## QNX-specific technologies (for reviewers)

The QNX Global Hackathon bonus *Best Use of QNX-specific Technologies* asks for
creative, impactful, or sophisticated use of unique QNX capabilities, “including
but not limited to native message passing, resource managers, microkernel
architecture, startup and boot customization, real-time services, and security
policies.” This project does **not** claim startup/boot customization or
security policies. Where each claim lives:

| Official capability | What this project does | Where to verify |
| --- | --- | --- |
| Real-time services | Wide-mode `tracelogger` + `traceprinter`; `SCHED_RR` and thread priorities; `PTHREAD_PRIO_INHERIT` vs semaphores that do not inherit; deadline `USREVENT`s via `trace_logf()` | `qemu_target.py`, `target/priority_inversion.c`, `target/missed_deadline.c`, `testdata/real/runs/` |
| Microkernel architecture | Analysis of a real Neutrino kernel trace (`.kev`), including the blocking states the kernel emits (`THSEM`, `THMUTEX`, `THSEND`, `THREPLY`, `THRECEIVE`, …) | `testdata/real/runs/*/*.kev`, `parser.py`, `detectors/ipc.py`, `timeline.html` |
| Native message passing | Detectors for `MsgSend` / `MsgReceive` / `MsgReply` deadlock cycles and priority inversion through messages (`_NTO_CHF_FIXED_PRIORITY`). Committed capture: deadlock cycle **1500.421 ms** → 0 findings, worst client `MsgSend()` **3.823 ms**; inversion **1605.329 ms** → **191.356 ms** (delta **1413.973 ms**), inversion finding gone | `detectors/ipc.py`, `target/ipc_deadlock.c`, `target/ipc_prio_inversion.c`, `testdata/real/runs/ipc_deadlock/`, `testdata/real/runs/ipc_prio_inversion/` |
| Resource managers | `ipc_send_blocked` on a single-threaded `resmgr_attach()` path; fix adds receive threads and `iofunc_attr_unlock()` around slow work. Committed capture: worst **197.205 ms** (mean 174.060 ms) → **no** finding, worst **1.116 ms** (mean 0.876 ms) | `target/slow_resmgr.c`, `testdata/real/runs/slow_resmgr/`, probe `testdata/real/probes/slow_resmgr_threads_without_attr_unlock.log` |
| Pulses | `pulse_dropped` on `MsgSendPulse()` `EAGAIN` when a private pulse pool runs dry. Committed capture: **96 of 129** pulses refused, 33 received, peak backlog **32** / max queued 8 → pool sized to **64**: **0 refused**, 129/129 received | `target/pulse_drop.c`, `testdata/real/runs/pulse_drop/` |

## Build and run, step by step

```bash
# 0. QNX SDP 8.0 installed (QNX Everywhere / QDL non-commercial) in ~/qnx800
source ~/qnx800/qnxsdp-env.sh
qcc -V            # 12.2.0,gcc_ntox86_64 must be the default

# 1. One-time: build the QEMU image (details in docs/QEMU_SETUP.md)
mkdir -p ~/qnx-target && cd ~/qnx-target
mkqnximage --type=qemu --arch=x86_64 --cpu=2 --ram=2G \
  --ssh-ident ~/.ssh/id_ed25519.pub --sshd-pregen=yes
# (mkqnximage builds output/ifs.bin and disk-qemu.vmdk)
cd -

# 2. Install the tool (no third-party dependencies)
python3 -m venv .venv && . .venv/bin/activate
pip install -e .

# 3. (optional) build the QNX demos by hand with qcc; `qtc run` also builds them itself.
#    The Makefile refuses to use host gcc.
make -C target

# 4. Detect -> fix -> prove, live on the QNX guest (SSH key: ~/.ssh/id_ed25519, or set QTC_SSH_KEY)
qtc run ./priority_inversion     # ~30 s: boots/reuses the guest, 2 captures
qtc run ./missed_deadline        # ~15 s
qtc run ./ipc_deadlock
qtc run ./ipc_prio_inversion
qtc run ./slow_resmgr
qtc run ./pulse_drop
# open <out>/timeline.html and <out>/SUMMARY.md  (default out: testdata/real/runs/<demo>)
```

Unit tests (35, no QNX needed): `PYTHONPATH=src python3 -m unittest discover -s tests -v`.
Stop the guest: `kill "$(cat ~/qnx-target/output/qemu.pid)"`.

## Real before / after (not invented)

Captured on QNX 8.0.0 in QEMU TCG (`-cpu max,vendor=GenuineIntel`),
`TRACE_CYCLES_PER_SEC=2394432116`. Guest `TRACE_DATE` is UTC; Europe/Madrid
is UTC+1 on these dates.

### Priority inversion — `testdata/real/runs/priority_inversion/`

Guest traces: 20:24:38 and 20:24:49 Europe/Madrid (1 Dec 2026).

| | High (tid 3, prio 40) blocked | Analyzer |
|---|---|---|
| **Before** (POSIX semaphore, no inheritance) | **1532.579 ms** in `THSEM` | `priority_inversion=1`, while Low tid 2 (prio 10) held the path and Mid tid 4 (prio 15) ran in between |
| **After** (`pthread_mutex` + `PTHREAD_PRIO_INHERIT`) | **401.660 ms** in `THMUTEX` | **no** inversion finding. 401.660 ms is the remaining legitimate hold (`HOLD_MS=400`) while Low sleeps with the lock. Mid can run during that sleep; that is not unbounded inversion. |
| **Delta** | **1130.919 ms** shorter | inversion 1 → 0 |

The after demo log also changes order: High gets the lock *before* Mid
finishes burning 1500 ms of CPU — Mid can no longer starve the boosted
holder. The after `timeline.html` may still list the 401.660 ms wait as
`mutex_contention` (it is above the 1000 µs threshold). That is the
expected `HOLD_MS=400` hold, not a failed fix; the `priority_inversion`
finding is gone.

### Missed deadline — `testdata/real/runs/missed_deadline/`

Guest traces: 20:26:17 and 20:26:25 Europe/Madrid (1 Dec 2026). The demo
emits `DEADLINE_START` / `DEADLINE_DONE` / `DEADLINE_MISS` both on stderr
and via `trace_logf()` as `USREVENT` strings, so detection is on real
trace data.

| | Result |
|---|---|
| **Before** (`HEAVY_MS=18` in a 10 ms period) | Analyzer: **4** `deadline_miss` findings; longest job **19.041 ms** vs a **10.000 ms** period. The program log recorded 5 misses (jobs 8, 9, 16, 17, 24). The `.kev` contains `USREVENT DEADLINE_MISS` for jobs 16, 17 and 24; job 8 is inferred from a late `DEADLINE_START`. The job 8/9 `USREVENT` lines are not in this `.kev` (likely a tracelogger drop during the first overrun burst). |
| **After** (`QTC_FIX_FIT_PERIOD`, `HEAVY_MS=4`) | Analyzer: **no findings**. Program log: `misses=0` for all 24 jobs. |

Raising the thread's priority cannot make 18 ms of work fit in 10 ms; the
copilot shortens the work (or you lengthen the period).

![Deadline-miss timeline, before and after the fix](docs/img/timeline-missed-deadline.png)


### Re-run on the same day (also real)

A fresh `qtc run ./priority_inversion` on the same guest (1 Dec 2026, 20:36
Europe/Madrid, `TRACE_CYCLES_PER_SEC=2396499569`) gave **1535.763 ms** before
and **401.756 ms** after (delta 1134.008 ms). Numbers move by a few ms
between runs; the table above is the committed capture under
`testdata/real/runs/`. That re-run also exposed a false positive
(a daemon from another process, `io-sock`, was counted as the "medium"
thread while Low slept holding the lock); the detector now only counts
same-process threads, and the capture is checked in as a regression test
(`testdata/real/regress/`).

## Microkernel IPC detectors (QNX-specific)

QNX is a message-passing microkernel: drivers, filesystems and the network
stack are user-space servers reached through `MsgSend()` → `MsgReceive()` →
`MsgReply()`. The faults that hurt real QNX systems are therefore *IPC*
faults, and they are invisible to a mutex-only analyzer. `detectors/ipc.py`
rebuilds the IPC graph from the kernel trace alone:

- `KER_CALL`/`KER_EXIT` lines carry no pid/tid, so each one is attributed to
  the thread that last went `THRUNNING` on that CPU;
- `CONNECT_ATTACH (pid, chid)` + its `KER_EXIT coid` maps connections to
  channels; `MSG_RECEIVEV chid` tells which threads receive on a channel;
  `CHANNEL_CREATE flags` gives the channel flags;
- `COMM SND_MESSAGE rcvid` (sender) + `COMM REC_MESSAGE rcvid` (server) and
  the `KER_EXIT MSG_RECEIVEV` `_msg_info` (sender pid/tid) link each client to
  the server thread that holds its message;
- `THSEND` (queued, server busy) vs `THREPLY` (server has it) splits every
  wait into *queued* and *being served* time;
- `KER_EXIT MSG_SEND_PULSE ret_val:-1 errno:11` is a pulse the kernel refused.

| Finding | Rule | Fix the copilot applies to the demo copy |
|---|---|---|
| `ipc_deadlock` | cycle in the wait-for graph of SEND/REPLY-blocked threads (DFS; a SEND edge counts only if no receiver on that channel is free); also lists the clients stuck behind it | send hierarchy: lower server notifies upward with `MsgSendPulse()` (`QTC_FIX_SEND_HIERARCHY`) |
| `ipc_priority_inversion` | client blocked in SEND/REPLY while the thread that must run for it — the server, or what the server itself is blocked on (e.g. `devc-pty`) — is runnable *below* the client and a thread between the two priorities runs; reports channel flags | create the channel without `_NTO_CHF_FIXED_PRIORITY` (`QTC_FIX_MSG_PRIO_INHERIT`) |
| `ipc_send_blocked` | client SEND-queued ≥ 20 ms on a busy server; reports whose request the server was busy with, its receive-thread count, and server time lost on mutexes | several receive threads + `iofunc_attr_unlock()` around slow work (`QTC_FIX_RESMGR_POOL`) |
| `pulse_dropped` | refused `MsgSendPulse()` per channel, with the **peak backlog** the receiver would have needed | pool sized from the measured peak: `POOL` = power of two ≥ 2 × peak (`QTC_FIX_PULSE_POOL`) |

Client-side findings are scoped to the demo's pids during `qtc run`
(including a `fork()`ed resource-manager child); cycles are always reported.
On the earlier mutex/deadline captures — full of `devc-pty`, `io-sock` and
`procnto` traffic — the IPC detectors report nothing (regression test).

### Real before / after (not invented)

All four ran through the same `qtc run` loop on QNX 8.0.0 in QEMU TCG
(`TRACE_CYCLES_PER_SEC=2397190010`), 1 Dec 2026, 21:23–21:24 Europe/Madrid
(guest `TRACE_DATE` 20:23–20:24 UTC). Numbers are from the kernel trace;
the demo's own `stderr` log is the cross-check.

| Demo (`testdata/real/runs/…`) | Before | After | Cross-check (demo log) |
|---|---|---|---|
| `ipc_deadlock/` — servers A↔B `MsgSend()` to each other | `ipc_deadlock=1`: tid 2 SEND-blocked on chid 2 → tid 3 SEND-blocked on chid 1 → back; cycle held **1500.421 ms** until the watchdog killed the process; both clients REPLY-blocked, worst **1502.403 ms** | **no** finding, 0 cycles; worst client `MsgSend()` **3.823 ms** | before `IPC_DEADLOCK … client1_done=0 client2_done=0`, exit 3; after rtt 4059 µs / 374 µs |
| `ipc_prio_inversion/` — channel with `_NTO_CHF_FIXED_PRIORITY` | `ipc_priority_inversion=1`: prio-40 client blocked **1605.329 ms** (SEND-queued 1503.770 + REPLY 101.559); server stayed at prio 10 while the prio-15 thread ran 1497.547 ms | **191.356 ms** (queued 89.924 + served 101.432); no inversion. The remaining finding is `ipc_send_blocked`: honest head-of-line time behind Low's in-progress 100 ms request | high `wait_us=1605376` → `191538` |
| `slow_resmgr/` — single-threaded `resmgr_attach()` driver, 200 ms bulk reads | `ipc_send_blocked=1`: prio-30 client SEND-queued behind the prio-10 logger in 10 requests, worst **197.205 ms**, mean 174.060 ms | **no** finding; worst **1.116 ms**, mean 0.876 ms | `worst_us=181164` → `1287` |
| `pulse_drop/` — 4 bursts × 32 pulses into a pool of 8 | `pulse_dropped=1`: **96 of 129** `MsgSendPulse()` refused (`errno 11`, EAGAIN), 33 received, peak backlog **32**, never more than 8 queued | pool sized to **64** from the measured peak: **0 refused**, 129/129 received | `lost=96` → `lost=0` |

Delta of the inversion demo: **1413.973 ms** shorter. The before/after
`.kev`, `traceprinter` text, demo logs, the compiled `fixed/*.fixed.c`,
`SUMMARY.md` and `timeline.html` are in each directory.

![Message-passing priority inversion timeline on a real QNX 8.0 trace](docs/img/timeline-ipc-prio-inversion.png)


### What QNX 8.0 actually does (measured, not assumed)

- **Client-driven priority inheritance through messages is on by default.**
  In every capture the server thread switches to the sender's priority when
  it receives (e.g. prio 12 → 20 in `ipc_deadlock`).
- **A busy server is boosted when a higher-priority client SEND-blocks on
  it**, even while it is still serving a lower-priority request:
  `ipc_prio_inversion/after/after.traceprinter.txt` lines 17173–17174 — the
  prio-40 client goes `THSEND` and the server, mid-way through Low's request,
  is `THRUNNING` at **priority 40** on the next event.
- **`_NTO_CHF_FIXED_PRIORITY` switches both off**: the server stayed at 10 for
  the whole 1.6 s (before trace). `ChannelCreate()` docs: "Receiving threads
  won't change their priorities to those of the sending threads."
- **`_NTO_CHF_PRIVATE` is not a priority flag.** It only makes
  `ConnectAttach()` from other processes fail with `EPERM` (and lets a process
  without `PROCMGR_AID_PUBLIC_CHANNEL` create channels). The demos use it on
  the pulse channel; it does not change scheduling.
- **Inheritance does not remove head-of-line blocking.** Even boosted, a
  single receive thread must finish the request it holds (the 89.924 ms left
  in the fixed inversion demo; the whole `slow_resmgr` case).
- **More resmgr threads alone do not help**: with 3 threads but the iofunc
  attribute still locked around the slow read, the prio-30 client's worst
  read was still **180.321 ms** (`testdata/real/probes/slow_resmgr_threads_without_attr_unlock.log`).
  The resmgr layer locks the attribute around each handler; the fix also
  calls `iofunc_attr_unlock()` around the slow part.
- **Pulses are queued, not overwritten.** Docs: "timer overruns occur only
  for signals". Probe (`testdata/real/probes/pulse_timer_probe.c`, logs
  `timer_pulse_pool{8,64}.log`, traces in `../evidencias/ipc_probes/`): a
  2 ms timer pulse into a pool of **8** while the receiver was busy 40 ms
  (≈20-pulse backlog, 4 times) lost **nothing** — the trace shows 320 timer
  pulses sent and 300 received; the 20 missing are the ones still queued
  when the probe stopped during its final flush (an accounting bug in that
  probe, identical with a pool of 64: `lost=20`). So we do not claim timer
  pulses are dropped on QNX 8.
- **What does lose pulses**: a `ChannelCreatePulsePool()` channel that runs
  dry. With `_NTO_CHO_CUSTOM_EVENT` + `SIGEV_NONE`, `MsgSendPulse()` fails with
  `EAGAIN` (`probes/pulse_pool_sigev_none_msgsendpulse.log`); code that
  ignores the return value silently loses them (the `pulse_drop` demo). With
  a `SIGEV_SEM` custom event, the owner was **SIGKILLed** in our run
  (`probes/pulse_pool_sigev_sem_msgsendpulse.log`, exit 137) — we did not
  pin down why the custom event was not honoured, so the detector only
  relies on the `EAGAIN` path, which is visible in the trace.
- Under QEMU TCG the prio-254 kernel interrupt thread takes a large share
  of the CPU; it is excluded from the "who starved the server" sums.


## Commands

```bash
qtc run ./priority_inversion          # boot/reuse guest, capture, fix, recapture, report
qtc run ./missed_deadline --out DIR
qtc run ./demo --detect-only          # skip the fix/after capture
qtc run ./demo --mutex-threshold-us 1000   # default; scoped to the demo pid
qtc analyze testdata/real/runs/priority_inversion/before/before.traceprinter.txt
qtc analyze TRACE --pid 1234 --mutex-threshold-us 50 --json
# backward compatible:
qnx-trace-copilot testdata/synthetic/priority_inversion.trace.txt
```

Mutex-contention findings are scoped to the target pid by default during
`qtc run`, and ignored below `--mutex-threshold-us` (1000 µs for `qtc run`,
50 µs for `qtc analyze` so the synthetic 200 µs test still fires).

## Repository layout

- `src/qnx_trace_copilot/` — parser, detectors, fixer, QEMU target, HTML/Markdown reports, `qtc` CLI
- `target/` — QNX 8.0 C demos (built with `qcc`; pthreads live in libc, do not link `-lpthread`); `qtc_demo.h` holds shared helpers (priority, busy-wait, `trace_logf()` markers)
- `src/qnx_trace_copilot/detectors/ipc.py` — microkernel IPC model and the four IPC detectors
- `testdata/synthetic/` — checked-in traces, including official `USREVENT` form
- `testdata/real/` — Phase 1 inversion capture (`pi.*`), before/after runs (`runs/`), IPC probes (`probes/`)
- `docs/QEMU_SETUP.md` — TCG is the supported path; KVM probe results
- `docs/TRACE_PIPELINE.md` — tracelogger → `.kev` → traceprinter → analyzer
- `docs/CODELAB.md` — walkthrough of the detect → fix → prove loop on QNX 8.0
- `docs/img/` — timeline screenshots used in this README and the Devpost gallery

## Requirements

- Python 3.11+ (stdlib only)
- QNX SDP 8.0 on the host (`qcc`, `traceprinter`, `mkqnximage`) under a
  QNX Everywhere / QDL non-commercial license
- `qemu-system-x86_64` (Debian 13 ships 10.0.13). TCG with
  `-cpu max,vendor=GenuineIntel` is the supported accelerator on this
  project; see `docs/QEMU_SETUP.md` for the KVM attempts.

35 unit tests (11 for the IPC detectors, run against the real captures): `PYTHONPATH=src python3 -m unittest discover -s tests -v`

License: MIT.
