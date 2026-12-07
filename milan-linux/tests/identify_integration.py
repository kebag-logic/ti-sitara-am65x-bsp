#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
# Requires an isolated root network namespace with veth1 and CPU 0 available.
# Inputs: CTRLD SHIM ENTITY EMPTY_DIRECTORY. Outputs: daemon log and LED/FIFO fixtures.

"""The USER-button Identify against a running milan-ctrld, inside run-netns-identify.sh's private network namespace.

usage: identify_integration.py <milan-ctrld> <identify_evdev.so> <entity.conf> <directory>

Two controllers register for unsolicited notifications on veth1. Key events go into a FIFO that identify_evdev.so
presents as the pb2-identify evdev device, and the LED is a directory of regular files. Checked: the worker's CPU
and policy, a debounced press and a long hold each toggling IDENTIFY once, one unsolicited SET_CONTROL to each
registered controller, a press and release read late as one batch, a controller's SET_CONTROL, and the LED's
trigger restored on OFF and on SIGTERM. A press that starts identification also sends IDENTIFY_NOTIFICATION (IEEE
1722.1-2021 7.4.39, Milan v1.2 5.4.5.4), each second while it lasts, as la_avdecc (Hive's controller library) takes
it: an AEM unsolicited response to 91:e0:f0:01:00:01 with controller_entity_id 90:e0:f0:ff:fe:01:00:01, an
identification ending 1.2 s after its last; a press that ends it and a controller's change send none. The daemon's
log, the FIFO and the LED files are in <directory>."""
import importlib.util
import os
from pathlib import Path
import struct
import runpy
from pathlib import Path as _ExitPath
wait_exit = runpy.run_path(str(_ExitPath(__file__).with_name("process_exit.py")))["wait_exit"]
import subprocess
import sys
import time
sys.dont_write_bytecode = True
here = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("aecp", here / "aecp.py")
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)
ctrld, shim, entity, out = map(Path, sys.argv[1:])
out.mkdir(parents=True, exist_ok=True)
# Six seconds leaves room for the existing >3 second held-button regression.
configured = out / "entity.conf"
configured.write_text(entity.read_text() + "\nidentify_timeout_s=6\n")
entity = configured
fifo = out / "events"
os.mkfifo(fifo)
fd = os.open(fifo, os.O_RDWR | os.O_NONBLOCK)
led = out / "led"
led.mkdir()
for key, value in {"trigger": "[none] timer heartbeat", "brightness": "0", "delay_on": "0", "delay_off": "0"}.items():
    (led / key).write_text(value)
mac = bytes.fromhex("020000000011")
eid = int.from_bytes(mac[:3] + b"\xff\xfe" + mac[3:], "big")
wire = a.peer.Wire("veth1", mac)
c = a.Controller(wire, mac, eid, (a.peer.CONTROLLER, a.CONTROLLER_B))
log = (out / "daemon.log").open("w")
shm = "/identify-test-" + str(os.getpid())
env = dict(os.environ, LD_PRELOAD=str(shim), IDENTIFY_TEST_FIFO=str(fifo))
proc = subprocess.Popen([str(ctrld), "-i", "veth0", "-e", str(entity), "-g", "none", "-N", "none",
                         "-d", shm, "-n", "-B", str(fifo), "-I", str(led)], env=env, stdout=log, stderr=log)
(out / "shm-path").write_text("/dev/shm" + shm + "\n")
def command(cmd, payload=b"", controller=a.peer.CONTROLLER):
    r, _ = c.command(cmd, payload, controller=controller)
    assert r and r["status"] == a.SUCCESS, (cmd, r)
    return r
def get():
    return command(a.GET_CONTROL, struct.pack(">HH", a.D_CONTROL, 0))["payload"][4]
def wait(pred):
    until = time.monotonic() + 3
    while time.monotonic() < until:
        if pred(): return
        time.sleep(.02)
    raise AssertionError("condition timed out")
