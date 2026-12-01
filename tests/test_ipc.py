"""Microkernel IPC detectors, checked against real QNX 8.0 captures.

Every trace here was captured by `qtc run` on QNX SDP 8.0 in QEMU
(testdata/real/runs/<demo>/{before,after}); nothing is synthetic.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from qnx_trace_copilot.detectors import analyze
from qnx_trace_copilot.detectors.ipc import build_model, detect_ipc, ipc_stats
from qnx_trace_copilot.fixer import propose, preamble_pulse_pool
from qnx_trace_copilot.parser import parse_traceprinter
from qnx_trace_copilot.runloop import infer_pids

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "testdata" / "real" / "runs"
_CACHE: dict = {}


def load(demo: str, phase: str):
    key = (demo, phase)
    if key not in _CACHE:
        trace = parse_traceprinter(RUNS / demo / phase / f"{phase}.traceprinter.txt")
        pids = infer_pids(trace, Path(f"{demo}.c"))
        model = build_model(trace)
        _CACHE[key] = (trace, pids, model, detect_ipc(trace, pids=pids, model=model))
    return _CACHE[key]


def kinds(findings) -> list[str]:
    return sorted(f.kind for f in findings)


class IpcDeadlockTests(unittest.TestCase):
    def test_before_has_one_two_thread_cycle(self) -> None:
        trace, pids, model, fs = load("ipc_deadlock", "before")
        dl = [f for f in fs if f.kind == "ipc_deadlock"]
        self.assertEqual(len(dl), 1, fs)
        self.assertEqual(len(model.cycles[0].members), 2)
        self.assertIn("SEND-blocked", dl[0].detail)
        # the watchdog ends the process after 1500 ms; the cycle lasts until then
        self.assertGreater(dl[0].duration_ns(trace) / 1e6, 1000)
        # both clients are reported as stuck behind the cycle
        self.assertEqual(dl[0].detail.count("tid"), 4, dl[0].detail)

    def test_after_has_no_cycle_and_fast_clients(self) -> None:
        trace, pids, model, fs = load("ipc_deadlock", "after")
        self.assertNotIn("ipc_deadlock", kinds(fs))
        st = ipc_stats(trace, pids, model)
        self.assertEqual(st["cycles"], 0)
        self.assertLess(st["top_worst_ms"], 50)


class IpcPriorityInversionTests(unittest.TestCase):
    def test_before_fixed_priority_channel_is_flagged(self) -> None:
        trace, pids, model, fs = load("ipc_prio_inversion", "before")
        inv = [f for f in fs if f.kind == "ipc_priority_inversion"]
        self.assertEqual(len(inv), 1, fs)
        self.assertIn("_NTO_CHF_FIXED_PRIORITY", inv[0].detail)
        self.assertIn("(prio 40)", inv[0].summary)
        self.assertIn("prio [10]", inv[0].summary)
        self.assertGreater(inv[0].duration_ns(trace) / 1e6, 1000)
        # not double-reported as a slow server
        self.assertNotIn("ipc_send_blocked", kinds(fs))

    def test_after_server_is_boosted_by_send_blocked_client(self) -> None:
        """QNX 8.0 behaviour seen in the trace: once the prio-40 client is
        SEND-blocked, the busy server (still on the prio-10 request) runs at 40."""
        trace, pids, model, fs = load("ipc_prio_inversion", "after")
        self.assertNotIn("ipc_priority_inversion", kinds(fs))
        pid = next(iter(pids))
        evs = [e for e in trace.events if e.class_name == "THREAD" and e.pid == pid]
        idx = next(i for i, e in enumerate(evs) if e.event_name == "THSEND" and e.tid == 3)
        nxt = evs[idx + 1]
        self.assertEqual((nxt.tid, nxt.event_name, nxt.priority), (2, "THRUNNING", 40))
        # what is left is honest head-of-line time behind Low's in-progress request
        st = ipc_stats(trace, pids, model)
        self.assertLess(st["top_worst_ms"], 400)


class SlowResmgrTests(unittest.TestCase):
    def test_before_high_client_queued_behind_low(self) -> None:
        trace, pids, model, fs = load("slow_resmgr", "before")
        self.assertEqual(len(pids), 2, "resmgr child and client parent")
        sb = [f for f in fs if f.kind == "ipc_send_blocked"]
        self.assertEqual(len(sb), 1, fs)
        self.assertIn("(prio 30)", sb[0].summary)
        self.assertIn("(prio 10)", sb[0].detail)  # busy with the low-priority logger
        self.assertIn("receive threads on that channel: 1", sb[0].detail)

    def test_after_pool_removes_head_of_line_blocking(self) -> None:
        trace, pids, model, fs = load("slow_resmgr", "after")
        self.assertEqual(kinds(fs), [])
        st = ipc_stats(trace, pids, model)
        self.assertLess(st["top_worst_ms"], 10)


class PulseDropTests(unittest.TestCase):
    def test_before_eagain_drops_and_peak_backlog(self) -> None:
        trace, pids, model, fs = load("pulse_drop", "before")
        pd = [f for f in fs if f.kind == "pulse_dropped"]
        self.assertEqual(len(pd), 1, fs)
        self.assertIn("96 of 129", pd[0].summary)
        self.assertIn("EAGAIN", pd[0].summary)
        self.assertIn("_NTO_CHF_PULSE_POOL", pd[0].detail)
        self.assertIn("peak_demand=32", pd[0].detail)

    def test_after_no_drops(self) -> None:
        trace, pids, model, fs = load("pulse_drop", "after")
        self.assertEqual(kinds(fs), [])
        (p,) = ipc_stats(trace, pids, model)["pulses"].values()
        self.assertEqual((p["failed"], p["received"]), (0, p["attempts"]))


class IpcFixerTests(unittest.TestCase):
    def test_each_finding_maps_to_its_demo_fix(self) -> None:
        cases = {
            "ipc_deadlock": "QTC_FIX_SEND_HIERARCHY",
            "ipc_prio_inversion": "QTC_FIX_MSG_PRIO_INHERIT",
            "slow_resmgr": "QTC_FIX_RESMGR_POOL",
            "pulse_drop": "QTC_FIX_PULSE_POOL",
        }
        for demo, macro in cases.items():
            _, _, _, fs = load(demo, "before")
            with tempfile.TemporaryDirectory() as tmp:
                plans = propose(fs, ROOT / "target" / f"{demo}.c", Path(tmp))
            self.assertTrue(plans, demo)
            self.assertIn(f"#define {macro} 1", plans[0].preamble, demo)

    def test_pulse_pool_is_sized_from_measured_peak(self) -> None:
        self.assertIn("#define POOL 64", preamble_pulse_pool(32))
        self.assertIn("#define POOL 16", preamble_pulse_pool(3))


class IpcNoiseTests(unittest.TestCase):
    def test_old_mutex_demo_gets_no_ipc_findings(self) -> None:
        """The earlier semaphore/mutex captures are full of system IPC
        (devc-pty, io-sock, procnto); none of it may show up as an IPC bug."""
        for phase in ("before", "after"):
            trace = parse_traceprinter(RUNS / "priority_inversion" / phase / f"{phase}.traceprinter.txt")
            pids = infer_pids(trace, Path("priority_inversion.c"))
            fs = [f for f in analyze(trace, pids=pids) if f.kind.startswith(("ipc_", "pulse_"))]
            self.assertEqual(fs, [], phase)


if __name__ == "__main__":
    unittest.main()
