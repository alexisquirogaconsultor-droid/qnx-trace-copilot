"""Rule-based detector tests. All input traces are synthetic (see testdata/synthetic)."""

from __future__ import annotations

import unittest
from pathlib import Path

from qnx_trace_copilot.detectors import analyze
from qnx_trace_copilot.parser import parse_traceprinter
from qnx_trace_copilot.report import format_report

ROOT = Path(__file__).resolve().parents[1]
SYNTH = ROOT / "testdata" / "synthetic"


def _kinds(path: str) -> list[str]:
    trace = parse_traceprinter(SYNTH / path)
    return [f.kind for f in analyze(trace)]


class PriorityInversionTests(unittest.TestCase):
    def test_classic_three_task_inversion(self) -> None:
        trace = parse_traceprinter(SYNTH / "priority_inversion.trace.txt")
        findings = [f for f in analyze(trace) if f.kind == "priority_inversion"]
        self.assertTrue(findings, "expected a priority inversion finding")
        text = " ".join(f.summary + f.detail for f in findings)
        self.assertIn("priority_inversion", text)
        self.assertIn("tid 1", text)
        # Medium thread should be mentioned in a classic 3-task case
        self.assertTrue(
            any(f.detail.find("medium=(10, 2)") != -1 or "tid 2" in f.summary for f in findings),
            msg=findings,
        )
        self.assertIn("mutexes over semaphores", findings[0].recommendation.lower())

    def test_cross_process_daemon_is_not_the_medium_thread(self) -> None:
        """Real QNX 8.0 capture (1 Dec 2026) of the fixed demo: io-sock (another
        process, prio 21) ran while Low slept holding a PRIO_INHERIT mutex.
        That used to be reported as an inversion; it must not be."""
        real = ROOT / "testdata" / "real" / "regress" / "pi_after_io_sock_noise.traceprinter.txt"
        trace = parse_traceprinter(real)
        self.assertEqual([f for f in analyze(trace) if f.kind == "priority_inversion"], [])

    def test_clean_trace_has_no_inversion(self) -> None:
        self.assertNotIn("priority_inversion", _kinds("clean.trace.txt"))


class DeadlineTests(unittest.TestCase):
    def test_explicit_deadline_miss_and_on_time_job(self) -> None:
        trace = parse_traceprinter(SYNTH / "missed_deadline.trace.txt")
        misses = [f for f in analyze(trace) if f.kind == "deadline_miss"]
        self.assertEqual(len(misses), 1, misses)
        self.assertIn("DEADLINE_MISS", misses[0].detail)
        self.assertIn("missed_deadline", misses[0].summary)
        # First job (0.5 ms < 1 ms period) must not be reported
        self.assertNotIn("on time", misses[0].summary.lower())


class MutexAndIrqTests(unittest.TestCase):
    def test_mutex_wait_above_threshold(self) -> None:
        trace = parse_traceprinter(SYNTH / "mutex_contention.trace.txt")
        findings = [f for f in analyze(trace) if f.kind == "mutex_contention"]
        self.assertEqual(len(findings), 1, findings)
        dur = findings[0].duration_ns(trace)
        self.assertIsNotNone(dur)
        self.assertGreater(dur, 200_000)
        self.assertLess(dur, 210_000)

    def test_short_mutex_wait_is_ignored(self) -> None:
        # clean.trace.txt has a ~1 µs NANOSLEEP, not a mutex
        self.assertNotIn("mutex_contention", _kinds("clean.trace.txt"))

    def test_interrupt_occupancy_above_threshold(self) -> None:
        trace = parse_traceprinter(SYNTH / "interrupt_latency.trace.txt")
        findings = [f for f in analyze(trace) if f.kind == "interrupt_latency"]
        self.assertEqual(len(findings), 1, findings)
        self.assertIn("43", findings[0].summary)
        dur = findings[0].duration_ns(trace)
        self.assertGreater(dur, 200_000)
        self.assertLess(dur, 210_000)

    def test_clean_trace_is_silent(self) -> None:
        trace = parse_traceprinter(SYNTH / "clean.trace.txt")
        findings = analyze(trace)
        self.assertEqual(findings, [])
        report = format_report(trace, findings)
        self.assertIn("SYNTHETIC", report)
        self.assertIn("No findings", report)


if __name__ == "__main__":
    unittest.main()


class UsreventDeadlineTests(unittest.TestCase):
    def test_official_usrevent_deadline_miss(self) -> None:
        trace = parse_traceprinter(SYNTH / "usrevent.trace.txt")
        misses = [f for f in analyze(trace) if f.kind == "deadline_miss"]
        self.assertEqual(len(misses), 1, misses)
        self.assertIn("DEADLINE_MISS", misses[0].detail)


class MutexPidScopeTests(unittest.TestCase):
    def test_pid_filter_drops_other_processes(self) -> None:
        trace = parse_traceprinter(SYNTH / "mutex_contention.trace.txt")
        allf = [f for f in analyze(trace) if f.kind == "mutex_contention"]
        self.assertTrue(allf)
        none = [f for f in analyze(trace, pids={999999}) if f.kind == "mutex_contention"]
        self.assertEqual(none, [])


class HtmlReportTests(unittest.TestCase):
    def test_after_lanes_use_the_after_pid(self) -> None:
        """The fixed binary is a new process; its lanes must not be filtered by the before pid."""
        import tempfile

        from qnx_trace_copilot.html_report import write_html

        trace = parse_traceprinter(SYNTH / "priority_inversion.trace.txt")
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "t.html"
            write_html(out, before=trace, before_findings=[], after=trace, after_findings=[],
                       pids={9999}, after_pids={10})
            text = out.read_text(encoding="utf-8")
        self.assertIn("No THREAD segments", text)  # before: pid filter matches nothing
        self.assertIn("<svg", text)  # after: filtered by after_pids
