#!/usr/bin/env python3
# Production builder regression using fake configfs, without device access.
# Usage: BSP_ROOT=/path/to/bsp python3 test-gadget.py --out NEW_DIRECTORY [--shell "busybox sh"]
# Requires Python and sh; retains builder.sh, operations.log, configfs.json
# and the two fresh-image runs (fresh-1, fresh-2, fresh-state).
# Only scratch files are changed; no root privileges are needed.

"""Unprivileged regression: run the production builder against a fake configfs, never /sys.
Scratch output is retained for review; no privileged commands or cleanup.
"""
import argparse
import json
import os
import re
import shlex
import shutil
from pathlib import Path
import subprocess

# The shell the builder runs under (--shell): the board's /bin/sh is bash; a
# busybox shell also gets busybox's applets first in PATH, as on a busybox image.
SHELL = ["sh"]
SHELL_PATH = None


PROFILE = "br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/uac2-milan.env"
PROVISIONED = dict(TDM8_SERIAL="fixture-device", TDM8_USB0_IP="192.0.2.2/24",
                   TDM8_ECM_DEV_ADDR="02:00:00:00:00:01", TDM8_ECM_HOST_ADDR="02:00:00:00:00:02")


def shell_env(env):
    if SHELL_PATH:
        env["PATH"] = SHELL_PATH + os.pathsep + env.get("PATH", "")
    return env


def run_builder(bsp_root, out, identity, stderr=None, profile=None, trace=False):
    """Run gadget-up against a fake configfs in OUT; return the gadget, its files, the log and the env."""
    out.mkdir(parents=True)
    script = (bsp_root / "br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh").read_text()
    script = script.replace("/usr/sbin/usb-net-priority.sh", "usb_priority")
    overlay = bsp_root / "br2-external/board/common/rootfs-overlay"
    release = out / "os-release"
    release.write_text(f'VERSION_ID="{(bsp_root / "VERSION").read_text().strip()}"\n')
    script = script.replace("/etc/os-release", str(release))
    script = script.replace("/usr/sbin/usb-bcd-device", str(overlay / "usr/sbin/usb-bcd-device"))
    # Replace every kernel/runtime path before execution. Only regular files exist.
    script = script.replace("/sys/", str(out / "sys") + "/")
    script = script.replace("/proc/", str(out / "proc") + "/")
    script = script.replace("/run/", str(out / "run") + "/")
    assert "/sys/" not in script.replace(str(out / "sys") + "/", "")
    prelude = r'''
    # configfs creates attributes automatically; emulate only those used here.
    mkdir() {
        command mkdir "$@"
        for arg do
            case "$arg" in
            */usb_gadget/g)
                command mkdir -p "$arg/os_desc"
                : > "$arg/os_desc/use_ms_os_20" ;;
            */functions/ncm.usb0)
                command mkdir -p "$arg/os_desc/interface.ncm"
                : > "$arg/ifname"
                [ -n "${FAKE_NO_BULK_MBPS:-}" ] || echo 50 > "$arg/bulk_mbps"
                printf '5\n' > "$arg/qmult"  # u_ether's QMULT_DEFAULT
                # a kernel without the NCM interface string patch lacks if_ctrl_name
                [ -n "${FAKE_NO_IF_CTRL_NAME:-}" ] || : > "$arg/if_ctrl_name" ;;
            */functions/rndis.usb0)
                command mkdir -p "$arg/os_desc/interface.rndis"
                : > "$arg/ifname"
                [ -n "${FAKE_NO_BULK_MBPS:-}" ] || echo 50 > "$arg/bulk_mbps"
                printf '5\n' > "$arg/qmult"
                # f_rndis's IAD class triple, as its configfs shows it
                printf '02\n' > "$arg/class"
                printf '06\n' > "$arg/subclass"
                printf '00\n' > "$arg/protocol" ;;
            */functions/uac2.0)
                for attr in c_sync fb_max req_number p_hs_bint c_hs_bint function_name \
                            c_terminal_type p_terminal_type; do
                    : > "$arg/$attr"
                done
                # the names patch (uac2-patches/0008) and the ios profile's knob (0009)
                for attr in p_ot_name p_ch_names c_ch_names clk_set_cur; do
                    : > "$arg/$attr"
                done
                # a kernel without the capture request count patch lacks c_req_number
                [ -n "${FAKE_NO_C_REQ_NUMBER:-}" ] || : > "$arg/c_req_number" ;;
            esac
        done
    }
    echo() {
        if [ "$*" = fixture-udc ]; then
            for fake_net in "$G/functions/ncm.usb0" "$G/functions/rndis.usb0"; do
                [ -f "$fake_net/ifname" ] || continue
                printf 'bcdDevice before UDC bind: %s\n' "$(cat "$G/bcdDevice")" >> "$TEST_LOG"
                # u_ether requires exactly one %d in a requested name template.
                [ "$(cat "$fake_net/ifname")" = 'usb%d' ] || exit 77
                printf 'usb0\n' > "$fake_net/ifname"
            done
        fi
        command echo "$@"
    }
    ln() { echo "$*" >> "$TEST_LOG"; command ln "$@"; }
    usb_priority() { echo "priority $*" >> "$TEST_LOG"; }
    ip() { echo "ip $*" >> "$TEST_LOG"; }
    modprobe() { :; }
    mount() { :; }
    udevadm() { :; }
    gadget_down() { :; }
    card_rename() { :; }
    '''
    # Override helpers immediately before dispatch; no gadget teardown is executed.
    script = script.replace('case "${1:-status}" in', prelude + '\ncase "${1:-status}" in')
    (out / "proc").mkdir()
    (out / "proc/mounts").write_text("")
    (out / "builder.sh").write_text(script)
    env = {k: v for k, v in os.environ.items() if not k.startswith("TDM8_")}
    env.update(identity, TDM8_ENV=str(profile or bsp_root / PROFILE), TDM8_UDC="fixture-udc",
               TEST_LOG=str(out / "operations.log"),
               TDM8_ENTITY_CONF=str(bsp_root / "milan-linux/config/entity.conf"))
    shell_env(env)
    # every write(2) of the run, with the path it went to: the channel names must be one each
    strace = ["strace", "-f", "-qq", "-y", "-s", "8192", "-e", "trace=write", "-o", str(out / "writes.log")] if trace else []
    subprocess.run(strace + SHELL + [str(out / "builder.sh"), "gadget-up"], env=env, check=True, stderr=stderr, text=True)
    gadget_dir = out / "sys/kernel/config/usb_gadget/g"
    files = {str(p.relative_to(gadget_dir)): p.read_text().strip() for p in gadget_dir.rglob("*")
             if p.is_file() and not p.is_symlink()}
    return gadget_dir, files, (out / "operations.log").read_text(), env


