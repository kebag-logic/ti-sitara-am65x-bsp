#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
import subprocess
import unittest
from unittest import mock
import process_exit
class Child:
    pid=12345
    def __init__(self, death): self.elapsed=0;self.death=death;self.reaped=False
    def wait(self,timeout):
        if self.death is not None and self.elapsed+timeout>=self.death:
            self.elapsed=self.death;self.reaped=True;return 0
        self.elapsed+=timeout
        raise subprocess.TimeoutExpired("owned fixture",timeout)
class ExitTests(unittest.TestCase):
    def test_kernel_delayed_graceful_exit_keeps_real_status(self):
        p=Child(28)
        with mock.patch.object(process_exit,"kernel_waiters",return_value=[p.pid]):
            self.assertEqual(process_exit.wait_exit(p,3),0)
        self.assertTrue(p.reaped)
    def test_still_alive_is_failure(self):
        p=Child(None)
        with mock.patch.object(process_exit,"kernel_waiters",return_value=[p.pid]):
            with self.assertRaises(subprocess.TimeoutExpired):process_exit.wait_exit(p,3)
        self.assertFalse(p.reaped);self.assertEqual(p.elapsed,63)
    def test_user_hang_keeps_original_deadline(self):
        p=Child(None)
        with mock.patch.object(process_exit,"kernel_waiters",return_value=[]):
            with self.assertRaises(subprocess.TimeoutExpired):process_exit.wait_exit(p,3)
        self.assertEqual(p.elapsed,3)
if __name__=="__main__":unittest.main()
