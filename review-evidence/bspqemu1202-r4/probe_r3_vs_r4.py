#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run each reviewer probe of round 3 through two trees of tests/virtual/ and record the behaviour.

usage: python3 -I probe_r3_vs_r4.py OLD_TREE NEW_TREE SCRATCH

OLD_TREE and NEW_TREE are exports of tests/virtual/ (round 3 and round 4). The probes and the board-shaped fixtures
come from NEW_TREE's selftest.py. Each probe is a fixture with one construct added; NEW_TREE's profile is given a
pin list holding the unmodified fixtures, so a probe is an unlisted version. For each tree the row records the
profile's exit status, whether the probed script changed, and whether a marker file appeared on the host.
"""

import shutil
import subprocess
import sys
from pathlib import Path

old, new, scratch = (Path(a).resolve() for a in sys.argv[1:4])
sys.path.insert(0, str(new))
sys.dont_write_bytecode = True
import selftest as st  # noqa: E402

DISPATCH = 'case "${1:-status}" in\n'
# Locally administered addresses for eth0 and usb0, built here so that no address is written out.
NIC_MACS = [":".join(["02"] + ["00"] * 4 + [last]) for last in ("01", "02")]


def run(tree: Path, name: str, text: str, pins: str) -> tuple[int, bool, bool]:
    """The profile of TREE on a root holding the three fixtures, NAME replaced by TEXT."""
    work = scratch / "run"
    shutil.rmtree(work, ignore_errors=True)
    tools, root = work / "tools", work / "root"
    tools.mkdir(parents=True)
    for script in tree.glob("*.sh"):
        shutil.copy2(script, tools)
    (tools / "profile-pins.txt").write_text(pins)
    for sub in ("etc/init.d", "etc/network", "etc/avb", "usr/sbin"):
        (root / sub).mkdir(parents=True)
    (root / "etc/inittab").write_text(st.BUSYBOX_INITTAB)
    (root / "etc/avb/avb.env").write_text("AVB_INTERFACE=eth0\n")
    for script, board in st.Profile.BOARD.items():
        (root / "usr/sbin" / script).write_text(text if script == name else board)
    marker = scratch / "ran-on-the-host"
    marker.unlink(missing_ok=True)
    result = subprocess.run(["sh", str(tools / "guest-profile.sh"), str(root), *NIC_MACS],
                            capture_output=True, text=True, timeout=120)
    return result.returncode, (root / "usr/sbin" / name).read_text() != text, marker.exists()


def main() -> None:
    scratch.mkdir(parents=True, exist_ok=True)
    marker = scratch / "ran-on-the-host"
    pins = "".join(st.pin_line(name, text) for name, text in st.Profile.BOARD.items())
    print("script | probe | where | round 3: exit, changed, host ran | round 4: exit, changed, host ran")
    counts = {"r3 accepted": 0, "r3 host ran": 0, "r4 accepted": 0, "r4 host ran": 0, "rows": 0}
    for name, board in st.Profile.BOARD.items():
        for what, added in st.VERSION_PROBES:
            added = added.replace("{marker}", str(marker))
            for where, text in (("before the dispatch", board.replace(DISPATCH, added + DISPATCH, 1)),
                                ("after the first closing brace", board.replace("\n}\n", "\n}; " + added, 1)),
                                ("on start()'s first line",
                                 board.replace("start() {\n", added[:-1] + "; start() {\n", 1))):
                r3 = run(old, name, text, pins)
                r4 = run(new, name, text, pins)
                counts["rows"] += 1
                counts["r3 accepted"] += r3[0] == 0
                counts["r3 host ran"] += r3[2]
                counts["r4 accepted"] += r4[0] == 0
                counts["r4 host ran"] += r4[2]
                print(f"{name} | {what} | {where} | {r3[0]}, {r3[1]}, {r3[2]} | {r4[0]}, {r4[1]}, {r4[2]}")
    print("summary:", ", ".join(f"{k} {v}" for k, v in counts.items()))


main()
