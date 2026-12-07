#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""nvm_settings.py - the settings run-netns-nvm.sh's power cut must keep, set and read back over AECP.

Milan v1.2 saves them in non-volatile memory and restores them after a power
cycle: a STREAM_OUTPUT's presentation time offset (5.3.7.6), the output
channel mappings (5.3.9.1) and the input channel mappings (5.3.10.1). The
entity_name a controller sets is kept too: the generated name is a default.

  set    makes the media block milan-ctrld reads (-m NAME) as a milan-mediad
         that routes both directions by the maps, then sets STREAM_OUTPUT 1's
         offset to 1 ms, removes the mapping of channel 7 from
         STREAM_PORT_OUTPUT 0 and from STREAM_PORT_INPUT 1, and sets the
         ENTITY's name. The block stays for the restarted milan-ctrld.
  check  reads them back from milan-ctrld (GET_STREAM_INFO, GET_AUDIO_MAP,
         GET_NAME) and from its datapath block; exit 0 when all four were kept.

--name sets another entity_name, or expects one (run-netns-nvm.sh's update step).
--clusters N also names AUDIO_CLUSTERs 0 to N-1 after the four, one SET_NAME
each, as es-5.1's plan step 8.18 names every descriptor: a burst of changes
that keeps the store saving, then reads each name back at check. The names
carry --name, so each round's are new.

Run from the end of the veth pair the entity is not on.

usage: nvm_settings.py set|check --iface IF --mac MAC --media NAME --dp-bin BIN --dp NAME [--name ENTITY_NAME]
       [--clusters N]
"""

from __future__ import annotations

import argparse
import struct
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True
sys.path.insert(0, str(HERE))
import aecp  # noqa: E402
import peer  # noqa: E402

PTO_NS = 1000000
NAME = "renamed by a controller"
OUTPUT_ROW = (0, 7, 7, 0)       # STREAM_OUTPUT 0 channel 7 from STREAM_PORT_OUTPUT 0's cluster offset 7
INPUT_ROW = (1, 7, 7, 0)        # STREAM_INPUT 1 channel 7 to STREAM_PORT_INPUT 1's cluster offset 7


def cluster_name(entity_name: str, k: int) -> str:
    """AUDIO_CLUSTER k's name for a round: object_name is 64 octets, the round's tag is kept short."""
    return f"c{k} {entity_name}"[:63]


def set_settings(ctl, media_name: str, entity_name: str, clusters: int = 0) -> bool:
    """The module docstring's `set`: whether each command was SUCCESS."""
    media = aecp.FakeMedia(media_name)
    media.routes_maps(True)
    media.sends_by_maps(True)
    time.sleep(0.3)             # milan-ctrld reads the media block every 100 ms
    r = aecp.set_presentation_offset(ctl, 1, PTO_NS)
    statuses = [r and r["status"]]
    for port_type, port, row in ((aecp.D_STREAM_PORT_OUTPUT, 0, OUTPUT_ROW), (aecp.D_STREAM_PORT_INPUT, 1, INPUT_ROW)):
        statuses.append(aecp.map_edit(ctl, aecp.REMOVE_AUDIO_MAPPINGS, port_type, port, [row]))
    r, _ = ctl.command(aecp.SET_NAME, struct.pack(">HHHH", aecp.D_ENTITY, 0, 0, 0) + entity_name.encode().ljust(64, b"\0"))
    statuses.append(r and r["status"])
    print(f"set: SET_STREAM_INFO, two REMOVE_AUDIO_MAPPINGS and SET_NAME answered {statuses}")
    named = 0
    for k in range(clusters):
        r, _ = ctl.command(aecp.SET_NAME, struct.pack(">HHHH", aecp.D_AUDIO_CLUSTER, k, 0, 0)
                           + cluster_name(entity_name, k).encode().ljust(64, b"\0"))
        named += r is not None and r["status"] == aecp.SUCCESS
    if clusters:
        print(f"set: SET_NAME on AUDIO_CLUSTERs 0 to {clusters - 1}: {named} SUCCESS")
    return statuses == [aecp.SUCCESS] * 4 and named == clusters


def check_settings(ctl, dp_bin: str, dp: str, entity_name: str, clusters: int = 0) -> bool:
    """The module docstring's `check`: whether AECP and the datapath block both report the settings."""
    r, _ = ctl.command(aecp.GET_STREAM_INFO, struct.pack(">HH", aecp.D_STREAM_OUTPUT, 1))
    latency = aecp.u32(r["payload"], 24) if r is not None and r["status"] == aecp.SUCCESS else None
    out_map = aecp.audio_map(ctl, aecp.D_STREAM_PORT_OUTPUT, 0)
    in_map = aecp.audio_map(ctl, aecp.D_STREAM_PORT_INPUT, 1)
    r, _ = ctl.command(aecp.GET_NAME, struct.pack(">HHHH", aecp.D_ENTITY, 0, 0, 0))
    name = aecp.cstr(r["payload"][8:72]) if r is not None and r["status"] == aecp.SUCCESS else None
    view = peer.milan_dp(dp_bin, dp)
    kept = (latency == PTO_NS and name == entity_name and out_map is not None and OUTPUT_ROW not in out_map and len(out_map) == 7
            and in_map is not None and INPUT_ROW not in in_map and len(in_map) == 7
            and view.get("source1", "").endswith(f" pto:{PTO_NS}")
            and view.get("output_map0", "").startswith("count:7 ")
            and view.get("input_map1", "").startswith("count:7 "))
    print(f"check: STREAM_OUTPUT 1 at {latency} ns, STREAM_PORT_OUTPUT 0 {len(out_map or [])} mappings, "
          f"STREAM_PORT_INPUT 1 {len(in_map or [])} mappings, ENTITY {name!r}; datapath {view.get('source1')!r}")
    reverted = []
    for k in range(clusters):
        r, _ = ctl.command(aecp.GET_NAME, struct.pack(">HHHH", aecp.D_AUDIO_CLUSTER, k, 0, 0))
        got = aecp.cstr(r["payload"][8:72]) if r is not None and r["status"] == aecp.SUCCESS else None
        if got != cluster_name(entity_name, k):
            reverted.append((k, got))
    if clusters:
        print(f"check: AUDIO_CLUSTERs 0 to {clusters - 1}: {clusters - len(reverted)} kept"
              + (f", not kept {reverted[:4]}{' ...' if len(reverted) > 4 else ''}" if reverted else ""))
    return kept and not reverted


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("set", "check"))
    for k in ("--iface", "--mac", "--media", "--dp-bin", "--dp"):
        ap.add_argument(k, required=True)
    ap.add_argument("--name", default=NAME)
    ap.add_argument("--clusters", type=int, default=0)
    a = ap.parse_args()
    mac = bytes.fromhex(a.mac.replace(":", ""))
    wire = peer.Wire(a.iface, mac)
    wire.control_only()
    ctl = aecp.Controller(wire, mac, peer.mac_int(mac[:3] + b"\xff\xfe" + mac[3:]), (peer.CONTROLLER,))
    try:
        ok = (set_settings(ctl, a.media, a.name, a.clusters) if a.mode == "set"
              else check_settings(ctl, a.dp_bin, a.dp, a.name, a.clusters))
    finally:
        ctl.stop = wire.stop = True
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