def check_fresh(bsp_root, out):
    """The shipped profile alone: a generated serial, kept across runs; stable derived MACs; usb0 up."""
    state = out / "fresh-state"
    state.mkdir()
    # the image's layout: the state directory is a link into a data partition not yet holding it
    link = state / "milan"
    link.symlink_to(state / "data" / "milan")
    runs = []
    for k in (1, 2):
        _, files, log, _ = run_builder(bsp_root, out / f"fresh-{k}", dict(TDM8_STATE_DIR=str(link)))
        runs.append((files, log))
    serials = [f["strings/0x409/serialnumber"] for f, _ in runs]
    model = dict(line.split("=", 1) for line in (bsp_root / "milan-linux/config/entity.conf").read_text().splitlines() if line and not line.startswith("#"))["entity_model_id"][2:].upper()
    assert re.fullmatch(model + r"-[0-9A-F]{12}", serials[0]), serials[0]
    assert serials[0] == serials[1], serials
    for role in ("dev_addr", "host_addr"):
        macs = [f["functions/ncm.usb0/" + role] for f, _ in runs]
        assert re.fullmatch(r"02(:[0-9a-f]{2}){5}", macs[0]), macs[0]
        assert macs[0] == macs[1], macs
    assert runs[0][0]["functions/ncm.usb0/dev_addr"] != runs[0][0]["functions/ncm.usb0/host_addr"]
    for _, log in runs:
        assert "ip link set usb0 up" in log, log
        assert "ip addr add" not in log, log
    print("PASS: the shipped profile alone enumerates, with a kept serial, stable MACs and usb0 up")


