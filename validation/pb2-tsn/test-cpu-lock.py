#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fake-sysfs test of cpu-lock.sh: the boot pin, the board check and the soak sampler;
board-cpu-check.sh's verdicts; nothing else in the root file system writes cpufreq.

Usage: python3 validation/pb2-tsn/test-cpu-lock.py WORKDIR

No board: a fake /sys under WORKDIR stands in for the kernel's.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OVERLAY = ROOT / "br2-external/board/bb-pocketbeagle2/rootfs-overlay"
SCRIPT = OVERLAY / "usr/sbin/cpu-lock.sh"
BENCH = ROOT / "validation/pb2-tsn/board-cpu-check.sh"

POL_REL = "devices/system/cpu/cpufreq/policy0"
CD_REL = "class/thermal/cooling_device0"
THERM_REL = "class/thermal"
DEV_REL = "bus/platform/devices"
SERIAL = "2800000.serial"
RPM_DEVICES = (
    "8000000.ethernet",
    "2b10000.audio-controller",
    "f900000.dwc3-usb",
    "31000000.usb",
    "485c0100.dma-controller",
    "485c0000.dma-controller",
)

failures = []


def w(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n")


def r(path):
    return Path(path).read_text().strip()


def note(name, proc, expect):
    failures.append("%s: rc %d stdout %r -- expected %s"
                    % (name, proc.returncode, proc.stdout, expect))


def want(name, proc, rc=None, needles=()):
    ok = True
    if rc is not None and proc.returncode != rc:
        note(name, proc, "exit code %d" % rc)
        ok = False
    for needle in needles:
        if needle not in proc.stdout:
            note(name, proc, "stdout has %r" % needle)
            ok = False
    return ok


def make_sys(case, **overrides):
    sysd = case / "sys"
    pol = sysd / POL_REL
    for fname, val in (
        ("scaling_governor", "performance"),
        ("scaling_available_governors", "performance"),
        ("cpuinfo_max_freq", "1400000"),
        ("scaling_min_freq", "200000"),
        ("scaling_max_freq", "1400000"),
        ("scaling_cur_freq", "1400000"),
        ("cpuinfo_cur_freq", "1400000"),
    ):
        w(pol / fname, val)
    w(pol / "stats/total_trans", "1")
    tis = pol / "stats/time_in_state"
    tis.parent.mkdir(parents=True, exist_ok=True)
    tis.write_text("200000 0\n400000 0\n600000 0\n800000 0\n"
                   "1000000 0\n1250000 120\n1400000 5000\n")
    cpu = sysd / "devices/system/cpu"
    for i in range(4):
        c = cpu / ("cpu%d" % i)
        c.mkdir(parents=True, exist_ok=True)
        if i:
            w(c / "online", "1")
        link = c / "cpufreq"
        if link.is_symlink() or link.exists():
            link.unlink()
        os.symlink("../cpufreq/policy0", link)
    therm = sysd / THERM_REL
    for zi, ztype, ztemp in ((0, "main0-thermal", "52000"),
                             (1, "main1-thermal", "51000")):
        z = therm / ("thermal_zone%d" % zi)
        w(z / "type", ztype)
        w(z / "mode", "enabled")
        w(z / "temp", ztemp)
        w(z / "trip_point_0_type", "passive")
        w(z / "trip_point_0_temp", "95000")
        w(z / "trip_point_1_type", "critical")
        w(z / "trip_point_1_temp", "105000")
    cd = therm / "cooling_device0"
    w(cd / "type", "cpufreq-cpu0")
    w(cd / "cur_state", "0")
    w(cd / "max_state", "5")
    w(cd / "stats/total_trans", "0")
    dev = sysd / DEV_REL
    for dname, compat, rstat in (
        ("8000000.ethernet", b"ti,am642-cpsw-nuss\0", "active"),
        ("2b10000.audio-controller", b"ti,am33xx-mcasp-audio\0", "active"),
        ("f900000.dwc3-usb", b"ti,am62-usb\0", "active"),
        ("31000000.usb", b"snps,dwc3\0", "active"),
        ("485c0100.dma-controller", b"ti,am64-dmss-bcdma\0", "unsupported"),
        ("485c0000.dma-controller", b"ti,am64-dmss-pktdma\0", "unsupported"),
    ):
        d = dev / dname
        (d / "of_node").mkdir(parents=True, exist_ok=True)
        (d / "of_node/compatible").write_bytes(compat)
        w(d / "power/control", "auto")
        w(d / "power/runtime_status", rstat)
    ser = dev / SERIAL
    (ser / "of_node").mkdir(parents=True, exist_ok=True)
    (ser / "of_node/compatible").write_bytes(b"ti,am64-uart\0ns16550a\0")
    w(ser / "power/control", "auto")
    (case / "kmsg").write_text("")
    for rel, val in overrides.items():
        w(sysd / rel, val)


def run(case, *args):
    env = dict(os.environ,
               CPULOCK_SYS=str(case / "sys"),
               CPULOCK_RUN=str(case / "run"),
               CPULOCK_KMSG=str(case / "kmsg"))
    return subprocess.run(["sh", str(SCRIPT), *args], env=env,
                          capture_output=True, text=True)


def fresh(name, workdir):
    case = workdir / name
    case.mkdir()
    return case


def pin_ok(name, case):
    proc = run(case, "pin")
    if proc.returncode != 0:
        note(name, proc, "pin exits 0 (precondition)")
        return False
    return True


def case_pin_good(workdir):
    name = "pin-good"
    case = fresh(name, workdir)
    make_sys(case)
    proc = run(case, "pin")
    if not want(name, proc, rc=0):
        return
    if r(case / "run/verdict") != "PASS":
        note(name, proc, "run/verdict is PASS")
    boot = (case / "run/boot").read_text().splitlines()
    for line in ("policy0.total_trans 1",
                 "cooling_device0.total_trans 0",
                 "policy0.time_at_1250000 120"):
        if line not in boot:
            note(name, proc, "run/boot has line %r" % line)
    if "<5>cpu-lock: PASS" not in (case / "kmsg").read_text():
        note(name, proc, "kmsg has '<5>cpu-lock: PASS'")
    dev = case / "sys" / DEV_REL
    for dname in RPM_DEVICES:
        if r(dev / dname / "power/control") != "on":
            note(name, proc, "%s power/control is on" % dname)
    if r(dev / SERIAL / "power/control") != "auto":
        note(name, proc, "%s power/control stays auto" % SERIAL)


def case_pin_no_1400(workdir):
    name = "pin-no-1400"
    case = fresh(name, workdir)
    make_sys(case, **{POL_REL + "/cpuinfo_max_freq": "1250000"})
    proc = run(case, "pin")
    want(name, proc, rc=1, needles=["FAIL policy0: top OPP 1250000 kHz"])
    if not r(case / "run/verdict").startswith("FAIL"):
        note(name, proc, "run/verdict starts with FAIL")
    if "<3>cpu-lock: FAIL" not in (case / "kmsg").read_text():
        note(name, proc, "kmsg has '<3>cpu-lock: FAIL'")


def case_pin_governor(workdir):
    name = "pin-governor"
    case = fresh(name, workdir)
    make_sys(case, **{POL_REL + "/scaling_governor": "schedutil"})
    proc = run(case, "pin")
    want(name, proc, rc=1, needles=["governor 'schedutil', not performance"])


def case_pin_cur_off(workdir):
    name = "pin-cur-off"
    case = fresh(name, workdir)
    make_sys(case)
    w(case / "sys" / POL_REL / "scaling_cur_freq", "1250000")
    proc = run(case, "pin")
    want(name, proc, rc=1,
         needles=["scaling_cur_freq 1250000 kHz, not 1400000"])


def case_pin_throttled_before(workdir):
    name = "pin-throttled-before"
    case = fresh(name, workdir)
    make_sys(case, **{CD_REL + "/stats/total_trans": "2"})
    proc = run(case, "pin")
    want(name, proc, rc=1, needles=["throttled before the pin"])


def case_pin_no_stats(workdir):
    name = "pin-no-stats"
    case = fresh(name, workdir)
    make_sys(case)
    (case / "sys" / POL_REL / "stats/total_trans").unlink()
    proc = run(case, "pin")
    want(name, proc, rc=1, needles=["CONFIG_CPU_FREQ_STAT"])


def case_pin_no_thermal(workdir):
    name = "pin-no-thermal"
    case = fresh(name, workdir)
    make_sys(case)
    shutil.rmtree(case / "sys" / THERM_REL / "thermal_zone0")
    shutil.rmtree(case / "sys" / THERM_REL / "thermal_zone1")
    proc = run(case, "pin")
    want(name, proc, rc=1, needles=["no thermal zone"])


def case_check_good(workdir):
    name = "check-good"
    case = fresh(name, workdir)
    make_sys(case)
    if not pin_ok(name, case):
        return
    proc = run(case, "check")
    want(name, proc, rc=0, needles=[
        "RESULT: PASS",
        "TEMP thermal_zone0 (main0-thermal): 52.0 C, passive trip 95.0 C, "
        "margin 43.0 C",
    ])


def check_fail_case(name, workdir, change, needle):
    case = fresh(name, workdir)
    make_sys(case)
    if not pin_ok(name, case):
        return
    change(case)
    proc = run(case, "check")
    want(name, proc, rc=1, needles=["RESULT: FAIL", needle])


def case_check_trans(workdir):
    check_fail_case("check-trans", workdir,
                    lambda c: w(c / "sys" / POL_REL / "stats/total_trans", "2"),
                    "frequency changed since boot (total_trans 1 -> 2)")


def case_check_time_below(workdir):
    def change(c):
        (c / "sys" / POL_REL / "stats/time_in_state").write_text(
            "200000 0\n400000 0\n600000 0\n800000 0\n"
            "1000000 0\n1250000 130\n1400000 5000\n")
    check_fail_case("check-time-below", workdir, change,
                    "1250 MHz used since boot")


def case_check_throttle_now(workdir):
    check_fail_case("check-throttle-now", workdir,
                    lambda c: w(c / "sys" / CD_REL / "cur_state", "1"),
                    "throttling now")


def case_check_throttled_since(workdir):
    check_fail_case("check-throttled-since", workdir,
                    lambda c: w(c / "sys" / CD_REL / "stats/total_trans", "2"),
                    "throttled since boot (total_trans 0 -> 2)")


def case_check_min(workdir):
    check_fail_case("check-min", workdir,
                    lambda c: w(c / "sys" / POL_REL / "scaling_min_freq", "200000"),
                    "scaling_min_freq 200000 kHz, not 1400000")


def case_check_rpm(workdir):
    check_fail_case("check-rpm", workdir,
                    lambda c: w(c / "sys" / DEV_REL / "2b10000.audio-controller"
                                / "power/control", "auto"),
                    "power/control 'auto', not on")


def case_check_idle(workdir):
    def change(c):
        w(c / "sys/devices/system/cpu/cpu1/cpuidle/state1/name", "cpu-sleep")
    check_fail_case("check-idle", workdir, change, "beyond WFI")


def case_check_zone_off(workdir):
    check_fail_case("check-zone-off", workdir,
                    lambda c: w(c / "sys" / THERM_REL / "thermal_zone1/mode",
                                "disabled"),
                    "the thermal protection is off")


def case_check_no_pin(workdir):
    name = "check-no-pin"
    case = fresh(name, workdir)
    make_sys(case)
    proc = run(case, "check")
    want(name, proc, rc=1, needles=["boot pin: no verdict"])


def case_check_hot_warn(workdir):
    name = "check-hot-warn"
    case = fresh(name, workdir)
    make_sys(case)
    if not pin_ok(name, case):
        return
    w(case / "sys" / THERM_REL / "thermal_zone0/temp", "88000")
    proc = run(case, "check")
    want(name, proc, rc=0, needles=["WARN thermal_zone0", "RESULT: PASS"])


def case_check_governors(workdir):
    name = "check-governors"
    case = fresh(name, workdir)
    make_sys(case)
    if not pin_ok(name, case):
        return
    w(case / "sys" / POL_REL / "scaling_available_governors",
      "performance schedutil")
    proc = run(case, "check")
    want(name, proc, rc=1, needles=["not performance alone"])


def case_watch_good(workdir):
    name = "watch-good"
    case = fresh(name, workdir)
    make_sys(case)
    if not pin_ok(name, case):
        return
    proc = run(case, "watch", "--interval", "0", "--count", "3")
    if not want(name, proc, rc=0, needles=[
        "SUMMARY samples 3, max temperature 52.0 C",
        "RESULT: PASS",
    ]):
        return
    samples = [ln for ln in proc.stdout.splitlines()
               if ln.startswith("SAMPLE ")]
    if len(samples) != 3:
        note(name, proc, "exactly 3 SAMPLE lines, got %d" % len(samples))


def case_watch_throttle(workdir):
    name = "watch-throttle"
    case = fresh(name, workdir)
    make_sys(case)
    if not pin_ok(name, case):
        return
    w(case / "sys" / CD_REL / "cur_state", "1")
    proc = run(case, "watch", "--interval", "0", "--count", "2")
    want(name, proc, rc=1, needles=["samples throttling 2", "RESULT: FAIL"])


def case_usage(workdir):
    name = "usage"
    case = fresh(name, workdir)
    make_sys(case)
    proc = run(case)
    want(name, proc, rc=2)


def bench(case, dt_opp=True, rcs=True, dmesg="<5>cpu-lock: PASS"):
    """board-cpu-check.sh on a fake board root: the overlay's scripts, the case's /sys and /run."""
    broot = case / "root"
    for rel in ("usr/sbin/cpu-lock.sh", "etc/init.d/S01cpu-lock", "etc/init.d/rcS"):
        (broot / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(OVERLAY / rel, broot / rel)
    # cpu-lock.sh reads the case's sysfs through CPULOCK_*; /run is the board root's
    if (case / "run").exists() and not (broot / "run/cpu-lock").exists():
        (broot / "run").mkdir(parents=True, exist_ok=True)
        shutil.copytree(case / "run", broot / "run/cpu-lock")
    if not rcs:
        rc = broot / "etc/init.d/rcS"
        rc.write_text(rc.read_text().replace("S01cpu-lock start", "S01cpu-lock-gone"))
    dt = case / "dt"
    (dt / "opp-table").mkdir(parents=True, exist_ok=True)
    if dt_opp:
        (dt / "opp-table/opp-1400000000").mkdir(exist_ok=True)
    w(case / "dmesg.txt", dmesg)
    env = dict(os.environ, CPULOCK_SYS=str(case / "sys"), CPULOCK_RUN=str(broot / "run/cpu-lock"),
               CPULOCK_KMSG=str(case / "kmsg"), CPUCHECK_ROOT=str(broot), CPUCHECK_DT=str(dt),
               CPUCHECK_DMESG="cat %s" % (case / "dmesg.txt"))
    return subprocess.run(["sh", str(BENCH)], env=env, capture_output=True, text=True)


def case_bench(workdir):
    name = "bench-good"
    case = fresh(name, workdir)
    make_sys(case)
    if pin_ok(name, case):
        want(name, bench(case), rc=0, needles=["PASS 1. the boot's pin: PASS", "2. RESULT: PASS",
                                               "PASS 3. device tree: opp-1400000000", "board-cpu-check: PASS"])
    for name, kwargs, change, needle in (
        ("bench-stock-tree", {"dt_opp": False}, None, "FAIL 3. device tree: no opp-table/opp-1400000000"),
        ("bench-no-rcs", {"rcs": False}, None, "FAIL 3. rcS does not run S01cpu-lock"),
        ("bench-kmsg-fail", {"dmesg": "<3>cpu-lock: FAIL policy0: top OPP 1250000 kHz"}, None,
         "FAIL 1. kernel log: no 'cpu-lock: PASS'"),
        ("bench-throttle", {}, lambda c: w(c / "sys" / CD_REL / "stats/total_trans", "1"),
         "2. FAIL cooling_device0: throttled since boot"),
    ):
        case = fresh(name, workdir)
        make_sys(case)
        if not pin_ok(name, case):
            continue
        if change:
            change(case)
        want(name, bench(case, **kwargs), rc=1, needles=[needle, "board-cpu-check: FAIL"])


def case_only_writer(workdir):
    """Only cpu-lock.sh touches cpufreq in what the image installs: overlays, packages, the daemons."""
    name = "only-writer"
    allowed = {SCRIPT, OVERLAY / "etc/init.d/S01cpu-lock"}
    words = ("cpufreq", "scaling_governor", "scaling_min_freq", "scaling_max_freq", "scaling_setspeed")
    hits = []
    for top in (ROOT / "br2-external", ROOT / "milan-linux", ROOT / "res/rootfs_overlay"):
        for f in sorted(top.rglob("*")):
            if not f.is_file() or f in allowed or f.suffix in (".md", ".png", ".pdf"):
                continue
            try:
                text = f.read_text(errors="ignore")
            except OSError:
                continue
            if any(word in text for word in words):
                hits.append(str(f.relative_to(ROOT)))
    if hits:
        failures.append("%s: cpufreq named outside cpu-lock.sh: %s" % (name, hits))
    # no package of power tuning tools in the image's Buildroot configurations (powertop's
    # auto-tune would set every device's runtime PM back to auto)
    for conf in sorted((ROOT / "br2-external/configs").glob("*_defconfig")):
        if not conf.is_file():
            continue
        for line in conf.read_text().splitlines():
            if line.startswith("BR2_PACKAGE_") and line.endswith("=y") and \
                    any(t in line for t in ("CPUFREQ", "CPUPOWER", "CPULOAD", "POWERTOP", "THERMALD")):
                failures.append("%s: %s: %s" % (name, conf.relative_to(ROOT), line))
    # rcS pins before any other boot step of the fast path, and again after the modules
    rcs = (OVERLAY / "etc/init.d/rcS").read_text()
    fast = rcs.split("provision=/usr/sbin/bridge-provision.sh", 1)[1]
    if fast.index("step ./S01cpu-lock start") > fast.index("step \"$provision\" identity"):
        failures.append("%s: rcS: S01cpu-lock start is not the fast path's first step" % name)
    if fast.index("step ./S01cpu-lock rpm") < fast.index("step ./S11modules start"):
        failures.append("%s: rcS: S01cpu-lock rpm before the modules load" % name)
    if "S01cpu-lock|" not in rcs:
        failures.append("%s: rcS: S01cpu-lock not in the known prefix list (it would force the serial boot)" % name)


CASES = (
    case_pin_good,
    case_pin_no_1400,
    case_pin_governor,
    case_pin_cur_off,
    case_pin_throttled_before,
    case_pin_no_stats,
    case_pin_no_thermal,
    case_check_good,
    case_check_trans,
    case_check_time_below,
    case_check_throttle_now,
    case_check_throttled_since,
    case_check_min,
    case_check_rpm,
    case_check_idle,
    case_check_zone_off,
    case_check_no_pin,
    case_check_hot_warn,
    case_check_governors,
    case_watch_good,
    case_watch_throttle,
    case_usage,
    case_bench,
    case_only_writer,
)


def main():
    if len(sys.argv) != 2:
        print("usage: test-cpu-lock.py WORKDIR", file=sys.stderr)
        return 2
    workdir = Path(sys.argv[1])
    workdir.mkdir(parents=True, exist_ok=True)
    for case_fn in CASES:
        case_fn(workdir)
    assert not failures, failures
    print('PASS cpu-lock.sh: boot pin, board check verdicts (frequency, governor, idle, runtime PM, thermal, '
          'since-boot counters) and soak sampler on a fake sysfs; board-cpu-check.sh; the only cpufreq writer')
    return 0


if __name__ == "__main__":
    sys.exit(main())