def event(value):
    stamp = time.monotonic_ns()
    os.write(fd, struct.pack("@llHHi", stamp // 1_000_000_000, (stamp // 1000) % 1_000_000, 1, 148, value))
IDENTIFY_NOTIFICATION, IDENTIFY_MAC, IDENTIFY_CONTROLLER = 0x26, bytes.fromhex("91e0f0010001"), 0x90E0F0FFFE010001
def identifications(since, until=None):
    """The IDENTIFY_NOTIFICATIONs on the wire from `since`, each checked as la_avdecc reads one."""
    rows = []
    for t, f in wire.all(a.is_aecp, since):
        r = a.parse_aecp(f[14:])
        if r["cmd"] != IDENTIFY_NOTIFICATION or (until is not None and t > until):
            continue
        assert f[:6] == IDENTIFY_MAC and r["msg"] == 1 and r["unsolicited"] and r["status"] == a.SUCCESS, r
        assert r["controller"] == IDENTIFY_CONTROLLER and r["target"] == eid, r
        assert r["payload"] == struct.pack(">HHB", a.D_CONTROL, 0, 255), r
        rows.append(t)
    return rows
def announced(since, until):
    """Identification announced from `since` to `until`: the first notice within 0.5 s, then none 1.2 s apart."""
    rows = identifications(since, until)
    assert rows and rows[0] - since < 0.5, ("FAIL: no IDENTIFY_NOTIFICATION after a press", rows)
    gaps = [b - x for x, b in zip(rows, rows[1:] + [until])]
    assert max(gaps) < 1.2, ("FAIL: IDENTIFY_NOTIFICATIONs more than 1.2 s apart", rows, until)
    return rows
def notices(since, expected, recipients):
    time.sleep(.2)
    rows = [a.parse_aecp(f[14:]) for t, f in wire.all(a.is_aecp, since)
            if a.parse_aecp(f[14:]).get("unsolicited") and a.parse_aecp(f[14:])["cmd"] == a.SET_CONTROL]
    assert len(rows) == len(recipients), rows
    assert sorted(r["controller"] for r in rows) == sorted(recipients), rows
    assert all(r["payload"] == struct.pack(">HHB", a.D_CONTROL, 0, expected) for r in rows), rows
try:
    assert wire.wait(a.peer.is_sub(a.peer.SUB_ADP, a.peer.ADP_AVAILABLE), 5)
    command(a.REGISTER_UNSOL)
    command(a.REGISTER_UNSOL, controller=a.CONTROLLER_B)
    assert get() == 0
    descriptor = c.read(a.D_CONTROL, 0)
    assert descriptor and int.from_bytes(descriptor["payload"][94:98], "big") == 6_000_000
    observer = [sys.executable, str(here.parent / "tools" / "identify-control.py"),
                "--interface", "veth1", "--entity-id", f"{eid:016x}", "--mac", mac.hex()]
    assert subprocess.check_output(observer + ["get"], text=True).strip() == "0"
    wait(lambda: any(p.read_text().strip() == "milan-identify" for p in Path(f"/proc/{proc.pid}/task").glob("*/comm")))
    tid = next(int(p.parent.name) for p in Path(f"/proc/{proc.pid}/task").glob("*/comm") if p.read_text().strip() == "milan-identify")
    assert os.sched_getaffinity(tid) == {0}
    assert os.sched_getscheduler(tid) == os.SCHED_OTHER
    print("PASS: actual worker CPU 0, SCHED_OTHER", flush=True)
    t = time.monotonic()
    event(1); time.sleep(.01); event(0); time.sleep(.01); event(1)
    wait(lambda: get() == 255)
    wait(lambda: (led / "delay_on").read_text() == "126")
    assert (led / "trigger").read_text() == "timer" and (led / "delay_off").read_text() == "126"
    event(2); time.sleep(3.1)
    notices(t, 255, c.ids)
    print("PASS: real evdev read path, debounce, long hold, exact unsolicited fan-out, LED on", flush=True)
    event(0); time.sleep(.1)
    on = t
    t = time.monotonic(); event(1)
    wait(lambda: get() == 0)
    off = time.monotonic()
    wait(lambda: (led / "trigger").read_text() == "none")
    assert (led / "brightness").read_text() == "0"
    notices(t, 0, c.ids)
    rows = announced(on, t)
    time.sleep(1.5)
    assert not identifications(off), ("a press that ends identification is not announced", identifications(off))
    print(f"PASS: IDENTIFY_NOTIFICATION to 91:e0:f0:01:00:01 while a press kept identification on ({len(rows)} in "
          f"{t - on:.1f} s), none after the press that ended it", flush=True)
    event(0); time.sleep(.1)
    # Queue a whole press/release before the reader wakes: timestamps preserve it.
    (led / "trigger").write_text("[none] timer heartbeat")
    time.sleep(.3)
    stamp = time.monotonic_ns() // 1000 - 200_000
    t = time.monotonic()
    os.write(fd, b"".join(struct.pack("@llHHi", at // 1_000_000, at % 1_000_000, 1, 148, v)
                          for at, v in ((stamp, 1), (stamp + 80_000, 0))))
    wait(lambda: get() == 255)
    notices(t, 255, c.ids)
    assert identifications(t), "FAIL: no IDENTIFY_NOTIFICATION after a batched press"
    command(a.SET_CONTROL, struct.pack(">HHB", a.D_CONTROL, 0, 0))
    off = time.monotonic()
    wait(lambda: (led / "trigger").read_text() == "none")
    print("PASS: a scheduler-delayed press/release batch retains its toggle", flush=True)
    (led / "trigger").write_text("none [heartbeat] timer")
    (led / "invert").write_text("1")
    t = time.monotonic()
    command(a.SET_CONTROL, struct.pack(">HHB", a.D_CONTROL, 0, 255))
    wait(lambda: (led / "trigger").read_text() == "timer")
    notices(t, 255, (a.CONTROLLER_B,))
    t = time.monotonic()
    command(a.SET_CONTROL, struct.pack(">HHB", a.D_CONTROL, 0, 255))
    notices(t, 255, ())
    command(a.SET_CONTROL, struct.pack(">HHB", a.D_CONTROL, 0, 0))
    wait(lambda: (led / "trigger").read_text() == "heartbeat")
    assert (led / "invert").read_text() == "1"
    # No OFF command: timeout must notify both controllers and restore the LED.
    (led / "trigger").write_text("none [heartbeat] timer")
    command(a.SET_CONTROL, struct.pack(">HHB", a.D_CONTROL, 0, 255))
    wait(lambda: (led / "trigger").read_text() == "timer")
    t = time.monotonic()
    time.sleep(5.5)
    wait(lambda: get() == 0)
    wait(lambda: (led / "trigger").read_text() == "heartbeat")
    assert (led / "invert").read_text() == "1"
    notices(t, 0, c.ids)
    # a controller's SET_CONTROL ended the batched press's identification; the controller's own, since, has none
    assert not identifications(off + 0.05), ("a controller's identification is not announced", identifications(off))
    print("PASS: no IDENTIFY_NOTIFICATION once a controller ended it, nor for a controller's identification", flush=True)
    print("PASS: advertised 6s timeout, autonomous OFF, wire fan-out and heartbeat restoration", flush=True)
    # Exercise the shipped peer-side board acceptance helper over this same veth.
    (led / "trigger").write_text("none [heartbeat] timer")
    output = subprocess.check_output(observer + ["--seconds", "6", "timeout"], text=True)
    assert "PASS: timeout notification" in output, output
    wait(lambda: (led / "trigger").read_text() == "heartbeat")
    print("PASS: peer timeout acceptance tool", flush=True)
    # Save custom timer settings and restore on orderly exit with IDENTIFY on.
    (led / "trigger").write_text("none [timer] heartbeat")
    (led / "delay_on").write_text("713")
    (led / "delay_off").write_text("919")
    command(a.SET_CONTROL, struct.pack(">HHB", a.D_CONTROL, 0, 255))
    wait(lambda: (led / "delay_on").read_text() == "126")
    proc.terminate(); assert wait_exit(proc, 5) == 0
    assert (led / "trigger").read_text() == "timer"
    assert (led / "delay_on").read_text() == "713" and (led / "delay_off").read_text() == "919"
    print("PASS: controller SET/no-op, GET, off/heartbeat/timer restore, SIGTERM restore", flush=True)
finally:
    if proc.poll() is None: proc.terminate(); wait_exit(proc, 5)
    c.stop = True; wire.stop = True; os.close(fd); log.close()