def check_unnamed_kernel(bsp_root, out):
    """A kernel without the NCM interface string attribute: the builder stops before it binds the gadget."""
    run = out / "no-if-ctrl-name"
    try:
        run_builder(bsp_root, run, dict(PROVISIONED, FAKE_NO_IF_CTRL_NAME="1"), stderr=subprocess.PIPE)
    except subprocess.CalledProcessError as error:
        assert "if_ctrl_name" in error.stderr, error.stderr
        assert not (run / "sys/kernel/config/usb_gadget/g/UDC").exists()
        print("PASS: a kernel without the NCM interface string attribute stops the builder before it binds")
        return
    raise AssertionError("the gadget was bound with the kernel's default NCM interface string")


def check_out_requests_kernel(bsp_root, out):
    """A kernel without f_uac2's c_req_number: the builder stops before it binds the gadget."""
    run = out / "no-c-req-number"
    try:
        run_builder(bsp_root, run, dict(PROVISIONED, FAKE_NO_C_REQ_NUMBER="1"), stderr=subprocess.PIPE)
    except subprocess.CalledProcessError as error:
        assert "c_req_number" in error.stderr, error.stderr
        assert not (run / "sys/kernel/config/usb_gadget/g/UDC").exists()
        print("PASS: a kernel without f_uac2's capture request count stops the builder before it binds")
        return
    raise AssertionError("the gadget was bound with the OUT endpoint's requests at req_number")


def names(prefix, first, last):
    return "\n".join(f"{prefix} {c:02}" for c in range(first, last + 1))


def check_ios_profile(bsp_root, out):
    """TDM8_USB_PROFILE=ios: front left/right on the first host -> board channels, SET_CUR accepted, and
    f_uac2's channel names only for the 30 channels without a location (it refuses any other count).
    The profile is 32 x 32 too."""
    profile = out / "ios.env"
    # set as local.env sets it: before the profile's own rules
    profile.write_text("TDM8_USB_PROFILE=ios\n" + (bsp_root / PROFILE).read_text())
    _, files, _, _ = run_builder(bsp_root, out / "ios", PROVISIONED, profile=profile)
    uac2 = "functions/uac2.0/"
    assert files[uac2 + "c_chmask"] == "0x3", files[uac2 + "c_chmask"]
    assert files[uac2 + "c_channels"] == "32", files[uac2 + "c_channels"]
    assert files[uac2 + "clk_set_cur"] == "1", files[uac2 + "clk_set_cur"]
    assert files[uac2 + "c_ch_names"] == names("AVB Out", 3, 32), files[uac2 + "c_ch_names"]
    assert files[uac2 + "p_chmask"] == "0" and files[uac2 + "p_ch_names"] == names("AVB In", 1, 32)
    assert files[uac2 + "p_channels"] == "32", files[uac2 + "p_channels"]
    assert files["UDC"] == "fixture-udc"
    print("PASS: the ios profile locates host -> board channels 1-2, accepts SET_CUR, names channels 3-32, "
          "keeps 32 x 32")


def check_one_write(out, files):
    """Each channel-name list reaches configfs in one write(2) (the 4.0.2-rc0 bug: a line at a time)."""
    if not shutil.which("strace"):
        print("SKIP: one write per channel-name list (no strace)")
        return
    log = (out / "writes.log").read_text()
    for attr in ("p_ch_names", "c_ch_names"):
        writes = [l for l in log.splitlines() if re.search(r"write\(\d+</[^>]*/functions/uac2\.0/" + attr + ">", l)]
        assert len(writes) == 1, (attr, writes)
        count = int(writes[0].rsplit("=", 1)[1])
        assert count == len(files["functions/uac2.0/" + attr]) + 1, (attr, count)
    print("PASS: each channel-name list reaches configfs in one write")


def check_owner_loopback_setting(bsp_root, out):
    """An owner's local.env from 4.0.3 may still set TDM8_LOOPBACK_CHANNELS: the USB loopback is gone, the
    setting changes nothing, and the gadget is 32 x 32."""
    profile = out / "oldloop.env"
    profile.write_text("TDM8_LOOPBACK_CHANNELS=2\n" + (bsp_root / PROFILE).read_text())
    _, files, _, _ = run_builder(bsp_root, out / "oldloop", PROVISIONED, profile=profile)
    uac2 = "functions/uac2.0/"
    assert files[uac2 + "p_channels"] == "32" and files[uac2 + "p_ch_names"] == names("AVB In", 1, 32)
    assert files[uac2 + "c_channels"] == "32" and files[uac2 + "c_ch_names"] == names("AVB Out", 1, 32)
    print("PASS: a 4.0.3 TDM8_LOOPBACK_CHANNELS=2 left in the owner's settings still builds 32 x 32")


