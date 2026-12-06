from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from qnx_trace_copilot.evidence_pack import (
    _atomic_write_text,
    _prepare_output_dir,
    _safe_regular,
)


class EvidencePackSecurityTests(unittest.TestCase):
    def test_symlinked_input_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "run"
            root.mkdir()
            outside = Path(tmp) / "outside.txt"
            outside.write_text("outside\n", encoding="utf-8")
            link = root / "before.traceprinter.txt"
            try:
                link.symlink_to(outside)
            except (OSError, NotImplementedError):
                self.skipTest("symlink creation is unavailable")
            with self.assertRaises(ValueError):
                _safe_regular(link, root.resolve())

    def test_output_directory_symlink_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "target"
            target.mkdir()
            link = base / "output"
            try:
                link.symlink_to(target, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest("symlink creation is unavailable")
            with self.assertRaises(ValueError):
                _prepare_output_dir(link)

    def test_atomic_write_replaces_leaf_link_without_following_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            target = base / "outside.txt"
            target.write_text("keep\n", encoding="utf-8")
            link = base / "evidence-pack.json"
            try:
                link.symlink_to(target)
            except (OSError, NotImplementedError):
                self.skipTest("symlink creation is unavailable")
            _atomic_write_text(link, "safe\n")
            self.assertEqual(target.read_text(encoding="utf-8"), "keep\n")
            self.assertEqual(link.read_text(encoding="utf-8"), "safe\n")


if __name__ == "__main__":
    unittest.main()
