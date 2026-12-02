#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Self-tests of the virtual smoke set's host side: no QEMU, no image, no privilege.

usage: python3 -I tests/virtual/selftest.py [-v]

Covers the AVDECC frame codec (against hand-written wire vectors too), input
detection, preparation's failures and kernel-configuration reading,
guest-profile.sh on synthetic root trees (including every refusal), the
console log's redaction, QEMU start failures, and every smoke check against
a simulated guest that either conforms or carries the defect the check exists
to catch; each defect's FAIL is checked for its stated reason. The tests that
stage a root need fakeroot, tar and mke2fs (tests/virtual/host-deps.sh), and
are skipped, saying so, on a host without them. Requirement VT-6 of
docs/virtual-testing.md.
"""

from __future__ import annotations

import argparse
import contextlib
import gzip
import io
import lzma
import os
import shutil
import socket
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from collections import deque
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import avdecc as av  # noqa: E402
import checks  # noqa: E402
import image  # noqa: E402
import machine  # noqa: E402
import run  # noqa: E402

ENTITY_MAC = checks.ENTITY_MAC
ENTITY_ID = av.entity_id_from_mac(ENTITY_MAC)
STAGING_TOOLS = ("fakeroot", "tar", "mke2fs")


def staging_tools_missing() -> list[str]:
    path = os.environ.get("PATH", "") + ":/usr/sbin:/sbin"
    return [tool for tool in STAGING_TOOLS if shutil.which(tool, path=path) is None]


class Codec(unittest.TestCase):
    def test_discover_round_trip(self):
        frame = av.adp_discover(checks.CONTROLLER_MAC, 0x1122334455667788)
        self.assertEqual(frame[:6], av.ADP_MULTICAST)
        adp = av.parse_adp(frame)
        self.assertEqual((adp.message_type, adp.entity_id), (av.ADP_ENTITY_DISCOVER, 0x1122334455667788))

    def test_tag_and_untag(self):
        tagged = av.adp_discover(checks.CONTROLLER_MAC, 7, vlan=(3, 0))
        plain, tci = av.untagged(tagged)
        self.assertEqual(tci, 3 << 13)
        self.assertEqual(plain, av.adp_discover(checks.CONTROLLER_MAC, 7))
        self.assertEqual(av.parse_adp(tagged).entity_id, 7)

    def test_malformed_adp_is_refused(self):
        frame = bytearray(available_frame())
        self.assertIsNone(av.parse_adp(bytes(frame[:40])))
        frame[14] = av.SUBTYPE_AECP  # the AVTPDU starts after the 14-octet header
        self.assertIsNone(av.parse_adp(bytes(frame)))
        frame = bytearray(available_frame())
        frame[17] ^= 0x01  # a wrong control_data_length
        self.assertIsNone(av.parse_adp(bytes(frame)))
        frame = bytearray(available_frame())
        frame[15] |= 0x10  # version 1
        self.assertIsNone(av.parse_adp(bytes(frame)))

    def test_aem_response(self):
        command = av.aem_command(ENTITY_MAC, checks.CONTROLLER_MAC, ENTITY_ID, checks.CONTROLLER_ID,
                                 9, av.CMD_GET_CONTROL, av.control_payload(0))
        self.assertIsNone(av.parse_aem_response(command))  # a command is not a response
        response = aem_response(command, 0, av.control_payload(0, b"\xff"))
        parsed = av.parse_aem_response(response)
        self.assertEqual((parsed.sequence_id, parsed.command_type, parsed.status), (9, av.CMD_GET_CONTROL, 0))
        self.assertEqual(av.identify_value(parsed.payload, 0), 255)
        with self.assertRaises(ValueError):
            av.identify_value(parsed.payload, 1)
        versioned = bytearray(response)
        versioned[15] |= 0x10
        self.assertIsNone(av.parse_aem_response(bytes(versioned)))

    def test_wire_vectors(self):
        """Frames written out by hand from the clause 6.2 and 9.2 layouts, not by the codec."""
        command = bytes.fromhex(
            "025654000001" "025654000002" "22f0"      # destination, source, AVTP
            "fb" "00" "0014"                          # AECP, AEM_COMMAND, length 12 + 8
            "025654fffe000001" "025654fffe000002"     # target, controller
            "0102" "0004"                             # sequence 0x0102, READ_DESCRIPTOR
            "0000" "0000" "0001" "0000"               # configuration 0, CONFIGURATION 0
        ).ljust(60, b"\x00")
        self.assertEqual(av.aem_command(ENTITY_MAC, checks.CONTROLLER_MAC, ENTITY_ID, checks.CONTROLLER_ID,
                                        0x0102, av.CMD_READ_DESCRIPTOR,
                                        av.read_descriptor(av.DESCRIPTOR_CONFIGURATION, 0)), command)
        response = av.parse_aem_response(bytes.fromhex(
            "025654000002" "025654000001" "22f0"
            "fb" "01" "0011"                          # AECP, AEM_RESPONSE, status 0, length 12 + 5
            "025654fffe000001" "025654fffe000002"
            "0007" "0019"                             # sequence 7, GET_CONTROL
            "001a" "0003" "ff"))                      # CONTROL 3, value 255
        self.assertEqual((response.destination, response.source, response.target_entity_id,
                          response.controller_entity_id, response.sequence_id, response.command_type),
                         (checks.CONTROLLER_MAC, ENTITY_MAC, ENTITY_ID, checks.CONTROLLER_ID, 7,
                          av.CMD_GET_CONTROL))
        self.assertEqual(av.identify_value(response.payload, 3), 255)
        adp = av.parse_adp(bytes.fromhex(
            "91e0f0010000" "025654000001" "22f0"
            "fa" "00" "5038"                          # ADP, ENTITY_AVAILABLE, valid_time 10, 56
            "025654fffe000001" "001bc5bbee031384"     # entity_id, entity_model_id
            "0000c588" + "00" * 28 +                  # entity_capabilities, offsets 24..51
            "0003" + "00" * 14))                      # identify_control_index 3, then the rest
        self.assertEqual((adp.destination, adp.entity_id, adp.entity_model_id, adp.entity_capabilities,
                          adp.identify_control_index),
                         (av.ADP_MULTICAST, ENTITY_ID, 0x001BC5BBEE031384, 0xC588, 3))

    def test_descriptors(self):
        entity = av.parse_entity_descriptor(entity_descriptor())
        self.assertEqual((entity["entity_id"], entity["entity_name"]), (ENTITY_ID, "Virtual entity"))
        self.assertEqual(av.descriptor_counts(configuration_descriptor({0x1A: 2})), {0x1A: 2})
        self.assertEqual(av.control_type(control_descriptor(av.CONTROL_TYPE_IDENTIFY, 0)),
                         av.CONTROL_TYPE_IDENTIFY)
        for bad in (lambda: av.parse_entity_descriptor(configuration_descriptor({})),
                    lambda: av.parse_entity_descriptor(entity_descriptor(configurations=1, current=1)),
                    lambda: av.descriptor_counts(configuration_descriptor({1: 1})[:-2]),
                    lambda: av.descriptor_counts(configuration_descriptor({1: 1}, offset=70)),
                    lambda: av.control_type(control_descriptor(av.CONTROL_TYPE_IDENTIFY, 0)[:90]),
                    lambda: av.control_type(control_descriptor(av.CONTROL_TYPE_IDENTIFY, 0, values_offset=90))):
            with self.assertRaises(ValueError):
                bad()

    def test_descriptor_of_checks_what_was_asked(self):
        payload = av.read_descriptor(av.DESCRIPTOR_CONTROL, 1, 2)[:4] + control_descriptor(5, 1)
        self.assertEqual(av.descriptor_of(payload, av.DESCRIPTOR_CONTROL, 1, 2)[:4], b"\x00\x1a\x00\x01")
        for asked in ((av.DESCRIPTOR_CONTROL, 0, 2), (av.DESCRIPTOR_CONTROL, 1, 0),
                      (av.DESCRIPTOR_CONFIGURATION, 1, 2)):
            with self.subTest(asked=asked), self.assertRaisesRegex(ValueError, "answered with"):
                av.descriptor_of(payload, *asked)


class Inputs(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="vt-selftest-"))

    def tearDown(self):
        shutil.rmtree(self.dir)

    def write(self, name: str, data: bytes) -> Path:
        path = self.dir / name
        path.write_bytes(data)
        return path

    def test_detect(self):
        tar_bytes = io.BytesIO()
        with tarfile.open(fileobj=tar_bytes, mode="w") as archive:
            archive.addfile(tarfile.TarInfo("sbin/init"), io.BytesIO(b""))
        mbr = bytes(510) + b"\x55\xaa"
        self.assertEqual(image.detect(self.write("b.raucb", b"hsqs" + bytes(600))), "raucb")
        self.assertEqual(image.detect(self.write("r.tar", tar_bytes.getvalue())), "tar")
        self.assertEqual(image.detect(self.write("r.tar.gz", gzip.compress(tar_bytes.getvalue()))), "tar")
        self.assertEqual(image.detect(self.write("d.img", mbr)), "img")
        self.assertEqual(image.detect(self.write("d.img.xz", lzma.compress(mbr))), "img")
        for name, data in (("x.bin", bytes(600)), ("x.gz", gzip.compress(bytes(600)))):
            with self.assertRaises(image.InputError):
                image.detect(self.write(name, data))

    def test_extlinux_default_label(self):
        conf = ("default b\nlabel a\n  kernel /Image-a.gz\nlabel b\n  linux /Image-b\n")
        self.assertEqual(image._extlinux_kernel(conf), "/Image-b")
        self.assertEqual(image._extlinux_kernel("label a\n kernel /A\n"), "/A")
        self.assertIsNone(image._extlinux_kernel("timeout 3\n"))

    def test_kernel_config(self):
        config = b"CONFIG_PCI=y\nCONFIG_VIRTIO_NET=m\n"
        kernel = self.write("Image", b"head IKCFG_ST" + gzip.compress(config) + b"IKCFG_ED tail")
        found = image.kernel_config(kernel)
        self.assertEqual(found["CONFIG_VIRTIO_NET"], "m")
        missing = image.missing_options(found)
        self.assertIn("CONFIG_VIRTIO_NET=y", missing)
        self.assertNotIn("CONFIG_PCI=y", missing)
        self.assertIsNone(image.kernel_config(self.write("Bare", b"no configuration")))
        with self.assertRaisesRegex(image.InputError, "does not decompress"):
            image.kernel_config(self.write("Broken", b"IKCFG_ST not gzip IKCFG_ED"))

    def test_missing_tool_is_an_input_error(self):
        with self.assertRaisesRegex(image.InputError, "not-a-tool is not installed"):
            image._run("not-a-tool", "--version")
        lines = "; ".join(f"echo line {n} >&2" for n in range(1, 8))
        with self.assertRaises(image.InputError) as raised:
            image._run("sh", "-c", f"{lines}; exit 3")
        self.assertEqual(str(raised.exception), "sh failed (exit status 3):\n"
                         + "\n".join(f"line {n}" for n in range(3, 8)))  # the last STDERR_LINES


def run_py(*args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", str(HERE / "run.py"), *args], capture_output=True,
                          text=True, env={**os.environ, **(env or {})})


@unittest.skipIf(staging_tools_missing(), f"needs {', '.join(STAGING_TOOLS)} (host-deps.sh)")
class Prepare(unittest.TestCase):
    """prepare on synthetic root file system tarballs: the guest, and each way it is refused."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="vt-prepare-test-"))

    def tearDown(self):
        shutil.rmtree(self.dir)

    def tarball(self, files: dict[str, str | bytes]) -> Path:
        path = self.dir / "rootfs.tar"
        with tarfile.open(path, "w") as archive:
            for directory in ("etc/network", "etc/init.d"):
                info = tarfile.TarInfo(directory)
                info.type, info.mode = tarfile.DIRTYPE, 0o755
                archive.addfile(info)
            for name, content in {"sbin/init": "", "etc/inittab": BUSYBOX_INITTAB, **files}.items():
                data = content.encode() if isinstance(content, str) else content
                info = tarfile.TarInfo(name)
                info.size, info.mode = len(data), 0o755
                archive.addfile(info, io.BytesIO(data))
        return path

    def test_tarball_gives_a_guest_and_is_reused(self):
        config = "".join(f"{name}={value}\n" for name, value in image.required_options().items())
        kernel = gzip.compress(b"Image IKCFG_ST" + gzip.compress(config.encode()) + b"IKCFG_ED")
        source = self.tarball({"boot/Image.gz": kernel})
        logged = []
        guest = image.prepare(source, self.dir / "work", logged.append)
        self.assertEqual((guest.kind, guest.kernel_source), ("tar", "/boot/Image.gz"))
        self.assertTrue(guest.root_disk.stat().st_size > 0)
        self.assertEqual(image.kernel_config(guest.kernel), image.required_options())
        image.prepare(source, self.dir / "work", logged.append)
        self.assertTrue(logged[-1].startswith("reusing "))

    def test_profile_refusal_reaches_the_user(self):
        source = self.tarball({"etc/avb/avb.env": "AVB_XSK=1,2\n",
                               "usr/sbin/avb-gptp.sh": GPTP.replace("-i $IF", "-I $IF")})
        result = run_py("prepare", str(source), "--work", str(self.dir / "work"))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("stage-root.sh failed (exit status 1)", result.stderr)
        self.assertIn("guest-profile: avb-gptp.sh does not start flexptpd", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_corrupt_tarball_exits_2(self):
        corrupt = bytearray(512)
        corrupt[257:262] = b"ustar"
        source = self.dir / "corrupt.tar"
        source.write_bytes(bytes(corrupt))
        result = run_py("prepare", str(source), "--work", str(self.dir / "work"))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("stage-root.sh failed", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


BUSYBOX_INITTAB = """::sysinit:/bin/mount -t proc proc /proc
::sysinit:/etc/init.d/rcS
ttyS3::respawn:/sbin/getty -L  ttyS3 115200 vt100 # GENERIC_SERIAL
::shutdown:/etc/init.d/rcK
"""
GPTP = ('#!/bin/sh\n# exec /usr/sbin/flexptpd -i $IF in a comment is no command\nstart() {\n'
        '\tstart-stop-daemon -S -b -m -p "$PIDF" -x /bin/sh -- -c \\\n'
        '\t\t"exec /usr/sbin/flexptpd -i $IF -c $CONF -P $PRIO -q >> $LOG 2>&1"\n}\n')
BRIDGE = ('\tdaemon milan-mediad \\\n\t\t-i "$IF" \\\n\t\t$xsk \\\n\t\t-D "hw:CARD=$CARD,DEV=0" \\\n'
          '\t\t-E "hw:CARD=$CARD,DEV=0" \\\n\t\t-C "hw:CARD=$CARD" \\\n\t\t-c "$USBCH" \\\n\t\t-s || return 1\n')
# The parts of the board's avb-shaper.sh the profile reads: its settings, the
# vlan_up() it keeps and the start() it replaces, verbatim; the rest is stubs.
SHAPER_START = r'''start() {
	[ -d "/sys/class/net/$IF" ] || die "no $IF (booted without the ethcap label?)"
	l=$(layout)
	ntc=${l%%|*}; r=${l#*|}
	map=${r%%|*}; r=${r#*|}
	queues=${r%%|*}; r=${r#*|}
	minr=${r%%|*}; maxr=${r#*|}
	link_prepare "$ntc"
	phy_prepare
	vlan_up
	tc qdisc del dev "$IF" root 2>/dev/null || true
	rm -f "$CLASS_A_FILE"
	if [ "$SHAPER" = cbs ]; then
		if cbs_start "$ntc" "$map" "$queues"; then
			echo "avb-shaper: $IF num_tc $ntc, class A cbs at $(cat "$CLASS_A_FILE")," \
			     "$(class_a_kbps) kbit/s until SRP's idle slope (prio $A_PRIO)," \
			     "class B $B_MBIT Mbit/s, VLAN $VID on $VIF"
			return 0
		fi
		echo "avb-shaper: $IF refused the cbs offload (a kernel without it?): the rate limiter instead" >&2
	fi
	rlimit_start "$ntc" "$map" "$queues" "$minr" "$maxr"
	echo "avb-shaper: $IF num_tc $ntc, class A $(class_a_mbit) Mbit/s rate limit (prio $A_PRIO)," \
	     "class B $B_MBIT Mbit/s, VLAN $VID on $VIF"
}
'''
SHAPER = r'''#!/bin/sh
set -e
ENV_FILE=${AVB_ENV:-/etc/avb/avb.env}
if [ -r "$ENV_FILE" ]; then . "$ENV_FILE"; fi
IF=${AVB_INTERFACE:-eth0}
VID=${AVB_VLAN_ID:-2}
VIF="$IF.$VID"
A_PRIO=${AVB_CLASS_A_PRIO:-3}
B_PRIO=${AVB_CLASS_B_PRIO:-2}
SHAPER=${AVB_SHAPER:-cbs}
CLASS_A_FILE=${AVB_RUN_DIR:-/run/avb}/shaper-class-a
die() { echo "avb-shaper: $*" >&2; exit 1; }
layout() { echo "2| 0 0 0 1|1@0 1@1|0 30mbit|0 30mbit"; }
link_prepare() { ethtool -L "$IF" tx "$1"; }
phy_prepare() { ethtool -s "$IF" autoneg on advertise 0x028; }
cbs_start() { tc qdisc replace dev "$IF" root handle 100: mqprio; }
vlan_up() {
	if [ ! -d "/sys/class/net/$VIF" ]; then
		ip link add link "$IF" name "$VIF" type vlan id "$VID" \
			egress-qos-map "$A_PRIO:$A_PRIO" "$B_PRIO:$B_PRIO"
	else
		ip link set "$VIF" type vlan egress-qos-map "$A_PRIO:$A_PRIO" "$B_PRIO:$B_PRIO"
	fi
	# raw L2 only: no address, and no IPv6 link-local chatter on the stream VLAN
	{ echo 1 > "/proc/sys/net/ipv6/conf/$VIF/disable_ipv6"; } 2>/dev/null || true
	ip link set "$VIF" up
}
''' + SHAPER_START + r'''
stop() { tc qdisc del dev "$IF" root 2>/dev/null || true; ip link del "$VIF"; }
case "${1:-status}" in
start)  start ;;
stop)   stop ;;
*) echo "usage: $0 {start|stop|status}" >&2; exit 1 ;;
esac
'''


class Profile(unittest.TestCase):
    """guest-profile.sh against the shapes of the BSP's files it adapts."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="vt-profile-"))
        for sub in ("etc/init.d", "etc/network", "etc/avb", "usr/sbin"):
            (self.root / sub).mkdir(parents=True)
        (self.root / "etc/inittab").write_text(BUSYBOX_INITTAB)
        (self.root / "etc/fstab").write_text("proc /proc proc defaults 0 0\n/dev/mmcblk1p4 /mnt/sd ext4 defaults 0 2\n")
        (self.root / "etc/init.d/S05growrootfs").write_text("#!/bin/sh\nresize\n")

    def tearDown(self):
        shutil.rmtree(self.root)

    def profile(self) -> subprocess.CompletedProcess:
        return subprocess.run(["sh", str(HERE / "guest-profile.sh"), str(self.root),
                               image.ETH_MAC, image.USB_MAC], capture_output=True, text=True)

    def avb_stack(self, changed: dict[str, str] | None = None) -> None:
        """The four AVB files the profile adapts, as the board has them unless changed."""
        files = {"etc/avb/avb.env": "AVB_INTERFACE=eth0\nAVB_XSK=1,2\nAVB_CONTROL_RELAY=yes\n",
                 "usr/sbin/avb-gptp.sh": GPTP, "usr/sbin/milan-bridge.sh": BRIDGE,
                 "usr/sbin/avb-shaper.sh": SHAPER}
        for path, text in {**files, **(changed or {})}.items():
            (self.root / path).write_text(text)

    def refused(self, why: str) -> None:
        result = self.profile()
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(f"guest-profile: {why}", result.stderr)

    def test_public_image(self):
        self.assertEqual(self.profile().returncode, 0)
        inittab = (self.root / "etc/inittab").read_text().splitlines()
        rcs = inittab.index("::sysinit:/etc/init.d/rcS")
        self.assertEqual(inittab[rcs - 1:rcs + 2], ["::sysinit:/etc/virtual-test/early",
                                                    "::sysinit:/etc/init.d/rcS",
                                                    "::sysinit:/etc/virtual-test/ready"])
        self.assertIn("#virtual-test: ttyS3::respawn:", "\n".join(inittab))
        self.assertEqual(inittab[-1], "ttyAMA0::respawn:-/bin/sh")
        self.assertNotIn("/dev/mmc", (self.root / "etc/fstab").read_text())
        self.assertIn("skipped", (self.root / "etc/init.d/S05growrootfs").read_text())
        early = (self.root / "etc/virtual-test/early").read_text()
        self.assertIn(f"{image.USB_MAC}) want=usb0", early)
        notes = (self.root / "etc/virtual-test/profile.txt").read_text()
        self.assertIn("dmesg -n 1", notes)
        self.assertIn("interfaces replaced", notes)
        self.assertNotIn("avb", notes)

    def test_avb_stack(self):
        self.avb_stack()
        result = self.profile()
        self.assertEqual(result.returncode, 0, result.stderr)
        env = (self.root / "etc/avb/avb.env").read_text()
        self.assertEqual([line for line in env.splitlines() if line.startswith("AVB_XSK")], ["AVB_XSK="])
        gptp = (self.root / "usr/sbin/avb-gptp.sh").read_text()
        self.assertIn('\t\t"exec /usr/sbin/flexptpd -s -i $IF -c $CONF', gptp)
        self.assertIn("# exec /usr/sbin/flexptpd -i $IF in a comment", gptp)  # comments stay as they are
        bridge = (self.root / "usr/sbin/milan-bridge.sh").read_text()
        self.assertNotIn("hw:CARD", bridge)
        self.assertIn('\t\t$xsk \\\n\t\t-S 0 \\\n\t\t-c "$USBCH" \\\n', bridge)
        notes = (self.root / "etc/virtual-test/profile.txt").read_text().splitlines()
        self.assertEqual(sum(line.startswith(("avb.env:", "avb-shaper.sh:", "avb-gptp.sh:", "milan-bridge.sh:"))
                             for line in notes), 4)

    def test_profiled_shaper_makes_only_the_vlan(self):
        """The profiled avb-shaper.sh start: the board's vlan_up runs, ethtool and mqprio do not."""
        self.avb_stack()
        self.assertEqual(self.profile().returncode, 0)
        stubs, calls = self.root / "stubs", self.root / "calls"
        stubs.mkdir()
        for tool in ("ip", "tc", "ethtool"):
            (stubs / tool).write_text(f'#!/bin/sh\necho "{tool} $*" >> "{calls}"\n')
            (stubs / tool).chmod(0o755)
        env = {**os.environ, "PATH": f"{stubs}:{os.environ['PATH']}", "AVB_ENV": "/nonexistent",
               "AVB_INTERFACE": "lo", "AVB_RUN_DIR": str(self.root / "run")}
        started = subprocess.run(["sh", str(self.root / "usr/sbin/avb-shaper.sh"), "start"],
                                 capture_output=True, text=True, env=env)
        self.assertEqual(started.returncode, 0, started.stderr)
        self.assertIn("no hardware shaper", started.stdout)
        self.assertEqual(calls.read_text().splitlines(),
                         ["ip link add link lo name lo.2 type vlan id 2 egress-qos-map 3:3 2:2",
                          "ip link set lo.2 up", "tc qdisc del dev lo root"])

    def test_refusals(self):
        """Each AVB change refuses a script that does not have the exact text it adapts."""
        renamed = SHAPER_START.replace('"$IF" root', '"$AVB_IF" root')
        cases = (
            ("renamed shaper variable", {"usr/sbin/avb-shaper.sh": SHAPER.replace(SHAPER_START, renamed)},
             "avb-shaper.sh's start() is not the one this profile replaces"),
            ("a different shaper", {"usr/sbin/avb-shaper.sh": "#!/bin/sh\necho changed\nexit 77\n"},
             "avb-shaper.sh does not define start() and vlan_up() once"),
            ("a shaper with a second start()", {"usr/sbin/avb-shaper.sh": SHAPER + SHAPER_START},
             "avb-shaper.sh does not define start() and vlan_up() once"),
            ("gPTP only in a comment", {"usr/sbin/avb-gptp.sh": "# exec /usr/sbin/flexptpd -i $IF \nexec /new\n"},
             "avb-gptp.sh does not start flexptpd"),
            ("gPTP started twice", {"usr/sbin/avb-gptp.sh": GPTP + GPTP},
             "avb-gptp.sh does not start flexptpd"),
            ("three -D devices", {"usr/sbin/milan-bridge.sh": BRIDGE.replace("-E ", "-D ").replace("-C ", "-D ")},
             "milan-bridge.sh does not pass the gadget's -D, -E and -C ALSA devices once"),
            ("no -C device", {"usr/sbin/milan-bridge.sh": BRIDGE.replace('\t\t-C "hw:CARD=$CARD" \\\n', "")},
             "milan-bridge.sh does not pass the gadget's -D, -E and -C ALSA devices once"),
            ("no AVB_XSK", {"etc/avb/avb.env": "AVB_INTERFACE=eth0\n"},
             "avb.env does not set AVB_XSK exactly once"),
        )
        for what, changed, why in cases:
            with self.subTest(what):
                self.avb_stack(changed)
                self.refused(why)
        (self.root / "etc/inittab").write_text("::sysinit:/sbin/openrc sysinit\n")
        self.refused("/etc/inittab does not run /etc/init.d/rcS: not the BSP's BusyBox init")


# -- a simulated guest -----------------------------------------------------------------------

UDC_BUSY = "/usr/sbin/tdm8-uac2.sh: line 340: echo: write error: Device or resource busy|"


def available_frame(identify_index: int = 1) -> bytes:
    adpdu = struct.pack(">BBHQQI", av.SUBTYPE_ADP, av.ADP_ENTITY_AVAILABLE, (10 << 11) | 56,
                        ENTITY_ID, 0x001BC5BBEE031384, 0xC588) + bytes(56 - 12)
    adpdu = adpdu[:52] + struct.pack(">H", identify_index) + adpdu[54:]
    return av.ethernet(av.ADP_MULTICAST, ENTITY_MAC, av.ETHERTYPE_AVTP, adpdu)


def aem_response(command: bytes, status: int, payload: bytes) -> bytes:
    pdu = command[14:]
    target, controller, sequence, command_type = struct.unpack_from(">QQHH", pdu, 4)
    body = struct.pack(">BBHQQHH", av.SUBTYPE_AECP, av.AECP_AEM_RESPONSE,
                       (status << 11) | (12 + len(payload)), target, controller, sequence,
                       command_type) + payload
    return av.ethernet(command[6:12], ENTITY_MAC, av.ETHERTYPE_AVTP, body)


def entity_descriptor(entity_id: int = ENTITY_ID, configurations: int = 1, current: int = 0) -> bytes:
    d = bytearray(312)
    struct.pack_into(">HHQQ", d, 0, av.DESCRIPTOR_ENTITY, 0, entity_id, 0x001BC5BBEE031384)
    d[48:62] = b"Virtual entity"
    struct.pack_into(">HH", d, 308, configurations, current)
    return bytes(d)


def configuration_descriptor(counts: dict[int, int], index: int = 0, offset: int = 74) -> bytes:
    d = bytearray(74)
    struct.pack_into(">HH", d, 0, av.DESCRIPTOR_CONFIGURATION, index)
    struct.pack_into(">HH", d, 70, len(counts), offset)
    return bytes(d) + b"".join(struct.pack(">HH", k, v) for k, v in counts.items())


def control_descriptor(kind: int, index: int, values_offset: int = 104) -> bytes:
    d = bytearray(104)
    struct.pack_into(">HH", d, 0, av.DESCRIPTOR_CONTROL, index)
    struct.pack_into(">QIH", d, 82, kind, 0, values_offset)
    return bytes(d)


class Port:
    """A FramePort whose far end is a Python function instead of QEMU."""

    def __init__(self):
        self.inbox: deque[bytes] = deque()
        self.on_send = lambda frame: None

    def send(self, frame: bytes) -> None:
        self.on_send(frame)

    def drain(self) -> None:
        self.inbox.clear()

    def wait_for(self, _seconds, match):
        while self.inbox:
            frame = self.inbox.popleft()
            if match(frame):
                return frame
        return None


OTHER_CONTROL = 0x90E0F00000000005  # a control type that is not IDENTIFY


class SimulatedGuest:
    """A guest whose entity, gadget and relay behave as the Milan bridge image's do, unless broken.

    The entity has `configurations` configurations, `current` the current one,
    and in it two CONTROL descriptors: 0 is another control, 1 is IDENTIFY.
    """

    def __init__(self, broken: str = "", files=("tdm8-uac2.sh", "milan-ctrld", "control-relay.sh"),
                 configurations: int = 1, current: int = 0):
        self.broken, self.files, self.identify = broken, set(files), 0
        self.configurations, self.current = configurations, current
        self.control_reads: list[int] = []  # the configuration_index of each CONTROL read
        self.eth, self.usb = Port(), Port()
        self.eth.on_send, self.usb.on_send = self.from_eth, self.from_usb

    def run(self, command: str, _seconds: float = 60.0):
        if command.startswith("[ -x /usr/sbin/"):
            return (0 if command.split("/")[-1].rstrip(" ]") in self.files else 1), ""
        if command.startswith("uname -m"):
            cpus = 1 if self.broken == "one-cpu" else 4
            return 0, f"aarch64\n7.1.0-rt\n#1 SMP PREEMPT_RT\n{cpus}\neth0\nlo\nusb0\n"
        if "gadget-up" in command:
            return 0, self.gadget()
        return 0, ""  # pidof, control-relay.sh status

    def gadget(self) -> str:
        status = {"profile": "/etc/avb/uac2-milan.env", "up_rc": "1", "up_err": UDC_BUSY,
                  "udc_refused": "1", "functions": "ncm.usb0 uac2.0", "links": "ncm.usb0 uac2.0",
                  "udc": "", "ncm_id": "WINNCM", "down_rc": "0", "after": "removed"}
        if self.broken == "gadget-binds":
            status.update(up_rc="0", up_err="", udc_refused="0")
        elif self.broken == "gadget-unrelated-failure":  # stopped before binding, for another reason
            status.update(up_rc="2", up_err="tdm8-uac2: unsupported TDM8_FORMAT=S8|", udc_refused="0")
        elif self.broken == "gadget-missing-status":
            del status["up_rc"]
        elif self.broken == "gadget-teardown-fails":
            status.update(down_rc="1", after="left")
        return "".join(f"{key}={value}\n" for key, value in status.items())

    def from_eth(self, frame: bytes) -> None:
        adp = av.parse_adp(frame)
        if adp and adp.message_type == av.ADP_ENTITY_DISCOVER:
            if adp.entity_id == 0 and self.broken != "silent":
                available = available_frame(0 if self.broken == "identify-index-mismatch" else 1)
                if self.broken == "adp-unicast":  # ENTITY_AVAILABLE sent to the controller, not the multicast
                    available = checks.CONTROLLER_MAC + available[6:]
                self.eth.inbox.append(available)
            relayed = frame if self.broken == "relay-keeps-tag" else av.untagged(frame)[0]
            self.usb.inbox.append(relayed)
            return
        pdu = av.avtp_payload(frame)
        if pdu and pdu[0] == 0x02 and self.broken == "relay-leaks-media":
            self.usb.inbox.append(frame)
        if pdu and pdu[0] == av.SUBTYPE_AECP:
            if self.broken == "foreign-controller-first":  # another controller's answer arrives first
                foreign = bytearray(self.answer(frame, foreign=True))
                foreign[26:34] = (checks.CONTROLLER_ID ^ 0xFF).to_bytes(8, "big")
                self.eth.inbox.append(bytes(foreign))
            self.eth.inbox.append(self.altered(frame, self.answer(frame)))

    def from_usb(self, frame: bytes) -> None:
        self.eth.inbox.append(frame)

    def answer(self, command: bytes, foreign: bool = False) -> bytes:
        command_type = struct.unpack_from(">H", command, 14 + 22)[0]
        payload = command[14 + 24:]
        if command_type == av.CMD_READ_DESCRIPTOR:
            configuration, _, kind, index = struct.unpack_from(">HHHH", payload, 0)
            if foreign or self.broken == "entity-mismatch":
                named = ENTITY_ID ^ 1
            else:
                named = ENTITY_ID
            if kind == av.DESCRIPTOR_ENTITY:
                descriptor = entity_descriptor(named, self.configurations, self.current)
            elif kind == av.DESCRIPTOR_CONFIGURATION:
                counts = {av.DESCRIPTOR_CONTROL: 65 if self.broken == "too-many-controls" else 2}
                offset = 70 if self.broken == "counts-overlap-header" else 74
                descriptor = configuration_descriptor(counts, index, offset)
            else:
                self.control_reads.append(configuration)
                if configuration != self.current:
                    return aem_response(command, 2, payload[:8])  # NO_SUCH_DESCRIPTOR
                kinds = {0: OTHER_CONTROL, 1: av.CONTROL_TYPE_IDENTIFY}
                if self.broken == "no-identify":
                    kinds[1] = OTHER_CONTROL
                descriptor = control_descriptor(kinds[index], index)
                if self.broken == "short-control":
                    descriptor = descriptor[:90]
            return aem_response(command, 0, payload[:4] + descriptor)
        if command_type == av.CMD_SET_CONTROL and self.broken != "identify-stuck" and not foreign:
            self.identify = payload[4]
        return aem_response(command, 0, payload[:4] + bytes([self.identify ^ (0xFF if foreign else 0)]))

    def altered(self, command: bytes, response: bytes) -> bytes:
        """The response, with the one field a malformed-response defect breaks."""
        response = bytearray(response)
        if self.broken == "wrong-target":
            response[18:26] = (ENTITY_ID ^ 1).to_bytes(8, "big")
        elif self.broken == "wrong-source":
            response[6:12] = bytes.fromhex("025654009999")
        elif self.broken == "wrong-destination":
            response[0:6] = bytes.fromhex("025654009999")
        elif self.broken == "wrong-descriptor-index":
            if struct.unpack_from(">H", command, 36)[0] == av.CMD_READ_DESCRIPTOR:
                struct.pack_into(">H", response, 44, 99)
        elif self.broken == "nonzero-version":
            response[15] |= 0x10
        return bytes(response)


class ConsoleLog(unittest.TestCase):
    """The console log, error messages and reports never carry the kernel banner's build user and host."""

    BANNER = b"[    0.000000] Linux version 7.1.0-x (someone@buildhost) (gcc) #1 SMP\r\n"

    def console(self, scratch: str, *parts: bytes) -> tuple[machine.Console, bytes]:
        """A Console fed parts one read at a time, then EOF; it and its log's bytes."""
        path, log = Path(scratch) / "console", Path(scratch) / "console.log"
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(str(path))
        server.listen(1)
        console = machine.Console(path, log)
        peer, _ = server.accept()
        for part in parts:
            peer.sendall(part)
            with console.changed:  # each part is read before the next is sent
                console.changed.wait_for(lambda: console.buffer.endswith(part), 5)
        peer.close()
        with console.changed:
            console.changed.wait_for(lambda: console.closed, 5)
        console.close()
        server.close()
        return console, log.read_bytes()

    def test_banner_split_across_reads_is_redacted(self):
        with tempfile.TemporaryDirectory(prefix="vt-console-") as scratch:
            console, written = self.console(scratch, b"[    0.000000] Linux version 7.1.0-x (some",
                                            b"one@buildhost) (gcc) #1 SMP\r\nVIRTUAL-TEST-READY 7.1.0-x\r\n")
        self.assertNotIn(b"buildhost", written)
        self.assertIn(b"Linux version 7.1.0-x (<build user>@<build host>) (gcc)", written)
        self.assertIn(b"VIRTUAL-TEST-READY 7.1.0-x\r\n", written)
        self.assertIn(b"buildhost", bytes(console.buffer))  # the checks still see the raw stream

    def test_banner_cut_by_the_end_of_the_stream_is_withheld(self):
        with tempfile.TemporaryDirectory(prefix="vt-console-") as scratch:
            _, written = self.console(scratch, b"[    0.000000] Linux version 7.1.0-x (someone@build")
        self.assertNotIn(b"someone", written)
        self.assertTrue(written.endswith(b"Linux version 7.1.0-x (<build user>@<build host>"), written)

    def test_banner_cut_by_a_timeout_is_withheld(self):
        console = machine.Console.__new__(machine.Console)
        for stopped in (b"Linux version 7.1.0-x (someone@buildho", b"Linux version 7.1.0-x (someone@buildhost\r\n"):
            console.buffer = bytearray(b"booting\r\n" + stopped)
            why = console._why(300, True)
            self.assertNotIn("someone", why)
            self.assertIn("no answer within 300 s", why)

    def test_error_tail_cut_inside_the_banner(self):
        """The tail is cut after redaction: a cut inside the raw banner leaks nothing."""
        identity_end = self.BANNER.index(b"@") - 2  # the raw cut falls inside "someone@buildhost"
        rest = machine.ERROR_TAIL - (len(self.BANNER) - identity_end)
        console = machine.Console.__new__(machine.Console)
        console.buffer = bytearray(self.BANNER + b"x" * rest)
        self.assertTrue(bytes(console.buffer)[-machine.ERROR_TAIL:].startswith(b"ne@buildhost)"))
        why = console._why(1, True)
        self.assertNotIn("buildhost", why)
        self.assertNotIn("ne@", why)

    def test_other_parentheses_are_kept(self):
        line = b"Linux version 7.1.0 (gcc 16.1) and mail (a@b) elsewhere"
        self.assertEqual(machine.redact(line), line)

    def test_report_details_are_redacted(self):
        with tempfile.TemporaryDirectory(prefix="vt-report-") as scratch:
            result = checks.Result("guest", "FAIL", "identity commands failed: " + self.BANNER.decode())
            with contextlib.redirect_stdout(io.StringIO()):
                run.report([result], Path(scratch), {"input": "x", "input_sha256": "0", "kernel_source": "k"})
            for name in ("smoke.md", "smoke.json"):
                self.assertNotIn("buildhost", (Path(scratch) / name).read_text())


class StartFailure(unittest.TestCase):
    """A QEMU that cannot start is a MachineError, and leaves no socket directory behind."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="vt-start-"))
        self.sockets = self.dir / "xdg"
        self.sockets.mkdir()
        self.saved = machine.QEMU, os.environ.get("XDG_RUNTIME_DIR")
        os.environ["XDG_RUNTIME_DIR"] = str(self.sockets)
        self.guest = image.Guest(self.dir / "root.ext4", self.dir / "Image", "tar", "/boot/Image")

    def tearDown(self):
        machine.QEMU = self.saved[0]
        if self.saved[1] is None:
            os.environ.pop("XDG_RUNTIME_DIR")
        else:
            os.environ["XDG_RUNTIME_DIR"] = self.saved[1]
        shutil.rmtree(self.dir)

    def test_missing_and_failing_qemu(self):
        for qemu, why in (("/nonexistent/qemu-system-aarch64", "No such file"),
                          (shutil.which("false") or "/bin/false", "QEMU exited before it opened")):
            with self.subTest(qemu=qemu):
                machine.QEMU = qemu
                with self.assertRaisesRegex(machine.MachineError, f"QEMU did not start: .*{why}"):
                    machine.Machine(self.guest, self.dir / "report").start()
                self.assertEqual(list(self.sockets.iterdir()), [])

    def smoke(self) -> int:
        (self.dir / "input").write_bytes(b"input")
        args = argparse.Namespace(report=str(self.dir / "report"), input=str(self.dir / "input"),
                                  append=machine.DEFAULT_APPEND, require="", boot_timeout=1.0)
        with contextlib.redirect_stderr(io.StringIO()):
            return run.smoke(args, self.guest)

    def test_smoke_exits_2(self):
        machine.QEMU = "/nonexistent/qemu-system-aarch64"
        self.assertEqual(self.smoke(), 2)
        self.assertEqual(list(self.sockets.iterdir()), [])

    def test_unbindable_frame_socket_exits_2(self):
        """A socket directory too deep for a Unix socket path: no machine, exit 2, nothing left."""
        deep = self.sockets / ("d" * 120)
        deep.mkdir()
        os.environ["XDG_RUNTIME_DIR"] = str(deep)
        self.assertEqual(self.smoke(), 2)
        self.assertEqual(list(deep.iterdir()), [])


class Checks(unittest.TestCase):
    def results(self, guest: SimulatedGuest) -> dict[str, checks.Result]:
        return {r.name: r for r in checks.SmokeSet(guest).run()}

    def test_conforming_guest_passes(self):
        results = self.results(SimulatedGuest())
        self.assertEqual({r.verdict for r in results.values()}, {"PASS"}, results)
        self.assertEqual(results["identify"].data, {"control_index": 1})
        self.assertEqual(results["configfs-gadget"].detail,
                         "ncm.usb0 + uac2.0 linked, the kernel refused the absent UDC, torn down")

    def test_public_image_skips_what_it_lacks(self):
        results = self.results(SimulatedGuest(files=("tdm8-uac2.sh",)))
        daemon = "the image has no AVDECC entity daemon (milan-ctrld)"
        self.assertEqual({name: (r.verdict, r.detail) for name, r in results.items() if r.verdict == "SKIP"},
                         {"adp-discovery": ("SKIP", daemon), "aecp-descriptors": ("SKIP", daemon),
                          "identify": ("SKIP", daemon),
                          "relay-untag": ("SKIP", "the image has no USB control relay (control-relay.sh)")})
        self.assertEqual((results["guest"].verdict, results["configfs-gadget"].verdict), ("PASS", "PASS"))

    def test_a_failed_check_blocks_the_ones_after_it(self):
        results = self.results(SimulatedGuest("silent"))
        self.assertEqual(results["adp-discovery"].verdict, "FAIL")
        self.assertEqual((results["aecp-descriptors"].verdict, results["aecp-descriptors"].detail),
                         ("SKIP", "not run: adp-discovery FAILed, so there is no entity to address"))
        self.assertEqual(results["identify"].detail, results["aecp-descriptors"].detail)
        results = self.results(SimulatedGuest("entity-mismatch"))
        self.assertEqual(results["identify"].detail,
                         "not run: aecp-descriptors FAILed, so there is no configuration to read")

    def test_each_defect_fails_its_check_for_its_reason(self):
        for broken, check, reason in (
                ("one-cpu", "guest", "1 CPUs"),
                ("gadget-binds", "configfs-gadget", "binding to the absent UDC virtual-test-no-udc succeeded"),
                ("gadget-unrelated-failure", "configfs-gadget",
                 "gadget-up failed (status 2) without the kernel refusing the absent UDC"),
                ("gadget-missing-status", "configfs-gadget", "the gadget script stopped early: no up_rc"),
                ("gadget-teardown-fails", "configfs-gadget", "gadget-down failed (status 1)"),
                ("silent", "adp-discovery", "no ENTITY_AVAILABLE from 02:56:54:00:00:01"),
                ("adp-unicast", "adp-discovery", "no ENTITY_AVAILABLE from 02:56:54:00:00:01 to the ADP multicast"),
                ("entity-mismatch", "aecp-descriptors",
                 "ENTITY descriptor names 0x025654fffe000000, ADP 0x025654fffe000001"),
                ("wrong-target", "aecp-descriptors", "target_entity_id 0x025654fffe000000 is not the entity"),
                ("wrong-source", "aecp-descriptors", "sent from 02:56:54:00:99:99, not the entity's"),
                ("wrong-destination", "aecp-descriptors", "sent to 02:56:54:00:99:99, not the controller"),
                ("nonzero-version", "aecp-descriptors", "no valid AEM response to command 0x0004"),
                ("wrong-descriptor-index", "aecp-descriptors", "answered with 0x0000/99"),
                ("counts-overlap-header", "aecp-descriptors", "descriptor_counts_offset 70 overlaps"),
                ("too-many-controls", "identify", "65 CONTROL descriptors, more than the 64 scanned"),
                ("short-control", "identify", "not a CONTROL descriptor"),
                ("no-identify", "identify", "configuration 0 has no IDENTIFY control"),
                ("identify-index-mismatch", "identify", "ADP names IDENTIFY control 0, the descriptors control 1"),
                ("identify-stuck", "identify", "IDENTIFY values [0, 0, 0, 0], want [255, 255, 0, 0]"),
                ("relay-keeps-tag", "relay-untag", "the ADP frame reached usb0 still tagged"),
                ("relay-leaks-media", "relay-untag", "an AAF stream frame from eth0 reached usb0")):
            with self.subTest(broken=broken):
                result = self.results(SimulatedGuest(broken))[check]
                self.assertEqual(result.verdict, "FAIL", result)
                self.assertIn(reason, result.detail)

    def test_another_controllers_responses_are_ignored(self):
        results = self.results(SimulatedGuest("foreign-controller-first"))
        self.assertEqual({r.verdict for r in results.values()}, {"PASS"}, results)

    def test_controls_are_read_in_the_current_configuration(self):
        guest = SimulatedGuest(configurations=2, current=1)
        results = self.results(guest)
        self.assertEqual(results["identify"].verdict, "PASS", results["identify"])
        self.assertEqual(guest.control_reads, [1, 1])
        self.assertEqual(results["aecp-descriptors"].data["current_configuration"], 1)


if __name__ == "__main__":
    checks.DISCOVERY_S = 2.0  # the simulated entity answers at once
    unittest.main(verbosity=2 if "-v" in sys.argv else 1, argv=[sys.argv[0]])
