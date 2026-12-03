#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run LED discovery against fake class symlinks and DT nodes; retain fixtures."""
import pathlib
import subprocess
import sys
import tempfile
binary = pathlib.Path(sys.argv[1]).resolve()
root = pathlib.Path(tempfile.mkdtemp(prefix="identify-led-"))
print("LED fixtures retained:", root, flush=True)
for mode in ("label", "of_node", "missing", "decoy"):
    for trigger in ("none", "timer", "heartbeat"):
        fixture = root / (mode + "-" + trigger)
        leds = fixture / "sys/class/leds"
        dt = fixture / "sys/firmware/devicetree/base/leds/led-3"
        dt.mkdir(parents=True)
        leds.mkdir(parents=True)
        for name in ("green:disk-activity", "green:heartbeat", "green:indicator", "green:indicator_1", "mmc1::"):
            (leds / name).mkdir()
        selected = "kl:identify" if mode == "label" else "green:indicator"
        device = fixture / "sys/devices/platform/leds/leds" / selected
        device.mkdir(parents=True)
        if mode == "label":
            (leds / selected).symlink_to(device)
        else:
            # Keep the existing directory; a real of_node resolves to the same DT node.
            device = leds / selected
        if mode == "of_node":
            (device / "of_node").symlink_to(dt)
        elif mode == "decoy":
            wrong = fixture / "elsewhere/leds/led-3"
            wrong.mkdir(parents=True)
            (device / "of_node").symlink_to(wrong)
        for key, value in {"trigger": "[" + trigger + "]", "brightness": "1",
                           "delay_on": "333", "delay_off": "777", "invert": "1"}.items():
            (device / key).write_text(value)
        subprocess.run([str(binary), str(fixture), selected if mode in ("label", "of_node") else "missing", trigger], check=True)
