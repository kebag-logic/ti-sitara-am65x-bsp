#!/usr/bin/env python3
"""Exercise the installed ifup hook, including failure before link-up."""
import os, pathlib, subprocess, tempfile
root = pathlib.Path(__file__).resolve().parents[2]
hook = root / 'br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/network/if-pre-up.d/avb-pause'
# Retain fixtures; the desk builder removes them through logged-rm.sh.
t = pathlib.Path(tempfile.mkdtemp(prefix='pause-pre-up-'))
fake = t / 'ethtool'
fake.write_text('''#!/bin/sh
printf '%s\\n' "$*" >> "$CALLS"
case "$1" in
-A) exit "${REFUSE:-0}";;
-a) printf 'Autonegotiate: %s\\nRX: off\\nTX: off\\n' "${READBACK:-off}"; exit "${READFAIL:-0}";;
esac
''')
fake.chmod(0o755)
for name, extra, rc, calls in [
 ('first eth0 up', {}, 0, 2),
 ('setting refused', {'REFUSE':'1'}, 1, 1),
 ('readback still negotiated', {'READBACK':'on'}, 1, 2),
 ('readback unavailable', {'READFAIL':'1'}, 1, 2),
 ('other interface', {'IFACE':'lo'}, 0, 0),
]:
 log = t / name.replace(' ', '-')
 env = dict(os.environ, PATH=str(t)+':'+os.environ['PATH'], IFACE='eth0', CALLS=str(log), **{k:v for k,v in extra.items() if k != 'IFACE'})
 env.update(extra)
 p = subprocess.run(['sh', str(hook)], env=env, capture_output=True)
 lines = log.read_text().splitlines() if log.exists() else []
 assert p.returncode == rc and len(lines) == calls, (name,p.returncode,lines,p.stderr)
 if calls: assert lines[0] == '-A eth0 autoneg off rx off tx off'
 print('PASS', name)
print('fixtures:', t)
