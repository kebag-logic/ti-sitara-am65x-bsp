#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Self-tests of the virtual smoke set's host side: no QEMU, no image, no privilege.

usage: python3 -I tests/virtual/selftest.py [-v]

Covers the AVDECC frame codec, input detection and kernel-configuration
reading, guest-profile.sh on synthetic root trees (including its refusals),
and every smoke check against a simulated guest that either conforms or
carries the defect the check exists to catch.
"""

from __future__ import annotations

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

ENTITY_MAC = bytes.fromhex(image.ETH_MAC.replace(":", ""))
ENTITY_ID = av.entity_id_from_mac(ENTITY_MAC)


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

    def test_descriptors(self):
        entity = av.parse_entity_descriptor(entity_descriptor())
        self.assertEqual((entity["entity_id"], entity["entity_name"]), (ENTITY_ID, "Virtual entity"))
        self.assertEqual(av.descriptor_counts(configuration_descriptor({0x1A: 2})), {0x1A: 2})
        self.assertEqual(av.control_type(control_descriptor(av.CONTROL_TYPE_IDENTIFY, 0)),
                         av.CONTROL_TYPE_IDENTIFY)
        with self.assertRaises(ValueError):
            av.parse_entity_descriptor(configuration_descriptor({}))
        with self.assertRaises(ValueError):
            av.descriptor_counts(configuration_descriptor({1: 1})[:-2])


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


BUSYBOX_INITTAB = """::sysinit:/bin/mount -t proc proc /proc
::sysinit:/etc/init.d/rcS
ttyS3::respawn:/sbin/getty -L  ttyS3 115200 vt100 # GENERIC_SERIAL
::shutdown:/etc/init.d/rcK
"""
GPTP = '\t\t"exec /usr/sbin/flexptpd -i $IF -c $CONF -P $PRIO -q >> $LOG 2>&1"\n'
BRIDGE = ('\tdaemon milan-mediad \\\n\t\t-i "$IF" \\\n\t\t-D "hw:CARD=$CARD,DEV=0" \\\n'
          '\t\t-E "hw:CARD=$CARD,DEV=0" \\\n\t\t-C "hw:CARD=$CARD" \\\n\t\t-c "$USBCH"\n')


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
        self.assertNotIn("avb", (self.root / "etc/virtual-test/profile.txt").read_text())

    def test_avb_stack(self):
        (self.root / "etc/avb/avb.env").write_text("AVB_XSK=1,2\n")
        (self.root / "usr/sbin/avb-gptp.sh").write_text(GPTP)
        (self.root / "usr/sbin/milan-bridge.sh").write_text(BRIDGE)
        (self.root / "usr/sbin/avb-shaper.sh").write_text("tc qdisc replace dev eth0 root mqprio\n")
        self.assertEqual(self.profile().returncode, 0)
        self.assertTrue((self.root / "etc/avb/avb.env").read_text().endswith("AVB_XSK=\n"))
        self.assertIn("flexptpd -s -i $IF", (self.root / "usr/sbin/avb-gptp.sh").read_text())
        bridge = (self.root / "usr/sbin/milan-bridge.sh").read_text()
        self.assertNotIn("hw:CARD", bridge)
        self.assertEqual(bridge.count("\t\t-S 0 \\\n"), 1)
        self.assertIn("Virtual stand-in", (self.root / "usr/sbin/avb-shaper.sh").read_text())

    def test_refusals(self):
        (self.root / "etc/avb/avb.env").write_text("")
        (self.root / "usr/sbin/milan-bridge.sh").write_text(BRIDGE.replace('\t\t-C "hw:CARD=$CARD" \\\n', ""))
        result = self.profile()
        self.assertEqual(result.returncode, 1)
        self.assertIn("milan-bridge.sh no longer passes", result.stderr)
        (self.root / "etc/inittab").write_text("::sysinit:/sbin/openrc sysinit\n")
        self.assertIn("not the BSP's BusyBox init", self.profile().stderr)


# -- a simulated guest -----------------------------------------------------------------------


def available_frame() -> bytes:
    adpdu = struct.pack(">BBHQQI", av.SUBTYPE_ADP, av.ADP_ENTITY_AVAILABLE, (10 << 11) | 56,
                        ENTITY_ID, 0x001BC5BBEE031384, 0x8) + bytes(56 - 12)
    return av.ethernet(av.ADP_MULTICAST, ENTITY_MAC, av.ETHERTYPE_AVTP, adpdu)


def aem_response(command: bytes, status: int, payload: bytes) -> bytes:
    pdu = command[14:]
    target, controller, sequence, command_type = struct.unpack_from(">QQHH", pdu, 4)
    body = struct.pack(">BBHQQHH", av.SUBTYPE_AECP, av.AECP_AEM_RESPONSE,
                       (status << 11) | (12 + len(payload)), target, controller, sequence,
                       command_type) + payload
    return av.ethernet(command[6:12], ENTITY_MAC, av.ETHERTYPE_AVTP, body)


def entity_descriptor(entity_id: int = ENTITY_ID) -> bytes:
    d = bytearray(312)
    struct.pack_into(">HHQQ", d, 0, av.DESCRIPTOR_ENTITY, 0, entity_id, 0x001BC5BBEE031384)
    d[48:62] = b"Virtual entity"
    struct.pack_into(">HH", d, 308, 1, 0)
    return bytes(d)


def configuration_descriptor(counts: dict[int, int]) -> bytes:
    d = bytearray(74)
    struct.pack_into(">HHHH", d, 0, av.DESCRIPTOR_CONFIGURATION, 0, 0, 0)
    struct.pack_into(">HH", d, 70, len(counts), 74)
    return bytes(d) + b"".join(struct.pack(">HH", k, v) for k, v in counts.items())


def control_descriptor(kind: int, index: int) -> bytes:
    d = bytearray(104)
    struct.pack_into(">HH", d, 0, av.DESCRIPTOR_CONTROL, index)
    struct.pack_into(">Q", d, 82, kind)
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


class SimulatedGuest:
    """A guest whose entity, gadget and relay behave as the Milan bridge image's do, unless broken."""

    def __init__(self, broken: str = "", files=("tdm8-uac2.sh", "milan-ctrld", "control-relay.sh")):
        self.broken, self.files, self.identify = broken, set(files), 0
        self.eth, self.usb = Port(), Port()
        self.eth.on_send, self.usb.on_send = self.from_eth, self.from_usb

    def run(self, command: str, _seconds: float = 60.0):
        if command.startswith("[ -x /usr/sbin/"):
            return (0 if command.split("/")[-1].rstrip(" ]") in self.files else 1), ""
        if command.startswith("uname -m"):
            cpus = 1 if self.broken == "one-cpu" else 4
            return 0, f"aarch64\n7.1.0-rt\n#1 SMP PREEMPT_RT\n{cpus}\neth0\nlo\nusb0\n"
        if "gadget-up" in command:
            up = "0" if self.broken == "gadget-binds" else "1"
            return 0, (f"profile=/etc/avb/uac2-milan.env\nup_rc={up}\nfunctions=ncm.usb0 uac2.0\n"
                       "links=ncm.usb0 uac2.0\nudc=\nncm_id=WINNCM\ndown_rc=0\nafter=removed\n")
        return 0, ""  # pidof, control-relay.sh status

    def from_eth(self, frame: bytes) -> None:
        adp = av.parse_adp(frame)
        if adp and adp.message_type == av.ADP_ENTITY_DISCOVER:
            if adp.entity_id == 0 and self.broken != "silent":
                self.eth.inbox.append(available_frame())
            relayed = frame if self.broken == "relay-keeps-tag" else av.untagged(frame)[0]
            self.usb.inbox.append(relayed)
            return
        pdu = av.avtp_payload(frame)
        if pdu and pdu[0] == 0x02 and self.broken == "relay-leaks-media":
            self.usb.inbox.append(frame)
        if pdu and pdu[0] == av.SUBTYPE_AECP:
            self.eth.inbox.append(self.answer(frame))

    def from_usb(self, frame: bytes) -> None:
        self.eth.inbox.append(frame)

    def answer(self, command: bytes) -> bytes:
        command_type = struct.unpack_from(">H", command, 14 + 22)[0]
        payload = command[14 + 24:]
        if command_type == av.CMD_READ_DESCRIPTOR:
            kind, index = struct.unpack_from(">HH", payload, 4)
            named = ENTITY_ID ^ 1 if self.broken == "entity-mismatch" else ENTITY_ID
            descriptor = {av.DESCRIPTOR_ENTITY: lambda: entity_descriptor(named),
                          av.DESCRIPTOR_CONFIGURATION: lambda: configuration_descriptor({0x1A: 2}),
                          av.DESCRIPTOR_CONTROL: lambda: control_descriptor(
                              0x90E0F00000000005 if index == 0 else av.CONTROL_TYPE_IDENTIFY, index),
                          }[kind]()
            return aem_response(command, 0, payload[:4] + descriptor)
        if command_type == av.CMD_SET_CONTROL and self.broken != "identify-stuck":
            self.identify = payload[4]
        return aem_response(command, 0, payload[:4] + bytes([self.identify]))


