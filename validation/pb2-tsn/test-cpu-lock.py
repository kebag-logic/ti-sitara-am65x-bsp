#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fake-sysfs test of cpu-lock.sh: the boot pin, the board check and the soak sampler;
board-cpu-check.sh's verdicts; nothing else in the root file system writes cpufreq.

Usage: python3 validation/pb2-tsn/test-cpu-lock.py WORKDIR

No board: a fake /sys and device tree under WORKDIR stand in for the kernel's.
"""
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OVERLAY = ROOT / "br2-external/board/bb-pocketbeagle2/rootfs-overlay"
# CPULOCK_TEST_SCRIPT: another cpu-lock.sh under test (a break-back run on the old one)
SCRIPT = Path(os.environ.get("CPULOCK_TEST_SCRIPT") or OVERLAY / "usr/sbin/cpu-lock.sh")
BENCH = ROOT / "validation/pb2-tsn/board-cpu-check.sh"

POL_REL = "devices/system/cpu/cpufreq/policy0"
CD_REL = "class/thermal/cooling_device0"
THERM_REL = "class/thermal"
DEV_REL = "bus/platform/devices"
SERIAL = "2800000.serial"
# platform device -> (device tree node, compatible, runtime_status): the data path's, enabled
RPM_DEVICES = {
    "8000000.ethernet": ("bus@f0000/ethernet@8000000", b"ti,am642-cpsw-nuss\0", "active"),
    "2b10000.audio-controller": ("bus@f0000/audio-controller@2b10000", b"ti,am33xx-mcasp-audio\0", "active"),
    "f900000.dwc3-usb": ("bus@f0000/dwc3-usb@f900000", b"ti,am62-usb\0", "active"),
    "31000000.usb": ("bus@f0000/dwc3-usb@f900000/usb@31000000", b"snps,dwc3\0", "active"),
    "485c0100.dma-controller": ("bus@f0000/bus@48000000/dma-controller@485c0100", b"ti,am64-dmss-bcdma\0",
                                "unsupported"),
    "485c0000.dma-controller": ("bus@f0000/bus@48000000/dma-controller@485c0000", b"ti,am64-dmss-pktdma\0",
                                "unsupported"),
}
# disabled in the device tree (itself, or its parent): no device, nothing required
DT_DISABLED = (
    ("bus@f0000/audio-controller@2b20000", b"ti,am33xx-mcasp-audio\0", "disabled"),
    ("bus@f0000/dwc3-usb@f910000", b"ti,am62-usb\0", "disabled"),
    ("bus@f0000/dwc3-usb@f910000/usb@31100000", b"snps,dwc3\0", None),
)

failures = []


def w(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text + "\n")


def r(path):
    """A file's text, stripped; "" when it is missing or not a file."""
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


def link(path, target):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or path.exists():
        path.unlink()
    os.symlink(target, path)


def note(name, proc, expect):
    failures.append("%s: rc %d stdout %r -- expected %s"
                    % (name, proc.returncode, proc.stdout, expect))


def want(name, proc, rc=None, needles=(), absent=()):
    ok = True
    if rc is not None and proc.returncode != rc:
        note(name, proc, "exit code %d" % rc)
        ok = False
    for needle in needles:
        if needle not in proc.stdout:
            note(name, proc, "stdout has %r" % needle)
            ok = False
    for needle in absent:
        if needle in proc.stdout:
            note(name, proc, "stdout without %r" % needle)
            ok = False
    return ok