def model_names(inputs_extra=(), outputs_extra=()):
    """A model's cluster-names file: each stream port's 8 names then its two loopback clusters', the last
    port's other clusters between them."""
    lines = []
    for prefix, loop, extra in (("In", "Loop In", inputs_extra), ("Out", "Loop Out", outputs_extra)):
        for port in range(4):
            lines += [f"{prefix} {8 * port + c}" for c in range(1, 9)]
            lines += list(extra) if port == 3 else []
            lines += [f"{loop} {port} A", f"{loop} {port} B"]
    return lines


def check_pb2_cluster_names(bsp_root, out):
    """The PocketBeagle 2's cluster names: per stream port 8 names and the stream-port loopback's two, inputs
    then outputs, 80 lines. The host's channels take the 32 + 32 that are theirs, a controller's renames
    included, and none of the loopback's; an empty line keeps the default. The ios profile reads it too."""
    cf = out / "pb2-cluster-names"
    lines = model_names()
    assert len(lines) == 80
    lines[lines.index("In 9")] = "Desk return"
    lines[lines.index("Out 32")] = ""
    cf.write_text("\n".join(lines) + "\n")
    profile = out / "pb2.env"
    profile.write_text((bsp_root / PROFILE).read_text() + f"TDM8_CHANNEL_NAMES_FILE={cf}\n")
    _, files, _, _ = run_builder(bsp_root, out / "pb2", PROVISIONED, profile=profile)
    uac2 = "functions/uac2.0/"
    want_p = [f"In {c}" for c in range(1, 33)]
    want_p[8] = "Desk return"
    want_c = [f"Out {c}" for c in range(1, 32)] + ["AVB Out 32"]
    assert files[uac2 + "p_channels"] == "32" and files[uac2 + "c_channels"] == "32"
    assert files[uac2 + "p_ch_names"] == "\n".join(want_p), files[uac2 + "p_ch_names"]
    assert files[uac2 + "c_ch_names"] == "\n".join(want_c), files[uac2 + "c_ch_names"]
    ios = out / "pb2-ios.env"
    ios.write_text("TDM8_USB_PROFILE=ios\n" + profile.read_text())
    _, files, _, _ = run_builder(bsp_root, out / "pb2-ios", PROVISIONED, profile=ios)
    assert files[uac2 + "p_ch_names"] == "\n".join(want_p), files[uac2 + "p_ch_names"]
    assert files[uac2 + "c_ch_names"] == "\n".join(want_c[2:]), files[uac2 + "c_ch_names"]
    # the 4.0.3 model's file (66 lines: 32, 32, the USB loopback's two) is another model's: default names
    cf.write_text("\n".join([f"In {c}" for c in range(1, 33)] + [f"Out {c}" for c in range(1, 33)] + ["L 1", "L 2"]) + "\n")
    _, files, _, _ = run_builder(bsp_root, out / "pb2-66", PROVISIONED, profile=profile)
    assert files[uac2 + "p_ch_names"] == names("AVB In", 1, 32), files[uac2 + "p_ch_names"]
    assert files[uac2 + "c_ch_names"] == names("AVB Out", 1, 32), files[uac2 + "c_ch_names"]
    print("PASS: the PB2's 80 cluster names: the 32 inputs' in and the 32 outputs' out (renamed, default), none "
          "of the loopback clusters'; the ios profile reads the same file; a 66-line file gives the defaults")