class ConsoleLog(unittest.TestCase):
    """The console log never carries the kernel banner's build user and host."""

    def test_banner_split_across_reads_is_redacted(self):
        with tempfile.TemporaryDirectory(prefix="vt-console-") as scratch:
            path, log = Path(scratch) / "console", Path(scratch) / "console.log"
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            server.bind(str(path))
            server.listen(1)
            console = machine.Console(path, log)
            peer, _ = server.accept()
            peer.sendall(b"[    0.000000] Linux version 7.1.0-x (some")
            with console.changed:  # the first part is read before the rest is sent
                console.changed.wait_for(lambda: console.buffer.endswith(b"(some"), 5)
            peer.sendall(b"one@buildhost) (gcc) #1 SMP\r\nVIRTUAL-TEST-READY 7.1.0-x\r\n")
            peer.close()
            with console.changed:
                console.changed.wait_for(lambda: console.closed, 5)
            console.close()
            server.close()
            written = log.read_bytes()
            self.assertNotIn(b"buildhost", written)
            self.assertIn(b"Linux version 7.1.0-x (<build user>@<build host>) (gcc)", written)
            self.assertIn(b"VIRTUAL-TEST-READY 7.1.0-x\r\n", written)
            self.assertIn(b"buildhost", bytes(console.buffer))  # the checks still see the raw stream

    def test_other_parentheses_are_kept(self):
        line = b"Linux version 7.1.0 (gcc 16.1) and mail (a@b) elsewhere"
        self.assertEqual(machine.redact(line), line)