def make_sys(case, **overrides):
    sysd = case / "sys"
    pol = sysd / POL_REL
    for fname, val in (
        ("scaling_governor", "performance"),
        ("scaling_available_governors", "performance"),
        ("related_cpus", "0 1 2 3"),
        ("cpuinfo_max_freq", "1400000"),
        ("scaling_min_freq", "200000"),
        ("scaling_max_freq", "1400000"),
        ("scaling_cur_freq", "1400000"),
        ("cpuinfo_cur_freq", "1400000"),
    ):
        w(pol / fname, val)
    w(pol / "stats/total_trans", "1")
    tis = pol / "stats/time_in_state"
    tis.write_text("200000 0\n400000 0\n600000 0\n800000 0\n"
                   "1000000 0\n1250000 120\n1400000 5000\n")
    cpu = sysd / "devices/system/cpu"
    for i in range(4):
        c = cpu / ("cpu%d" % i)
        c.mkdir(parents=True, exist_ok=True)
        if i:
            w(c / "online", "1")
        link(c / "cpufreq", "../cpufreq/policy0")
    therm = sysd / THERM_REL
    cd = therm / "cooling_device0"
    w(cd / "type", "cpufreq-cpu0")
    w(cd / "cur_state", "0")
    w(cd / "max_state", "5")
    w(cd / "stats/total_trans", "0")
    for zi, ztype, ztemp in ((0, "main0-thermal", "52000"),
                             (1, "main1-thermal", "51000")):
        z = therm / ("thermal_zone%d" % zi)
        w(z / "type", ztype)
        w(z / "mode", "enabled")
        w(z / "policy", "step_wise")
        w(z / "temp", ztemp)
        w(z / "trip_point_0_type", "passive")
        w(z / "trip_point_0_temp", "95000")
        w(z / "trip_point_1_type", "critical")
        w(z / "trip_point_1_temp", "105000")
        link(z / "cdev0", "../cooling_device0")
        w(z / "cdev0_trip_point", "0")
        w(z / "cdev0_weight", "1")
    dt = case / "dt"
    (dt / "opp-table").mkdir(parents=True, exist_ok=True)
    (dt / "compatible").write_bytes(b"beagle,am62-pocketbeagle2\0ti,am625\0")
    for node, compat, status in DT_DISABLED:
        (dt / node).mkdir(parents=True, exist_ok=True)
        (dt / node / "compatible").write_bytes(compat)
        if status:
            (dt / node / "status").write_bytes(status.encode() + b"\0")
    drv = sysd / "bus/platform/drivers/fake"
    drv.mkdir(parents=True, exist_ok=True)
    dev = sysd / DEV_REL
    for dname, (node, compat, rstat) in RPM_DEVICES.items():
        (dt / node).mkdir(parents=True, exist_ok=True)
        (dt / node / "compatible").write_bytes(compat)
        (dt / node / "status").write_bytes(b"okay\0")
        d = dev / dname
        d.mkdir(parents=True, exist_ok=True)
        link(d / "of_node", dt / node)
        link(d / "driver", drv)
        w(d / "power/control", "auto")
        w(d / "power/runtime_status", rstat)
    (dt / "bus@f0000/serial@2800000").mkdir(parents=True, exist_ok=True)
    (dt / "bus@f0000/serial@2800000/compatible").write_bytes(b"ti,am64-uart\0ns16550a\0")
    ser = dev / SERIAL
    ser.mkdir(parents=True, exist_ok=True)
    link(ser / "of_node", dt / "bus@f0000/serial@2800000")
    w(ser / "power/control", "auto")
    (case / "kmsg").write_text("")
    for rel, val in overrides.items():
        w(sysd / rel, val)


def env_of(case, run_dir=None):
    return dict(os.environ,
                CPULOCK_SYS=str(case / "sys"),
                CPULOCK_RUN=str(run_dir or case / "run"),
                CPULOCK_KMSG=str(case / "kmsg"),
                CPULOCK_DT=str(case / "dt"))


