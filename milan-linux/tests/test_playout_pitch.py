#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise busy shared-memory snapshots without changing the feedback window."""
import contextlib
import io
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

class Sampling(unittest.TestCase):
    def run_window(self, missing):
        now = [0.0]
        reads = [0]
        def read(*args, **kwargs):
            reads[0] += 1
            return "" if missing(reads[0]) else "playout_pitch=999920\n"
        def sleep(seconds):
            now[0] += seconds
        output, diagnostic = io.StringIO(), io.StringIO()
        with patch("sys.argv", ["playout-pitch.py", "milan-dp", "dp", "media", "1"]), \
             patch("time.monotonic", side_effect=lambda: now[0]), patch("time.sleep", side_effect=sleep), \
             patch("subprocess.check_output", side_effect=read), \
             contextlib.redirect_stdout(output), contextlib.redirect_stderr(diagnostic):
            runpy.run_path(str(Path(__file__).with_name("playout-pitch.py")), run_name="__main__")
        self.assertAlmostEqual(now[0], 1.0)
        self.assertEqual(output.getvalue().strip(), "999920")
        return diagnostic.getvalue()

    def test_one_busy_snapshot(self):
        self.assertIn("missing 1", self.run_window(lambda n: n == 4))

    def test_first_snapshot_busy(self):
        self.assertIn("missing 1", self.run_window(lambda n: n == 1))

    def test_no_media(self):
        with self.assertRaisesRegex(AssertionError, "no feedback"):
            self.run_window(lambda n: True)

    def test_long_read_gap_is_not_forgiven(self):
        with self.assertRaisesRegex(AssertionError, "gap exceeding"):
            self.run_window(lambda n: 4 <= n <= 10)

if __name__ == "__main__":
    unittest.main()
