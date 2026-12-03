#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""durable.py - a power cut a set time after a listener answers a BIND_RX or
an UNBIND_RX (Milan v1.2 5.5.3.5.3 and 5.5.3.5.5: the binding is saved in
non-volatile memory; milan-ctrld saves it behind the response, within the
binding log's window, src/binding_log.h).

As a controller on IFACE (bind.py's frame), it sends the command to the
listener, and KILL_AFTER_MS (0 by default) after the response with the
command's sequence_id kills the listener's milan-ctrld, PID, with SIGKILL. It
prints the response's status, its latency from the command in microseconds,
and when the kill came: run-netns-nvm.sh step 5 then restarts the listener
and reads back the binding.

usage: durable.py bind|unbind IFACE LISTENER_EID TALKER_EID PID SEQ [KILL_AFTER_MS]
Exit 0 on a SUCCESS response, 1 otherwise (the listener is killed either way).
"""

from __future__ import annotations

import os
import signal
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bind  # noqa: E402

COMMANDS = {
    "bind": (bind.BIND_RX_COMMAND, bind.BIND_RX_RESPONSE),
    "unbind": (bind.UNBIND_RX_COMMAND, bind.UNBIND_RX_RESPONSE),
}


def main() -> int:
    kind, ifname = sys.argv[1], sys.argv[2]
    listener, talker = int(sys.argv[3], 16), int(sys.argv[4], 16)
    pid, seq = int(sys.argv[5]), int(sys.argv[6], 0)
    after_ms = float(sys.argv[7]) if len(sys.argv) > 7 else 0.0
    command, response = COMMANDS[kind]
    s = bind.open_socket(ifname)
    frame = bind.command_frame(s.getsockname()[4], command, talker if kind == "bind" else 0, listener, seq)
    t0 = time.monotonic_ns()
    s.send(frame)
    status = bind.wait_response(s, response, seq, 1.0)
    t1 = time.monotonic_ns()
    if status is not None and after_ms > 0:
        time.sleep(after_ms / 1000)
    os.kill(pid, signal.SIGKILL)
    t2 = time.monotonic_ns()
    if status is None:
        print(f"durable: no {kind} response in 1 s")
        return 1
    print(f"durable: {kind} status {status} after {(t1 - t0) // 1000} us, killed {(t2 - t1) // 1000} us after it")
    return 0 if status == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