def run(case, *args, run_dir=None):
    """cpu-lock.sh in the case; a run past 30 s (a sampler that never ends) is rc 124."""
    try:
        return subprocess.run(["sh", str(SCRIPT), *args], env=env_of(case, run_dir),
                              capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired as e:
        out = e.stdout.decode(errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        return subprocess.CompletedProcess(e.cmd, 124, out + "\n(timed out)", "")


def kmsg(case):
    return (case / "kmsg").read_text()


def fresh(name, workdir):
    case = workdir / name
    case.mkdir()
    return case


def pin_ok(name, case):
    """The boot's two steps: the pin, then runtime PM after the modules."""
    for step in ("pin", "rpm"):
        proc = run(case, step)
        if proc.returncode != 0:
            note(name, proc, "%s exits 0 (precondition)" % step)
            return False
    return True


def case_pin_good(workdir):
    name = "pin-good"
    case = fresh(name, workdir)
    make_sys(case)
    proc = run(case, "pin")
    if not want(name, proc, rc=0, absent=["FAIL"]):
        return
    if r(case / "run/verdict") != "PASS":
        note(name, proc, "run/verdict is PASS")
    boot = r(case / "run/boot").splitlines()
    for line in ("policy0.total_trans 1",
                 "cooling_device0.total_trans 0",
                 "policy0.time_at_1250000 120"):
        if line not in boot:
            note(name, proc, "run/boot has line %r" % line)
    if "<5>cpu-lock: PASS" not in kmsg(case):
        note(name, proc, "kmsg has '<5>cpu-lock: PASS'")
    dev = case / "sys" / DEV_REL
    for dname in RPM_DEVICES:
        if r(dev / dname / "power/control") != "on":
            note(name, proc, "%s power/control is on" % dname)
    if r(dev / SERIAL / "power/control") != "auto":
        note(name, proc, "%s power/control stays auto" % SERIAL)
    proc = run(case, "rpm")
    want(name + "/rpm", proc, rc=0, absent=["FAIL", "f910000", "31100000", "2b20000"], needles=[
        "RPM 8000000.ethernet (ti,am642-cpsw-nuss): control on, active",
        "RPM 485c0000.dma-controller (ti,am64-dmss-pktdma): control on, unsupported"])
    if len([ln for ln in proc.stdout.splitlines() if ln.startswith("RPM ")]) != len(RPM_DEVICES):
        note(name + "/rpm", proc, "one RPM line per enabled data-path node")
    if r(case / "run/rpm-verdict") != "PASS":
        note(name + "/rpm", proc, "run/rpm-verdict is PASS")


def pin_fail_case(name, workdir, change, needle, step="pin"):
    """A boot step that must FAIL: the reason printed and in the kernel log at error level, no PASS there."""
    case = fresh(name, workdir)
    make_sys(case)
    if step == "rpm" and run(case, "pin").returncode != 0:
        failures.append("%s: pin fails (precondition)" % name)
        return
    (case / "kmsg").write_text("")
    change(case)
    proc = run(case, step)
    want(name, proc, rc=1, needles=[needle])
    log = kmsg(case)
    if "<3>cpu-lock: %s: FAIL" % step not in log or "<5>cpu-lock: PASS" in log:
        note(name, proc, "kmsg with <3> FAIL lines and no <5> PASS, got %r" % log)
    verdict = case / "run" / ("verdict" if step == "pin" else "rpm-verdict")
    if not r(verdict).startswith("FAIL"):
        note(name, proc, "%s starts with FAIL" % verdict.name)


def rm(rel):
    def change(c):
        p = c / "sys" / rel
        shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()
    return change


def put(rel, val):
    return lambda c: w(c / "sys" / rel, val)


PIN_FAILS = (
    ("pin-no-1400", put(POL_REL + "/cpuinfo_max_freq", "1250000"), "FAIL policy0: top OPP 1250000 kHz"),
    ("pin-governor", put(POL_REL + "/scaling_governor", "schedutil"), "governor 'schedutil', not performance"),
    ("pin-cur-off", put(POL_REL + "/scaling_cur_freq", "1250000"), "scaling_cur_freq '1250000' kHz, not 1400000"),
    ("pin-throttled-before", put(CD_REL + "/stats/total_trans", "2"),
     "cooling_device0 (cpufreq-cpu0): throttled since boot (stats/total_trans 2)"),
    ("pin-no-stats", rm(POL_REL + "/stats/total_trans"), "stats/total_trans '' (CONFIG_CPU_FREQ_STAT)"),
    ("pin-empty-trans", put(POL_REL + "/stats/total_trans", ""), "stats/total_trans '' (CONFIG_CPU_FREQ_STAT)"),
    ("pin-no-time-in-state", rm(POL_REL + "/stats/time_in_state"), "no stats/time_in_state"),
    ("pin-tis-dup", put(POL_REL + "/stats/time_in_state", "1250000 1\n1250000 1\n1400000 9"),
     "time_in_state lists 1250000 twice"),
    ("pin-tis-bad", put(POL_REL + "/stats/time_in_state", "1250000 x\n1400000 9"), "time_in_state row '1250000 x"),
    ("pin-tis-no-top", put(POL_REL + "/stats/time_in_state", "1250000 1"), "time_in_state has no 1400000 row"),
    ("pin-tis-no-lower", put(POL_REL + "/stats/time_in_state", "1400000 9"), "no OPP below 1400 MHz"),
    ("pin-no-zones", lambda c: (rm(THERM_REL + "/thermal_zone0")(c), rm(THERM_REL + "/thermal_zone1")(c)),
     "main0-thermal: no thermal zone"),
    ("pin-missing-zone", rm(THERM_REL + "/thermal_zone1"), "main1-thermal: no thermal zone"),
    ("pin-passive-115", put(THERM_REL + "/thermal_zone0/trip_point_0_temp", "115000"),
     "passive trip 0 at '115000'"),
    ("pin-no-critical", put(THERM_REL + "/thermal_zone1/trip_point_1_type", "hot"),
     "thermal_zone1 (main1-thermal): no critical trip"),
    # the boot loader sets the critical trip by temperature grade: 95, 105 or 125 C, one value per chip
    ("pin-critical-115", lambda c: (put(THERM_REL + "/thermal_zone0/trip_point_1_temp", "115000")(c),
                                    put(THERM_REL + "/thermal_zone1/trip_point_1_temp", "115000")(c)),
     "critical trip 1 at '115000': not a temperature grade's"),
    ("pin-critical-mixed", put(THERM_REL + "/thermal_zone1/trip_point_1_temp", "125000"),
     "critical trip 125.0 C, the other zone's 105.0 C: one chip, one grade"),
    ("pin-critical-two", lambda c: (put(THERM_REL + "/thermal_zone0/trip_point_2_type", "critical")(c),
                                    put(THERM_REL + "/thermal_zone0/trip_point_2_temp", "105000")(c)),
     "a second critical trip (2)"),
    ("pin-zone-policy", put(THERM_REL + "/thermal_zone1/policy", "power_allocator"), "not step_wise"),
    ("pin-no-cooler", rm(CD_REL), "0 cooling devices of type cpufreq-cpu0, not 1"),
    ("pin-cooler-max-0", put(CD_REL + "/max_state", "0"), "max_state '0': no lower state"),
    ("pin-cooler-unbound", put(THERM_REL + "/thermal_zone0/cdev0_trip_point", "1"),
     "thermal_zone0 (main0-thermal): cooling_device0 not bound to the passive trip"),
    ("pin-cooler-no-link", rm(THERM_REL + "/thermal_zone1/cdev0"),
     "thermal_zone1 (main1-thermal): cooling_device0 not bound to the passive trip"),
    ("pin-cooler-stats", rm(CD_REL + "/stats/total_trans"), "(CONFIG_THERMAL_STATISTICS)"),
    ("pin-cpu3-gone", rm("devices/system/cpu/cpu3"), "FAIL cpu3: missing"),
    ("pin-cpu2-offline", put("devices/system/cpu/cpu2/online", "0"), "FAIL cpu2: offline"),
    ("pin-related", put(POL_REL + "/related_cpus", "0 1"), "related_cpus '0 1', not 0 1 2 3"),
    ("pin-two-policies", lambda c: (put("devices/system/cpu/cpufreq/policy1/related_cpus", "1")(c),
                                    link(c / "sys/devices/system/cpu/cpu1/cpufreq", "../cpufreq/policy1")),
     "FAIL cpu1: not on policy0"),
)


def case_pin_fails(workdir):
    for name, change, needle in PIN_FAILS:
        pin_fail_case(name, workdir, change, needle)


def unwritable(name, workdir, setup, needle):
    """The run directory unusable: the pin still FAILs loudly (kernel log, exit 1), never a PASS."""
    case = fresh(name, workdir)
    make_sys(case)
    run_dir = setup(case)
    proc = run(case, "pin", run_dir=run_dir)
    want(name, proc, rc=1, needles=[needle])
    log = kmsg(case)
    if "<3>cpu-lock: pin: FAIL" not in log or "<5>" in log:
        note(name, proc, "kmsg with <3> FAIL lines and no <5>, got %r" % log)


def case_publish(workdir):
    def regular(c):
        w(c / "runfile", "x")
        return c / "runfile"

    def boot_dir(c):
        (c / "run/boot").mkdir(parents=True)
        return c / "run"

    unwritable("pin-run-is-file", workdir, regular, "FAIL cannot use")
    unwritable("pin-boot-is-dir", workdir, boot_dir, "FAIL the boot counters in")
    if os.geteuid() != 0:       # root writes through a read-only mode
        def readonly(c):
            (c / "ro").mkdir()
            (c / "ro").chmod(0o555)
            return c / "ro"
        unwritable("pin-run-readonly", workdir, readonly, "FAIL cannot use")
        (workdir / "pin-run-readonly/ro").chmod(0o755)


RPM_FAILS = (
    ("rpm-missing", rm(DEV_REL + "/2b10000.audio-controller"),
     "RPM audio-controller@2b10000 (ti,am33xx-mcasp-audio): enabled in the device tree, no device"),
    ("rpm-unbound", rm(DEV_REL + "/31000000.usb/driver"), "RPM 31000000.usb (snps,dwc3): no driver bound"),
    ("rpm-empty-status", put(DEV_REL + "/f900000.dwc3-usb/power/runtime_status", ""),
     "RPM f900000.dwc3-usb (ti,am62-usb): runtime_status '', not active"),
    ("rpm-no-status", rm(DEV_REL + "/485c0100.dma-controller/power/runtime_status"),
     "RPM 485c0100.dma-controller (ti,am64-dmss-bcdma): runtime_status ''"),
    ("rpm-suspended", put(DEV_REL + "/31000000.usb/power/runtime_status", "suspended"),
     "runtime_status 'suspended', not active"),
    ("rpm-unsupported-cpsw", put(DEV_REL + "/8000000.ethernet/power/runtime_status", "unsupported"),
     "RPM 8000000.ethernet (ti,am642-cpsw-nuss): runtime_status 'unsupported', not active"),
    ("rpm-no-dt", lambda c: shutil.rmtree(c / "dt"), "no data-path node enabled"),
)


def case_rpm_fails(workdir):
    for name, change, needle in RPM_FAILS:
        pin_fail_case(name, workdir, change, needle, step="rpm")


def case_check_good(workdir):
    name = "check-good"
    case = fresh(name, workdir)
    make_sys(case)
    if not pin_ok(name, case):
        return
    proc = run(case, "check")
    want(name, proc, rc=0, needles=[
        "RESULT: PASS",
        "PASS boot verdict: PASS", "PASS boot rpm-verdict: PASS",
        "TEMP thermal_zone0 (main0-thermal): 52.0 C, passive trip 95.0 C, margin 43.0 C",
        "TEMP thermal_zone1 (main1-thermal): 51.0 C",
    ], absent=["FAIL"])


def check_fail_case(name, workdir, change, needle):
    case = fresh(name, workdir)
    make_sys(case)
    if not pin_ok(name, case):
        return
    change(case)
    proc = run(case, "check")
    want(name, proc, rc=1, needles=["RESULT: FAIL", needle])


def truncate_boot(c):
    (c / "run/boot").write_text("policy0.total_trans 1\n")
    w(c / "sys" / POL_REL / "stats/total_trans", "3")


def new_cooler(c):
    shutil.rmtree(c / "sys" / CD_REL)
    cd = c / "sys" / THERM_REL / "cooling_device1"
    for f, v in (("type", "cpufreq-cpu0"), ("cur_state", "0"), ("max_state", "5"), ("stats/total_trans", "2")):
        w(cd / f, v)
    for z in ("thermal_zone0", "thermal_zone1"):
        link(c / "sys" / THERM_REL / z / "cdev0", "../cooling_device1")


CHECK_FAILS = (
    ("check-trans", put(POL_REL + "/stats/total_trans", "2"), "frequency changed since boot (total_trans 1 -> 2)"),
    ("check-time-below", put(POL_REL + "/stats/time_in_state", "200000 0\n400000 0\n600000 0\n800000 0\n"
                             "1000000 0\n1250000 130\n1400000 5000"), "1250 MHz used since boot"),
    ("check-throttle-now", put(CD_REL + "/cur_state", "1"), "throttling now"),
    ("check-throttled-since", put(CD_REL + "/stats/total_trans", "2"), "throttled since boot (total_trans 0 -> 2)"),
    ("check-cooler-restored", new_cooler, "counter set changed since boot: cooling_device0.total_trans "
                                          "cooling_device1.total_trans"),
    ("check-boot-truncated", truncate_boot, "boot counters (%s): no policy0.time_at_ counter"),
    ("check-boot-malformed", lambda c: (c / "run/boot").write_text("policy0.total_trans\n"),
     "malformed line 'policy0.total_trans"),
    ("check-boot-gone", lambda c: (c / "run/boot").unlink(missing_ok=True), "no boot counters"),
    ("check-min", put(POL_REL + "/scaling_min_freq", "200000"), "scaling_min_freq '200000' kHz, not 1400000"),
    ("check-rpm-late-auto", put(DEV_REL + "/2b10000.audio-controller/power/control", "auto"),
     "power/control 'auto', not on"),
    ("check-no-rpm-verdict", lambda c: (c / "run/rpm-verdict").unlink(missing_ok=True), "FAIL boot: no"),
    ("check-idle", put("devices/system/cpu/cpu1/cpuidle/state1/name", "cpu-sleep"), "beyond WFI"),
    ("check-zone-off", put(THERM_REL + "/thermal_zone1/mode", "disabled"), "the thermal protection is off"),
    ("check-governors", put(POL_REL + "/scaling_available_governors", "performance schedutil"),
     "not performance alone"),
    ("check-cpu3-gone", rm("devices/system/cpu/cpu3"), "FAIL cpu3: missing"),
)


def case_check_fails(workdir):
    for name, change, needle in CHECK_FAILS:
        if "%s" in needle:
            needle = needle % (workdir / name / "run/boot")
        check_fail_case(name, workdir, change, needle)


def case_check_no_pin(workdir):
    name = "check-no-pin"
    case = fresh(name, workdir)
    make_sys(case)
    proc = run(case, "check")
    want(name, proc, rc=1, needles=["FAIL boot: no %s/verdict" % (case / "run"), "no boot counters"])


def case_critical_grades(workdir):
    """The live critical trip a temperature grade gives (U-Boot's fixup): the pin, rpm, check, watch and the bench pass."""
    for crit, grade, extra in (("125000", "automotive", None), ("95000", "commercial", "WARN thermal_zone0"),
                               ("105000", "industrial", None)):
        name = "critical-%s" % crit
        case = fresh(name, workdir)
        make_sys(case)
        for z in ("thermal_zone0", "thermal_zone1"):
            w(case / "sys" / THERM_REL / z / "trip_point_1_temp", crit)
        proc = run(case, "pin")
        needles = ["TRIP thermal_zone0 (main0-thermal): critical %d.0 C (%s temperature grade)" % (int(crit) // 1000, grade),
                   "TRIP thermal_zone1 (main1-thermal)"] + ([extra] if extra else [])
        if not want(name + "/pin", proc, rc=0, needles=needles, absent=["FAIL"]) or not pin_ok(name, case):
            continue
        want(name + "/check", run(case, "check"), rc=0, needles=["RESULT: PASS"] + needles)
        want(name + "/watch", run(case, "watch", "--interval", "0", "--count", "2"), rc=0, needles=["RESULT: PASS"])
        want(name + "/bench", bench(case), rc=0, needles=["board-cpu-check: PASS"])


def case_check_hot_warn(workdir):
    name = "check-hot-warn"
    case = fresh(name, workdir)
    make_sys(case)
    if not pin_ok(name, case):
        return
    w(case / "sys" / THERM_REL / "thermal_zone0/temp", "88000")
    proc = run(case, "check")
    want(name, proc, rc=0, needles=["WARN thermal_zone0", "RESULT: PASS"])


def case_watch_good(workdir):
    name = "watch-good"
    case = fresh(name, workdir)
    make_sys(case)
    if not pin_ok(name, case):
        return
    proc = run(case, "watch", "--interval", "0", "--count", "3")
    if not want(name, proc, rc=0, needles=[
        "SUMMARY samples 3 of 3, from ",
        "max temperature 52.0 C, samples off 1400 MHz 0, samples throttling 0, samples incomplete 0",
        "RESULT: PASS",
    ]):
        return
    samples = [ln for ln in proc.stdout.splitlines() if ln.startswith("SAMPLE ")]
    if len(samples) != 3:
        note(name, proc, "exactly 3 SAMPLE lines, got %d" % len(samples))
    if proc.stdout.count("RESULT: ") != 1:
        note(name, proc, "one RESULT line for the whole run")


def watch_fail(name, workdir, change, args, needles):
    case = fresh(name, workdir)
    make_sys(case)
    if not pin_ok(name, case):
        return
    change(case)
    want(name, run(case, "watch", *args), rc=1, needles=needles + ["RESULT: FAIL"])


def case_watch_fails(workdir):
    quick = ("--interval", "0", "--count", "2")
    watch_fail("watch-throttle", workdir, put(CD_REL + "/cur_state", "1"), quick,
               ["samples throttling 2", "FAIL 2 sample(s) with a cooling device throttling"])
    watch_fail("watch-trans", workdir, put(CD_REL + "/stats/total_trans", "1"), quick,
               ["samples throttling 2", "throttled since boot (total_trans 0 -> 1)"])
    watch_fail("watch-no-temp", workdir, rm(THERM_REL + "/thermal_zone0/temp"), quick,
               ["main0-thermal=?", "samples incomplete 2", "FAIL 2 sample(s) with a CPU, zone or cooling device"])
    watch_fail("watch-no-cpu-freq", workdir, rm(POL_REL + "/scaling_cur_freq"), quick,
               ["cpu0=?", "samples incomplete 2"])


def case_watch_term(workdir):
    """TERM after the first sample: the run is not the requested one, a FAIL."""
    name = "watch-term"
    case = fresh(name, workdir)
    make_sys(case)
    if not pin_ok(name, case):
        return
    p = subprocess.Popen(["sh", str(SCRIPT), "watch", "--interval", "2", "--count", "5"], env=env_of(case),
                         stdout=subprocess.PIPE, text=True)
    first = p.stdout.readline()
    p.send_signal(signal.SIGTERM)
    try:
        out, _ = p.communicate(timeout=30)
    except subprocess.TimeoutExpired:
        p.kill()
        out = p.communicate()[0] + "\n(timed out)"
    proc = subprocess.CompletedProcess(p.args, p.returncode, first + out, "")
    want(name, proc, rc=1, needles=["SUMMARY samples 1 of 5", "FAIL interrupted after 1 of 5 samples"])


def case_usage(workdir):
    name = "usage"
    case = fresh(name, workdir)
    make_sys(case)
    for args in ((), ("watch",), ("watch", "--count", "-1"), ("watch", "--count", "0"),
                 ("watch", "--count", "3", "--interval", "-1"), ("watch", "--count"),
                 ("watch", "--count", "x"), ("watch", "--count", "2", "--bogus", "1")):
        proc = run(case, *args)
        want("%s %s" % (name, " ".join(args)), proc, rc=2)


def bench(case, dt_opp=True, rcs=True, dmesg="<5>cpu-lock: PASS"):
    """board-cpu-check.sh on a fake board root: the overlay's scripts, the case's /sys, /run and device tree."""
    broot = case / "root"
    for rel in ("usr/sbin/cpu-lock.sh", "etc/init.d/S01cpu-lock", "etc/init.d/rcS"):
        (broot / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(SCRIPT if rel.endswith("cpu-lock.sh") else OVERLAY / rel, broot / rel)
        (broot / rel).chmod(0o755)
    if (case / "run").exists() and not (broot / "run/cpu-lock").exists():
        (broot / "run").mkdir(parents=True, exist_ok=True)
        shutil.copytree(case / "run", broot / "run/cpu-lock")
    if not rcs:
        rc = broot / "etc/init.d/rcS"
        rc.write_text(rc.read_text().replace("S01cpu-lock start", "S01cpu-lock-gone"))
    dt = case / "dt"
    if dt_opp:
        (dt / "opp-table/opp-1400000000").mkdir(exist_ok=True)
    w(case / "dmesg.txt", dmesg)
    env = dict(env_of(case, broot / "run/cpu-lock"), CPUCHECK_ROOT=str(broot), CPUCHECK_DT=str(dt),
               CPUCHECK_DMESG="cat %s" % (case / "dmesg.txt"))
    return subprocess.run(["sh", str(BENCH)], env=env, capture_output=True, text=True, timeout=60)


def case_bench(workdir):
    name = "bench-good"
    case = fresh(name, workdir)
    make_sys(case)
    if pin_ok(name, case):
        want(name, bench(case), rc=0, needles=["PASS 1. the boot's verdict: PASS", "PASS 1. the boot's rpm-verdict: PASS",
                                               "2. RESULT: PASS", "PASS 3. device tree: opp-1400000000",
                                               "PASS 3. rcS runs S01cpu-lock rpm", "board-cpu-check: PASS"])
    for name, kwargs, change, needle in (
        ("bench-stock-tree", {"dt_opp": False}, None, "FAIL 3. device tree: no opp-table/opp-1400000000"),
        ("bench-no-rcs", {"rcs": False}, None, "FAIL 3. rcS does not run S01cpu-lock start"),
        ("bench-kmsg-fail", {"dmesg": "<3>cpu-lock: FAIL policy0: top OPP 1250000 kHz"}, None,
         "FAIL 1. kernel log: no 'cpu-lock: PASS'"),
        ("bench-throttle", {}, put(CD_REL + "/stats/total_trans", "1"),
         "2. FAIL cooling_device0 (cpufreq-cpu0): throttled since boot"),
        ("bench-no-rpm", {}, lambda c: (c / "run/rpm-verdict").unlink(missing_ok=True), "FAIL 1. the boot's rpm-verdict: none"),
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
    allowed = {OVERLAY / "usr/sbin/cpu-lock.sh", OVERLAY / "etc/init.d/S01cpu-lock"}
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
    case_pin_fails,
    case_publish,
    case_rpm_fails,
    case_check_good,
    case_check_fails,
    case_check_no_pin,
    case_check_hot_warn,
    case_critical_grades,
    case_watch_good,
    case_watch_fails,
    case_watch_term,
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
    print('PASS cpu-lock.sh: boot pin and its publication, runtime PM by device tree inventory, board check '
          '(CPUs, governor, idle, statistics, thermal zones and cooler, since-boot counters) and soak sampler on a '
          'fake sysfs; board-cpu-check.sh; the only cpufreq writer')
    return 0


if __name__ == "__main__":
    sys.exit(main())