def check_sk_cluster_names(bsp_root, out):
    """The SK-AM62B-P1's cluster names, 83 lines: the PocketBeagle 2's, with the jack's 2 outputs before the
    last input port's loopback names and its microphone before the last output port's. The host's channels
    take the 32 inputs' and the 32 outputs'."""
    cf = out / "sk-cluster-names"
    lines = model_names(("Jack Out L", "Jack Out R"), ("Jack In",))
    assert len(lines) == 83
    cf.write_text("\n".join(lines) + "\n")
    profile = out / "sk.env"
    profile.write_text((bsp_root / PROFILE).read_text() +
                       f"TDM8_CHANNEL_NAMES_EXTRA_INPUTS=2\nTDM8_CHANNEL_NAMES_EXTRA_OUTPUTS=1\nTDM8_CHANNEL_NAMES_FILE={cf}\n")
    _, files, _, _ = run_builder(bsp_root, out / "sk", PROVISIONED, profile=profile)
    uac2 = "functions/uac2.0/"
    assert files[uac2 + "p_ch_names"] == "\n".join(f"In {c}" for c in range(1, 33)), files[uac2 + "p_ch_names"]
    assert files[uac2 + "c_ch_names"] == "\n".join(f"Out {c}" for c in range(1, 33)), files[uac2 + "c_ch_names"]
    # the PocketBeagle 2's 80 lines are another model's: default names
    cf.write_text("\n".join(model_names()) + "\n")
    _, files, _, _ = run_builder(bsp_root, out / "sk-80", PROVISIONED, profile=profile)
    assert files[uac2 + "p_ch_names"] == names("AVB In", 1, 32), files[uac2 + "p_ch_names"]
    print("PASS: the SK's 83 cluster names: the 32 inputs' in, the 32 outputs' out, none of the jack's or the "
          "loopback's; an 80-line file gives the defaults")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--shell", default="sh", help='the builder\'s shell, e.g. bash or "busybox sh"')
    args = parser.parse_args()
    args.out = args.out.resolve()
    global SHELL, SHELL_PATH
    SHELL = shlex.split(args.shell)
    if Path(SHELL[0]).name == "busybox":
        bb = shutil.which(SHELL[0])
        assert bb, SHELL[0]
        applets = args.out.parent / (args.out.name + "-busybox-bin")
        applets.mkdir(parents=True)
        subprocess.run([bb, "--install", "-s", str(applets)], check=True)
        SHELL_PATH = str(applets)
    print(f"builder shell: {' '.join(SHELL)}")
    bsp_root = Path(os.environ.get("BSP_ROOT", str(Path(__file__).resolve().parents[2])))
    profile = bsp_root / PROFILE
    gadget_dir, files, _, env = run_builder(bsp_root, args.out, PROVISIONED, trace=bool(shutil.which("strace")))
    links = [line.split()[-2].split("/functions/")[-1] for line in
             (args.out / "operations.log").read_text().splitlines() if "/functions/" in line]
    # Independently verify the existing profile policy survived the function swap.
    policy = subprocess.check_output([
        "sh", "-c", '. "$1"; printf "%s\\n" "$TDM8_ECM_DEV_ADDR" "$TDM8_ECM_HOST_ADDR" "$TDM8_USB0_IP" "$TDM8_SERIAL"',
        "policy", str(profile)
    ], text=True, env=shell_env(dict(env))).splitlines()
    network_function = links[-1]
    assert files["functions/" + network_function + "/dev_addr"] == policy[0]
    assert files["functions/" + network_function + "/host_addr"] == policy[1]
    assert files["strings/0x409/serialnumber"] == policy[3]
    assert "ip addr add " + policy[2] + " dev usb0" in (args.out / "operations.log").read_text()
    # Avoid publishing provisioned identity values in the fixture.
    for key in list(files):
        if key.endswith(("dev_addr", "host_addr", "serialnumber")):
            files[key] = "<provisioned>"
    dump = dict(files=files, function_order=links)
    (args.out / "configfs.json").write_text(json.dumps(dump, indent=2) + "\n")
    assert links == ["uac2.0", "ncm.usb0"], links
    assert files["functions/ncm.usb0/ifname"] == "usb0"
    assert files["functions/ncm.usb0/bulk_mbps"] == "50"
    ops = (args.out / "operations.log").read_text().splitlines()
    # docs/versioning.md: 0xMMPP below 4.0.0, 0xAMPP from 4.0.0; a release candidate -rcN packs as its release
    major, minor, patch = (int(v) for v in (bsp_root / "VERSION").read_text().strip().split("-rc")[0].split("."))
    if major < 4:
        expected = f"0x{minor:02}{patch:02}" if max(minor, patch) <= 99 else "0x0000"
    else:
        expected = f"0x{major}{minor}{patch:02}" if major <= 9 and minor <= 9 and patch <= 99 else "0x0000"
    assert files["bcdDevice"] == expected
    assert f"bcdDevice before UDC bind: {expected}" in ops
    assert files["UDC"] == "fixture-udc"
    assert ops.index("priority usb0") < ops.index("ip link set usb0 up")
    # Private overlays can still carry the previous release's complete profile.
    legacy = args.out / "legacy.env"
    legacy.write_text(re.sub(r"^TDM8_NCM_BULK_MBPS=.*\n", "", profile.read_text(), flags=re.M))
    for label, rate in [("default", "50"), ("override", "7")]:
        env = dict(PROVISIONED)
        if label == "override":
            env["TDM8_NCM_BULK_MBPS"] = rate
        _, config, log, _ = run_builder(bsp_root, args.out / label, env, profile=legacy)
        assert config["functions/ncm.usb0/bulk_mbps"] == rate
        assert log.splitlines().index("priority usb0") < log.splitlines().index("ip link set usb0 up")
    try:
        run_builder(bsp_root, args.out / "no-cap", dict(PROVISIONED, FAKE_NO_BULK_MBPS="1"), profile=legacy,
                    stderr=subprocess.PIPE)
    except subprocess.CalledProcessError as error:
        assert "bulk_mbps" in error.stderr
        assert not (args.out / "no-cap/sys/kernel/config/usb_gadget/g/UDC").exists()
    else:
        raise AssertionError("gadget bound without endpoint pacing")
    assert files["functions/ncm.usb0/qmult"] == "1", files["functions/ncm.usb0/qmult"]
    assert files["functions/ncm.usb0/if_ctrl_name"] == "KL-Bosphorus Usb Ethernet"
    assert files["os_desc/use"] == "1"
    assert files["os_desc/use_ms_os_20"] == "1"
    assert files["os_desc/qw_sign"] == "MSFT100"
    assert int(files["os_desc/b_vendor_code"], 0) == 0xbc
    assert files["functions/ncm.usb0/os_desc/interface.ncm/compatible_id"] == "WINNCM"
    assert files["functions/ncm.usb0/os_desc/interface.ncm/sub_compatible_id"] == ""
    assert (gadget_dir / "os_desc/c.1").resolve() == (gadget_dir / "configs/c.1").resolve()
    assert int(files["bcdUSB"], 0) >= 0x0201
    assert files["strings/0x409/product"] == "Kebag-logic - Bosphorus bridge"
    # 32 x 32: the stream-port loopback is no USB channel
    for attr, value in dict(p_chmask="0", c_chmask="0", p_channels="32", c_channels="32", p_srate="48000",
                            c_srate="48000", p_ssize="4", c_ssize="4",
                            p_hs_bint="1", c_hs_bint="1", req_number="4").items():
        assert files["functions/uac2.0/" + attr] == value, attr
    # the host -> board endpoint queues 2 ms of requests, the board -> host one stays at 500 us
    assert files.get("functions/uac2.0/c_req_number") == "16", files.get("functions/uac2.0/c_req_number")
    # the board -> host terminal a line input (0x0603), so Windows does not make it a
    # microphone; host -> board keeps f_uac2's default Speaker
    assert int(files["functions/uac2.0/c_terminal_type"] or "0", 0) == 0x0603, files["functions/uac2.0/c_terminal_type"]
    assert files["functions/uac2.0/p_terminal_type"] == "", files["functions/uac2.0/p_terminal_type"]
    # the default profile: every channel named after its AVDECC cluster's default name, SET_CUR still stalled
    assert files["functions/uac2.0/p_ch_names"] == names("AVB In", 1, 32), files["functions/uac2.0/p_ch_names"]
    assert files["functions/uac2.0/c_ch_names"] == names("AVB Out", 1, 32), files["functions/uac2.0/c_ch_names"]
    assert files["functions/uac2.0/p_ot_name"] == "AVB In" and files["functions/uac2.0/c_it_name"] == "AVB Out"
    assert files["functions/uac2.0/clk_set_cur"] == "", files["functions/uac2.0/clk_set_cur"]
    print("PASS: configfs NCM + MS OS 2.0 opt-in, usb0, its interface named, qmult 1, UAC2 first, 32 x 32,"
          " its capture terminal a line input, its channels named AVB In 01-32 / AVB Out 01-32")
    check_one_write(args.out, files)
    check_ios_profile(bsp_root, args.out)
    check_owner_loopback_setting(bsp_root, args.out)
    check_pb2_cluster_names(bsp_root, args.out)
    check_sk_cluster_names(bsp_root, args.out)
    check_fresh(bsp_root, args.out)
    check_unnamed_kernel(bsp_root, args.out)
    check_out_requests_kernel(bsp_root, args.out)


if __name__ == "__main__":
    main()
