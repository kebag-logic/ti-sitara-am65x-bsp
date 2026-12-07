# SPDX-License-Identifier: Apache-2.0
"""Send one marked frame in each direction across the namespace MAC fixture."""
import errno
import os
import socket
import sys

forward = sys.argv[1] == "forwarded"
for src, dst in (("eth0", "dut"), ("dut", "eth0")):
    with socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x88f7)) as rx, \
         socket.socket(socket.AF_PACKET, socket.SOCK_RAW) as tx:
        rx.bind((dst, 0))
        tx.bind((src, 0))
        rx.settimeout(0.35)
        payload = os.urandom(46)
        try:
            tx.send(rx.getsockname()[4] + tx.getsockname()[4] + b"\x88\xf7" + payload)
        except OSError as exc:
            if exc.errno != errno.ENETDOWN or forward:
                raise
        try:
            received = rx.recv(128)[14:] == payload
        except TimeoutError:
            received = False
        except OSError as exc:
            if exc.errno != errno.ENETDOWN:
                raise
            received = False
        assert received == forward, (src, dst, received, forward)
print(sys.argv[1], "both directions")
