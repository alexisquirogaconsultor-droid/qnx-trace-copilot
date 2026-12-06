from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from qnx_trace_copilot.runloop import resolve_demo
from qnx_trace_copilot.qemu_target import TargetError, _ssh_opts


class DemoPathSecurityTests(unittest.TestCase):
    def test_option_looking_demo_name_is_resolved_to_absolute_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "@demo.c"
            source.write_text("int main(void) { return 0; }\n", encoding="utf-8")
            resolved = resolve_demo(str(source))
            self.assertTrue(resolved.is_absolute())
            self.assertTrue(resolved.is_file())
            self.assertEqual(resolved, source.resolve())

    def test_missing_demo_is_rejected(self) -> None:
        with self.assertRaises(TargetError):
            resolve_demo("-missing-demo.c")

    def test_ssh_requires_pinned_host_key(self) -> None:
        opts = _ssh_opts(Path("/tmp/test-key"), Path("/tmp/test-known-hosts"), 2222)
        self.assertIn("StrictHostKeyChecking=yes", opts)
        self.assertNotIn("StrictHostKeyChecking=accept-new", opts)

