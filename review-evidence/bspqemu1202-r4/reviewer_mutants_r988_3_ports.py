#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""R988-3's own mutants whose pattern round 4 rewrote (mutations.py reports them PATTERN_MISSING), on round 4's code.

usage: python3 -I reviewer_mutants_r988_3_ports.py CHECKOUT SCRATCH

OWN-index: its mutation (the last IDENTIFY control) applied to the line that now takes ADP's index.
OWN-cache: round 4's _recorded() already catches (OSError, ValueError), the mutant's text, since ValueError covers
UnicodeDecodeError; its probe, a cache record that is not UTF-8, is run instead and must give a fresh prepare.
"""

import shutil
import subprocess
import sys
from pathlib import Path

checkout, scratch = (Path(a).resolve() for a in sys.argv[1:3])
copy = scratch / "OWN-index-p"
shutil.rmtree(copy, ignore_errors=True)
shutil.copytree(checkout / "tests/virtual", copy, ignore=shutil.ignore_patterns("work", "__pycache__"))
old, new = "            index = self.entity.identify_control_index\n", "            index = identify[-1]\n"
text = (copy / "checks.py").read_text()
assert text.count(old) == 1
(copy / "checks.py").write_text(text.replace(old, new))
result = subprocess.run([sys.executable, "-I", str(copy / "selftest.py")], capture_output=True, text=True, timeout=300)
print(f"OWN-index-p {'KILLED' if result.returncode else 'SURVIVED'} ({result.stderr.strip().splitlines()[-1]}): "
      "always choose the last IDENTIFY control, on the line that takes ADP's index")
shutil.rmtree(copy)

sys.path.insert(0, str(checkout / "tests/virtual"))
sys.dont_write_bytecode = True
import image  # noqa: E402

stamp = scratch / "stamp.json"
stamp.write_bytes(b'{"stamp": "\xff"}')
print(f"OWN-cache probe: _recorded() on a record that is not UTF-8 returns {image._recorded(stamp)!r} "
      "(None: prepare starts again)")
stamp.unlink()
