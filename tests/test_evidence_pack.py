from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from qnx_trace_copilot.evidence_pack import build_pack, markdown, write_pack


ROOT = Path(__file__).resolve().parents[1]
SYNTH = ROOT / "testdata" / "synthetic"


class EvidencePackTests(unittest.TestCase):
    def test_build_pack_preserves_hashes_and_limits(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp)
            (run / "before").mkdir()
            (run / "after").mkdir()
            (run / "before" / "before.traceprinter.txt").write_bytes(
                (SYNTH / "priority_inversion.trace.txt").read_bytes()
            )
            (run / "after" / "after.traceprinter.txt").write_bytes(
                (SYNTH / "priority_inversion.trace.txt").read_bytes()
            )
            pack = build_pack(run, pids={7})
            self.assertEqual(pack["schema"], "qtc-evidence-pack/v1")
            self.assertEqual(pack["scope"]["pids"], [7])
            self.assertEqual(len(pack["before"]), 1)
            self.assertEqual(len(pack["after"]), 1)
            self.assertEqual(len(pack["before"][0]["sha256"]), 64)
            self.assertIn("not a certification", " ".join(pack["limitations"]))
            self.assertIn("SHA-256", markdown(pack))

    def test_write_pack_creates_both_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "run"
            out = Path(tmp) / "out"
            (run / "before").mkdir(parents=True)
            (run / "before" / "before.traceprinter.txt").write_bytes(
                (SYNTH / "missed_deadline.trace.txt").read_bytes()
            )
            json_path, md_path = write_pack(run, out)
            self.assertTrue(json_path.exists())
            self.assertTrue(md_path.exists())
            self.assertIn("QNX Evidence Pack", md_path.read_text(encoding="utf-8"))
