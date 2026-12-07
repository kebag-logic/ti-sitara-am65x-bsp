#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise BusyBox ntpd against a local NTP server with clock writes mocked.
Usage: test-ntp-clock.py NATIVE_BUSYBOX BUSYBOX_SOURCE NEW_RECEIPT_DIR
Run in an isolated network namespace. The shim never adjusts the host clock.
"""
from pathlib import Path
import os
import socket
import struct
import subprocess as sp
import sys
import time

binary, source, output = sys.argv[1:]
out = Path(output); out.mkdir()
code = (Path(source) / 'networking/ntpd.c').read_text()
assert '/dev/ptp' not in code and 'clock_adjtime(' not in code
(out / 'clock.c').write_text(r'''
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <sys/time.h>
#include <sys/timex.h>
#include <time.h>
int adjtimex(struct timex *tx) {
    fprintf(stderr, "clock-fixture: CLOCK_REALTIME adjtimex modes=%u\n", tx->modes);
    return 0;
}
int settimeofday(const struct timeval *tv, const struct timezone *tz) {
    (void)tv; (void)tz;
    fprintf(stderr, "clock-fixture: CLOCK_REALTIME settimeofday\n");
    return 0;
}
int clock_adjtime(clockid_t id, struct timex *tx) {
    (void)tx;
    fprintf(stderr, "clock-fixture: FORBIDDEN clock_adjtime id=%d\n", (int)id);
    _Exit(99);
}
int clock_settime(clockid_t id, const struct timespec *ts) {
    (void)ts;
    fprintf(stderr, "clock-fixture: FORBIDDEN clock_settime id=%d\n", (int)id);
    _Exit(99);
}
''')
shim = out / 'clock.so'
sp.run(['cc', '-shared', '-fPIC', '-Wall', '-Wextra', '-Werror', '-o', str(shim), str(out / 'clock.c')], check=True)
sp.run(['ip', 'link', 'set', 'lo', 'up'], check=True)
sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sock.bind(('127.0.0.1', 0)); sock.settimeout(.1)
env = dict(os.environ, LD_PRELOAD=str(shim.resolve()))
with (out / 'ntpd.log').open('w') as log:
    proc = sp.Popen([binary, 'ntpd', '-n', '-p', '127.0.0.1:' + str(sock.getsockname()[1])], env=env, stdout=log, stderr=log)
    replies = 0
    try:
        end = time.monotonic() + 15
        while time.monotonic() < end:
            assert proc.poll() is None, 'ntpd exited'
            try: request, peer = sock.recvfrom(1024)
            except socket.timeout: continue
            stamp = int((time.time() + 2208988800 + 60) * (1 << 32))
            response = bytearray(48)
            response[:4] = bytes([0x24, 2, 0, 236])
            response[12:16] = b'TEST'
            response[16:24] = struct.pack('!Q', stamp - (1 << 32))
            response[24:32] = request[40:48]
            response[32:40] = response[40:48] = struct.pack('!Q', stamp)
            sock.sendto(response, peer); replies += 1
            time.sleep(.02)
            text = (out / 'ntpd.log').read_text()
            if 'CLOCK_REALTIME settimeofday' in text or 'CLOCK_REALTIME adjtimex' in text: break
        text = (out / 'ntpd.log').read_text()
        assert 'CLOCK_REALTIME' in text and 'FORBIDDEN' not in text, text
    finally:
        proc.terminate(); proc.wait(timeout=3)
print(f'PASS BusyBox NTP: {replies} replies; CLOCK_REALTIME only, PHC calls forbidden; {out}')

# Use the native daemon launcher too: BusyBox --startas changes argv[0],
# unlike Debian's start-stop-daemon. Catch launch and pid-matching mistakes.
service = Path(__file__).resolve().parents[2] / 'br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S49ntp'
(out / 'S49ntp').write_text(service.read_text().replace('/bin/busybox', str(Path(binary).resolve())))
bin_dir = out / 'bin'; bin_dir.mkdir()
(bin_dir / 'start-stop-daemon').symlink_to(Path(binary).resolve())
config = out / 'local.env'; config.write_text('NTP_SERVERS="127.0.0.1:49199"\n')
pidfile = out / 'ntpd.pid'
env.update(PATH=str(bin_dir.resolve()) + ':' + os.environ['PATH'], NTP_ENV=str(config), NTP_PIDFILE=str(pidfile))
def service_run(verb):
    sp.run(['sh', str(out / 'S49ntp'), verb], env=env, check=True)
try:
    service_run('start')
    end = time.monotonic() + 2
    while not pidfile.exists() and time.monotonic() < end: time.sleep(.01)
    pid = int(pidfile.read_text()); time.sleep(.1)
    assert os.sched_getscheduler(pid) == os.SCHED_IDLE
    assert os.getpriority(os.PRIO_PROCESS, pid) == 19
    service_run('start'); assert int(pidfile.read_text()) == pid
    service_run('stop')
    config.write_text('NTP_SERVERS=""\n'); service_run('start')
finally:
    service_run('stop')
print('PASS native service start/idempotence/stop/disabled, SCHED_IDLE nice19')
