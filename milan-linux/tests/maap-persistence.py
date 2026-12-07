#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run in an isolated network+mount namespace: BINARY CONF NEW_OUT.
Capture reprobes across SIGKILL and a conflict; retain every log/packet.
"""
import json
from pathlib import Path
import socket
import struct
import subprocess as sp
import sys
import time

binary, conf, output = sys.argv[1:]
out = Path(output).resolve(); out.mkdir()
for cmd in [['ip', 'link', 'set', 'lo', 'up'],
            ['ip', 'link', 'add', 'mdut', 'address', '02:00:00:00:00:02', 'type', 'veth',
             'peer', 'name', 'mpeer', 'address', '02:00:00:00:00:01'],
            ['ip', 'link', 'set', 'mdut', 'up'], ['ip', 'link', 'set', 'mpeer', 'up']]:
    sp.run(cmd, check=True)
sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(3))
sock.bind(('mpeer', 0)); sock.settimeout(.1)
rows = []

def boot(label, expected=None, conflict=False):
    log = (out / (label + '.log')).open('w')
    proc = sp.Popen([binary, '-i', 'mdut', '-e', conf, '-g', 'none', '-n',
                     '-N', str(out / 'journal'), '-d', '/maap-persistence-' + out.name,
                     '-m', '/maap-media-' + out.name], stdout=log, stderr=log)
    probes = []; allocated = None; conflict_sent = False
    try:
        end = time.monotonic() + 10
        while time.monotonic() < end:
            assert proc.poll() is None, 'controller exited'
            try: frame = sock.recv(2048)
            except socket.timeout: continue
            if frame[6:12] != bytes.fromhex('020000000002') or frame[12:15] != b'\x22\xf0\xfe': continue
            kind = frame[15] & 15; base = int.from_bytes(frame[26:32], 'big')
            count = int.from_bytes(frame[32:34], 'big')
            rows.append(dict(boot=label, kind=kind, base=f'{base:012x}', count=count, mono=time.monotonic()))
            if kind == 1:
                probes.append(base)
                if len(probes) == 1 and expected is not None:
                    assert base == expected, f'first probe {base:012x}, want saved {expected:012x}'
                if conflict and not conflict_sent:
                    pdu = struct.pack('!BBH8s6sH6sH', 0xfe, 3, (1 << 11) | 16, bytes(8),
                                      base.to_bytes(6, 'big'), count, bytes(6), 0)
                    sock.send((bytes.fromhex('91e0f000ff0002000000000022f0') + pdu).ljust(60, b'\0'))
                    conflict_sent = True
            if kind == 3:
                assert len(probes) >= 3, 'allocation published without probing'
                allocated = base
                if conflict: assert allocated != expected, 'conflicting range retained'
                # Give the asynchronous durable writer its dispatch window.
                # No graceful stop can manufacture persistence for this test.
                time.sleep(.5)
                return allocated
        raise AssertionError('MAAP allocation deadline')
    finally:
        proc.kill(); proc.wait(); log.close()
        (out / 'wire.json').write_text(json.dumps(rows, indent=2) + '\n')

a = boot('initial')
b = boot('power-cut', a)
c = boot('conflict', b, True)
assert boot('after-conflict-cut', c) == c
print(f'PASS MAAP first-probe reuse {a:012x}, conflict -> {c:012x}, SIGKILL persistence')
