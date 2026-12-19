#!/usr/bin/env python3
# Descriptor negative tests: ensure malformed records fail the checker.
# Usage: python3 mutations.py BASELINE_JSON
# Reads a valid baseline; prints each rejected mutation, fails on acceptance.
# No device access or privileges required.

import importlib.util
import json
from pathlib import Path
import sys
spec = importlib.util.spec_from_file_location("checker", Path(__file__).with_name("check-descriptors.py"))
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)
baseline = json.loads(Path(sys.argv[1]).read_text())
checker.check(baseline)
for name, field, index, value in [
    ("missing BOS", "bos_hex", 4, 0),
    ("bad UUID", "bos_hex", 9, 0),
    ("wrong total", "ms_os_20_hex", 8, 45),
    ("configuration value", "ms_os_20_hex", 14, 1),
    ("claims audio", "ms_os_20_hex", 22, 0),
    ("wrong ID", "ms_os_20_hex", 30, 88),
    ("nonempty sub-ID", "ms_os_20_hex", 38, 1),
    ("wrong vendor", "setup_hex", 1, 1),
    ("OS 1.0 request", "setup_hex", 4, 4),
]:
    mutated = dict(baseline)
    descriptor_bytes = bytearray.fromhex(mutated[field])
    descriptor_bytes[index] = value
    mutated[field] = descriptor_bytes.hex()
    try:
        checker.check(mutated)
    except ValueError as e:
        print("KILLED", name, ":", e)
    else:
        raise AssertionError(name)
