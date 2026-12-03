#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise the BSP init path selection without starting any service."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

class Init(unittest.TestCase):
    def path(self, model, override=None):
        root=Path(tempfile.mkdtemp(prefix="journal-init-",dir=os.environ.get("JOURNAL_TEST_DIR")))
        conf=root/"entity.conf"; conf.write_text("entity_model_id="+model+"\n")
        env=dict(os.environ, AVB_ENV=str(root/"absent.env"), AVB_ENTITY_CONF=str(conf), AVB_JOURNAL=override or "")
        script=Path(__file__).resolve().parents[1]/"scripts/milan-bridge.sh"
        return subprocess.check_output(["sh",str(script),"journal-path"],env=env,text=True).strip()
    def test_canonical_current_model(self):
        self.assertEqual(self.path("0x000123456789ab"),"/var/lib/milan/journal-123456789AB.bin")
    def test_stale_model_override_keeps_directory(self):
        self.assertEqual(self.path("0x0123456789AB","/var/lib/milan/journal-123456789AA.bin"),"/var/lib/milan/journal-123456789AB.bin")
    def test_relative_override(self):
        self.assertEqual(self.path("0x0123456789AB","journal-00123456789aa.bin"),"journal-123456789AB.bin")
    def test_explicit_custom_and_volatile(self):
        for path in ("none","/var/lib/milan/custom.bin"):
            self.assertEqual(self.path("0x0123456789AB",path),path)
if __name__=="__main__": unittest.main()