class Checks(unittest.TestCase):
    def verdicts(self, guest: SimulatedGuest) -> dict[str, str]:
        return {r.name: r.verdict for r in checks.SmokeSet(guest).run()}

    def test_conforming_guest_passes(self):
        self.assertEqual(set(self.verdicts(SimulatedGuest()).values()), {"PASS"})

    def test_public_image_skips_what_it_lacks(self):
        verdicts = self.verdicts(SimulatedGuest(files=("tdm8-uac2.sh",)))
        self.assertEqual(verdicts, {"guest": "PASS", "configfs-gadget": "PASS",
                                    "adp-discovery": "SKIP", "aecp-descriptors": "SKIP",
                                    "identify": "SKIP", "relay-untag": "SKIP"})

    def test_each_defect_fails_its_check(self):
        for broken, check in (("one-cpu", "guest"), ("gadget-binds", "configfs-gadget"),
                              ("silent", "adp-discovery"), ("entity-mismatch", "aecp-descriptors"),
                              ("identify-stuck", "identify"), ("relay-keeps-tag", "relay-untag"),
                              ("relay-leaks-media", "relay-untag")):
            with self.subTest(broken=broken):
                self.assertEqual(self.verdicts(SimulatedGuest(broken))[check], "FAIL")


if __name__ == "__main__":
    checks.DISCOVERY_S = 2.0  # the simulated entity answers at once
    unittest.main(verbosity=2 if "-v" in sys.argv else 1, argv=[sys.argv[0]])
