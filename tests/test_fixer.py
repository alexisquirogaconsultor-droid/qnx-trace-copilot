"""Fixer writes a copy with the mutex / fit-period preamble."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from qnx_trace_copilot.fixer import apply_plan, propose
from qnx_trace_copilot.model import Finding

ROOT = Path(__file__).resolve().parents[1]


class FixerTests(unittest.TestCase):
    def test_priority_inversion_plan(self) -> None:
        src = ROOT / "target" / "priority_inversion.c"
        finding = Finding(
            kind="priority_inversion",
            severity="high",
            summary="sem wait",
            detail="THSEM",
            start_cycles=0,
            end_cycles=1,
            evidence=(),
            recommendation="mutex",
        )
        with tempfile.TemporaryDirectory() as tmp:
            plans = propose([finding], src, Path(tmp))
            self.assertTrue(plans)
            dest = apply_plan(plans[0])
            text = dest.read_text()
            self.assertIn("QTC_FIX_PRIO_INHERIT_MUTEX 1", text)
            self.assertIn("sem_wait", text)  # original still present under #if

    def test_deadline_plan(self) -> None:
        src = ROOT / "target" / "missed_deadline.c"
        finding = Finding(
            kind="deadline_miss",
            severity="high",
            summary="miss",
            detail="DEADLINE_MISS",
            start_cycles=0,
            end_cycles=1,
            evidence=(),
            recommendation="shorten",
        )
        with tempfile.TemporaryDirectory() as tmp:
            plans = propose([finding], src, Path(tmp))
            self.assertTrue(plans)
            dest = apply_plan(plans[0])
            self.assertIn("QTC_FIX_FIT_PERIOD 1", dest.read_text())
