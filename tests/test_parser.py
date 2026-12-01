"""Unit tests for the traceprinter text parser. Fixtures are synthetic unless noted."""

from __future__ import annotations

import unittest
from pathlib import Path

from qnx_trace_copilot.parser import parse_traceprinter

ROOT = Path(__file__).resolve().parents[1]
SYNTH = ROOT / "testdata" / "synthetic"


class ParseDocsExcerpt(unittest.TestCase):
    def setUp(self) -> None:
        self.trace = parse_traceprinter(SYNTH / "docs_excerpt.trace.txt")

    def test_header(self) -> None:
        self.assertEqual(self.trace.header["TRACE_CYCLES_PER_SEC"], "400181900")
        self.assertEqual(self.trace.header["TRACE_CPU_NUM"], "4")
        self.assertEqual(self.trace.header["TRACE_MACHINE"], "x86pc")

    def test_control_time_sets_msb(self) -> None:
        first = self.trace.events[0]
        self.assertEqual(first.class_name, "CONTROL")
        self.assertEqual(first.event_name, "TIME")
        self.assertEqual(first.params["msb"], "0x0000000f")
        expected = (0xF << 32) | 0x1310D81C
        self.assertEqual(first.cycles, expected)

    def test_subsequent_events_reuse_msb(self) -> None:
        proc = self.trace.events[1]
        self.assertEqual(proc.class_name, "PROCESS")
        self.assertEqual(proc.event_name, "PROCCREATE_NAME")
        self.assertEqual(proc.params["name"], "./procnto-smp-instr")
        self.assertEqual(proc.pid, 1)
        self.assertEqual(proc.cycles, (0xF << 32) | 0x1310E89D)

    def test_inline_thread_params(self) -> None:
        create = next(e for e in self.trace.events if e.event_name == "THCREATE")
        self.assertEqual(create.pid, 1)
        self.assertEqual(create.tid, 1)
        self.assertEqual(create.cpu, 0)


class ParseSyntheticWide(unittest.TestCase):
    def test_wide_thread_priority_and_synthetic_flag(self) -> None:
        trace = parse_traceprinter(SYNTH / "priority_inversion.trace.txt")
        self.assertTrue(trace.synthetic)
        high_block = next(e for e in trace.events if e.event_name == "THSEM" and e.tid == 1)
        self.assertEqual(high_block.priority, 40)
        self.assertEqual(high_block.params["policy"], "0")
        self.assertEqual(trace.process_name(10), "priority_inversion")
        self.assertEqual(trace.cycles_per_sec, 1_000_000_000)

    def test_user_and_irq_params(self) -> None:
        d = parse_traceprinter(SYNTH / "missed_deadline.trace.txt")
        start = next(e for e in d.events if e.event_name == "DEADLINE_START")
        self.assertEqual(start.class_name, "USER")
        self.assertEqual(start.params["period_ns"], "1000000")
        irq = parse_traceprinter(SYNTH / "interrupt_latency.trace.txt")
        entr = irq.events[1]
        self.assertEqual(entr.class_name, "INT_ENTR")
        self.assertEqual(entr.params["irq"], "0x2b")
        self.assertEqual(entr.params["irq_dec"], "43")
        self.assertEqual(entr.params["inkernel"], "1")


if __name__ == "__main__":
    unittest.main()


class ParseUsrevent(unittest.TestCase):
    def test_official_usrevent_string(self) -> None:
        trace = parse_traceprinter(SYNTH / "usrevent.trace.txt")
        ev = next(e for e in trace.events if e.class_name == "USREVENT")
        self.assertEqual(ev.params.get("EVENT"), "1")
        self.assertIn("DEADLINE_START", ev.params.get("STR", ""))
        self.assertEqual(ev.pid, 20)
        self.assertEqual(ev.tid, 1)
        self.assertEqual(ev.params.get("period_ns"), "1000000")
        self.assertEqual(ev.params.get("user_kind"), "DEADLINE_START")
