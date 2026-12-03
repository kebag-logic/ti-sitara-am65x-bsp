#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Unprivileged host regression for acceptance checks; no device access.
# Usage: python3 test_verifiers.py --output NEW_DIRECTORY
# Inputs are synthetic snapshots and frames. Retains regression receipts.
# Checks counter failures, frozen traffic, inventory and unsolicited notices.

"""Unprivileged host regression for acceptance checks; no device access. Keeps its receipts."""
import argparse
import contextlib
import io
from pathlib import Path
import subprocess
import types
import host_check


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    script = Path(__file__).with_name("verify-board.sh")
    before = dict(n_talkers=1, n_listeners=1)
    for prefix in ("talker", "listener", "crf", "crftx", "playout"):
        for name in ("active", "locked", "underruns", "late", "seq_mismatch", "xsk_drops"):
            before[f"{prefix}_{name}"] = int(name in ("active", "locked"))
    for key in ("talker_frames_tx", "listener_frames_rx", "crf_pdus", "crftx_pdus", "playout_frames"):
        before[key] = 100
    after = {key: value + 100 if "frames" in key or "pdus" in key else value for key, value in before.items()}
    scenarios = [("clean", None, None, 0), ("sequence-error", "listener_seq_mismatch", 1, 1),
                 ("talker-late", "talker_late", 1, 1), ("frozen", "listener_frames_rx", 100, 1),
                 ("inactive", "talker_active", 0, 1), ("xsk-drop", "listener_xsk_drops", 1, 1),
                 ("missing", "listener_seq_mismatch", None, 1)]
    for name, key, value, code in scenarios:
        out = args.output / name
        out.mkdir()
        current = dict(after)
        if key:
            if value is None:
                current.pop(key)
            else:
                current[key] = value
        for stage, values in (("before", before), ("after", current)):
            d = out / stage
            d.mkdir()
            (d / "dp.txt").write_text("".join(f"{k}={v}\n" for k, v in values.items()))
            for file in ("processes.txt", "qdisc.txt", "eth0.txt", "usb0.txt"):
                (d / file).write_text("unchanged synthetic snapshot\n")
        proc = subprocess.run(["sh", str(script), "compare", str(out)], capture_output=True, text=True)
        (out / "check.log").write_text(proc.stdout + proc.stderr)
        assert bool(proc.returncode) == bool(code), (name, proc.returncode, proc.stdout)
        print(f"PASS counter verifier {name}")

    local, remote = "0200000000000001", "0200000000000002"
    inventory = args.output / "expected.txt"
    inventory.write_text(local + "\n" + remote + "\n")
    def message(subtype, kind, eid, unsolicited=False):
        data = bytearray(56)
        data[0:2] = bytes((subtype, kind))
        data[4:12] = bytes.fromhex(eid)
        data[22] = 0x80 if unsolicited else 0
        if subtype == 0xfc:
            data[20:28] = bytes.fromhex(eid)
        return bytes(12) + b"\x22\xf0" + data
    frames = []
    for eid in (local, remote):
        frames += [message(0xfa, 0, eid), message(0xfb, 1, eid), message(0xfb, 1, eid, True)]
    frames += [message(0xfc, 11, remote)]
    class Receiver:
        def __init__(self, packets):
            self.packets = iter(packets)
        def settimeout(self, _):
            pass
        def recvfrom(self, _):
            try:
                return next(self.packets), ("ecm", 0, 0, 0, b"")
            except StopIteration:
                raise TimeoutError from None
    for name, packets, code in [("inventory-complete", frames, 0),
                                ("inventory-local-only", frames[:3], 1),
                                ("inventory-no-unsolicited", [f for f in frames if not (f[14] == 0xfb and f[36] & 128)], 1)]:
        out = args.output / name
        out.mkdir()
        opts = types.SimpleNamespace(expected=inventory, local_entity=local, seconds=.01, output=out)
        log = io.StringIO()
        with contextlib.redirect_stdout(log):
            status = host_check.observe(opts, Receiver(packets))
        (out / "check.log").write_text(log.getvalue())
        assert status == code, (name, status)
        print(f"PASS host verifier {name}")


if __name__ == "__main__":
    main()
