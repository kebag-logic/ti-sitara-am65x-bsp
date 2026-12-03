#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Self-tests of the virtual smoke set's host side: no QEMU, no image, no privilege.

usage: python3 -I tests/virtual/selftest.py [-v]

What it covers, each with a failing case:
- the AVDECC frame codec, against hand-written wire vectors and each length
  and offset boundary;
- input detection, kernel-configuration reading, and preparation's refusals:
  truncated, corrupt and damaged gzip and xz data, a missing tool, a
  profile refusal, a corrupt tarball, a stale cache record, a guest
  prepared under a pin since removed, and a file name the input chose that
  is absolute, has "..", holds a NUL or leads outside through a link;
- run.py's usage errors and exit statuses; a QEMU that is missing, exits,
  is killed by a signal, or runs without opening its console socket, with
  the one line smoke prints for each; and boot's line for each way QEMU ends;
- guest-profile.sh on synthetic root trees: each change it makes, each of
  its refusals, the bytes and modes it keeps, that no image script runs on
  the host, and that it reads and writes no path through a link or a FIFO;
- the console log's redaction;
- every smoke check against a simulated guest that either conforms or
  carries the defect the check exists to catch, its FAIL checked for its
  stated reason.
The profile tests need sh, bash and sha256sum, and run the one-line refusal
cases under dash too where it is installed; the tests that stage a root
need fakeroot, tar and mke2fs (tests/virtual/host-deps.sh), and are skipped,
saying so, on a host without them. Requirement VT-6 of docs/virtual-testing.md.
"""

from __future__ import annotations

import argparse
import contextlib
import gzip
import hashlib
import io
import lzma
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from collections import deque
from unittest import mock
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
# Octet offsets in an untagged frame: the AVTPDU follows the 14-octet Ethernet
# header, and the AEM fields sit where avdecc.py's layout puts them.
ETH_HEADER = 14
SUBTYPE_DATA = ETH_HEADER + 1  # sv, version and message_type
CONTROL_DATA_LENGTH = ETH_HEADER + 2  # status or valid_time, then control_data_length
TARGET_ENTITY_ID = ETH_HEADER + 4
CONTROLLER_ENTITY_ID = ETH_HEADER + av.COMMON_HEADER
SEQUENCE_ID = CONTROLLER_ENTITY_ID + 8
COMMAND_TYPE = SEQUENCE_ID + 2
AEM_PAYLOAD = ETH_HEADER + av.AEM_PAYLOAD
# In a READ_DESCRIPTOR response: configuration_index, reserved, then the
# descriptor, whose type and index come first.
RESPONSE_DESCRIPTOR_INDEX = AEM_PAYLOAD + 6


def staging_tools_missing() -> list[str]:
    """The staging tools this host lacks; /usr/sbin and /sbin count, as on Debian."""
    path = os.environ.get("PATH", "") + ":/usr/sbin:/sbin"
    return [tool for tool in STAGING_TOOLS if shutil.which(tool, path=path) is None]


class Codec(unittest.TestCase):
    """avdecc.py's frames and descriptors, against hand-written vectors and each boundary."""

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
        frame[SUBTYPE_DATA] |= 0x10  # version 1
        self.assertIsNone(av.parse_adp(bytes(frame)))
        frame = bytearray(available_frame())
        frame[SUBTYPE_DATA] |= 0x80  # sv set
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
        for bit in (0x10, 0x80):  # version 1, then sv
            with self.subTest(bit=bit):
                marked = bytearray(response)
                marked[SUBTYPE_DATA] |= bit
                self.assertIsNone(av.parse_aem_response(bytes(marked)))
        # control_data_length below the 12 octets after target_entity_id, in a
        # frame long enough to hold them: not an AEM PDU.
        short = bytearray(response)
        struct.pack_into(">H", short, CONTROL_DATA_LENGTH, av.AECP_HEADER_AFTER_TARGET - 1)
        self.assertIsNone(av.parse_aem_response(bytes(short)))
        unsolicited = bytearray(response)
        unsolicited[COMMAND_TYPE] |= 0x80
        self.assertTrue(av.parse_aem_response(bytes(unsolicited)).unsolicited)

    def test_identify_value_is_exactly_one_octet(self):
        self.assertEqual(av.identify_value(av.control_payload(2, b"\x00"), 2), 0)
        for payload in (av.control_payload(2, b"\xff\x00"), av.control_payload(2)):
            with self.subTest(payload=payload), self.assertRaisesRegex(ValueError, "malformed"):
                av.identify_value(payload, 2)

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
        self.assertEqual(av.descriptor_counts(configuration_descriptor({})), {})  # exactly the fixed part
        self.assertEqual(av.control_type(control_descriptor(av.CONTROL_TYPE_IDENTIFY, 0, values_offset=104,
                                                            length=106)), av.CONTROL_TYPE_IDENTIFY)
        identify = av.CONTROL_TYPE_IDENTIFY
        for what, bad in (
                ("a CONFIGURATION is no ENTITY", lambda: av.parse_entity_descriptor(configuration_descriptor({}))),
                ("current_configuration past the count",
                 lambda: av.parse_entity_descriptor(entity_descriptor(configurations=1, current=1))),
                ("counts past the end", lambda: av.descriptor_counts(configuration_descriptor({1: 1})[:-2])),
                ("counts inside the fixed part", lambda: av.descriptor_counts(configuration_descriptor({1: 1}, offset=70))),
                ("counts at 72, inside the 74 fixed octets",
                 lambda: av.descriptor_counts(configuration_descriptor({1: 1}, offset=72))),
                ("a CONFIGURATION one octet short", lambda: av.descriptor_counts(configuration_descriptor({})[:73])),
                ("a CONTROL cut at 90", lambda: av.control_type(control_descriptor(identify, 0)[:90])),
                ("a CONTROL one octet short", lambda: av.control_type(control_descriptor(identify, 0)[:103])),
                ("values_offset at 90", lambda: av.control_type(control_descriptor(identify, 0, values_offset=90))),
                ("values_offset at 100, inside the 104 fixed octets",
                 lambda: av.control_type(control_descriptor(identify, 0, values_offset=100))),
                ("values_offset past the descriptor",
                 lambda: av.control_type(control_descriptor(identify, 0, values_offset=106)))):
            with self.subTest(what), self.assertRaises(ValueError):
                bad()

    def test_descriptor_of_checks_what_was_asked(self):
        payload = av.read_descriptor(av.DESCRIPTOR_CONTROL, 1, 2)[:4] + control_descriptor(5, 1)
        self.assertEqual(av.descriptor_of(payload, av.DESCRIPTOR_CONTROL, 1, 2)[:4], b"\x00\x1a\x00\x01")
        for asked in ((av.DESCRIPTOR_CONTROL, 0, 2), (av.DESCRIPTOR_CONTROL, 1, 0),
                      (av.DESCRIPTOR_CONFIGURATION, 1, 2)):
            with self.subTest(asked=asked), self.assertRaisesRegex(ValueError, "answered with"):
                av.descriptor_of(payload, *asked)


class Inputs(unittest.TestCase):
    """Input detection and preparation's failures that need no staging tools."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="vt-selftest-"))

    def tearDown(self):
        shutil.rmtree(self.dir)

    def write(self, name: str, data: bytes) -> Path:
        """A file of that name and content in the test's directory."""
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

    def test_a_name_the_input_chose_stays_inside(self):
        """inside(): a name with "..", an absolute name, a NUL, and a link out of the root, absolute or relative,
        are refused; a plain name, and a link that stays inside, resolve below the root."""
        root, outside = self.dir / "root", self.dir / "outside"
        (root / "boot").mkdir(parents=True)
        outside.write_text("host file\n")
        (root / "boot/Image").write_text("kernel\n")
        (root / "boot/abs").symlink_to(outside)
        (root / "boot/rel").symlink_to("../../outside")
        (root / "boot/dir").symlink_to(self.dir)
        (root / "boot/kept").symlink_to("Image")
        for name, why in (("../outside", "is not a plain path inside the input"),
                          ("boot/../../outside", "is not a plain path inside the input"),
                          (str(outside), "is not a plain path inside the input"),
                          ("", "is not a plain path inside the input"),
                          ("boot/abs", "leads outside the input, through a symbolic link"),
                          ("boot/rel", "leads outside the input, through a symbolic link"),
                          ("boot/dir/outside", "leads outside the input, through a symbolic link")):
            with self.subTest(name=name), self.assertRaises(image.InputError) as raised:
                image.inside(root, name, "the name")
            self.assertEqual(str(raised.exception), f"the name {name!r} {why}")
        with self.assertRaises(image.InputError) as raised:
            image.inside(root, "boot/Image\0x", "the name")
        self.assertEqual(str(raised.exception), "the name holds a NUL byte")
        base = Path(os.path.realpath(root))
        self.assertEqual(image.inside(root, "boot/Image", "the name"), base / "boot/Image")
        self.assertEqual(image.inside(root, "boot/kept", "the name"), base / "boot/Image")
        self.assertEqual(image.plain_name("Image-6.12", "the name"), "Image-6.12")
        for name in ("../Image", "/Image", "a\0b"):
            with self.subTest(name=name), self.assertRaises(image.InputError):
                image.plain_name(name, "the name")

    def test_a_boot_partition_kernel_name_is_plain(self):
        """The kernel an extlinux.conf names on a FAT partition: a ".." or NUL in it is an InputError before mcopy
        runs; a plain name is copied. mtools are stand-ins here, so the test needs no FAT image."""
        stubs, conf, copied = self.dir / "stubs", self.dir / "extlinux.conf", self.dir / "mcopy-args"
        stubs.mkdir()
        for tool, body in (("mdir", "echo ::/extlinux"), ("mtype", f'cat "{conf}"'),
                           ("mcopy", f'printf "%s\\n" "$*" > "{copied}"')):
            (stubs / tool).write_text(f"#!/bin/sh\n{body}\n")
            (stubs / tool).chmod(0o755)
        disk = self.write("disk.img", b"")
        with mock.patch.dict(os.environ, {"PATH": f"{stubs}:{os.environ['PATH']}"}):
            for name, why in (("/../Image", "the boot partition's kernel name '../Image' is not a plain path "
                                            "inside the input"),
                              ("/boot/../../Image", "the boot partition's kernel name 'boot/../../Image' is not a "
                                                    "plain path inside the input"),
                              ("/Image\0x", "the boot partition's kernel name holds a NUL byte")):
                with self.subTest(name=name):
                    conf.write_text(f"label a\n  kernel {name}\n")
                    copied.unlink(missing_ok=True)
                    with self.assertRaises(image.InputError) as raised:
                        image._fat_kernel(disk, 0, self.dir / "kernel")
                    self.assertEqual(str(raised.exception), why)
                    self.assertFalse(copied.exists())
            conf.write_text("label a\n  kernel /Image-6.12\n")
            self.assertEqual(image._fat_kernel(disk, 0, self.dir / "kernel"), "/Image-6.12")
            self.assertEqual(copied.read_text(), f"-n -i {disk}@@0 ::/Image-6.12 {self.dir / 'kernel'}\n")

    def test_a_bundle_names_its_rootfs_inside_itself(self):
        """A RAUC manifest whose rootfs filename leaves the bundle (.., absolute, NUL, a link) is an InputError,
        and the file it names is never read."""
        outside = self.dir / "outside.tar"
        with tarfile.open(outside, "w") as archive:
            archive.addfile(tarfile.TarInfo("sbin/init"), io.BytesIO(b""))
        stub = self.dir / "unsquashfs"
        stub.write_text('#!/bin/sh\n# -no-xattrs -d DIR BUNDLE: DIR becomes a copy of the template.\n'
                        f'cp -a "{self.dir / "template"}" "$3"\n')
        stub.chmod(0o755)
        for filename, link in (("../../outside.tar", None), (str(outside), None), ("rootfs.tar\0x", None),
                               ("rootfs.tar", str(outside)), ("rootfs.tar", "../../outside.tar")):
            with self.subTest(filename=filename, link=link):
                template, scratch = self.dir / "template", self.dir / "scratch"
                for path in (template, scratch):
                    remove(path)
                template.mkdir()
                scratch.mkdir()
                (template / "manifest.raucm").write_text(f"[image.rootfs]\nfilename={filename}\n")
                if link:
                    (template / "rootfs.tar").symlink_to(link)
                with mock.patch.dict(os.environ, {"UNSQUASHFS": str(stub)}), \
                        self.assertRaisesRegex(image.InputError, "its rootfs filename"):
                    image._raucb_rootfs(self.dir / "bundle.raucb", scratch)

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

    def test_damaged_compressed_input_is_an_input_error(self):
        """Truncated or corrupt gzip and xz data: one line of reason, from detect() and from decompression."""
        mbr = bytes(510) + b"\x55\xaa"
        image_gz = gzip.compress(mbr + os.urandom(1 << 16))
        image_xz = bytearray(lzma.compress(mbr))
        image_xz[len(image_xz) // 2] ^= 0xFF
        zeros_gz = gzip.compress(mbr + bytes(1 << 16))
        bad_crc = bytearray(zeros_gz)
        bad_crc[-8] ^= 0xFF  # the trailer's CRC-32
        bad_block = bytearray(zeros_gz)
        bad_block[10] |= 0b110  # the first deflate block's type, after the 10-octet header: 3 is reserved
        for name, data, error in (("truncated.img.gz", image_gz[:20], "EOFError"),  # cut inside the first block
                                  ("corrupt.img.xz", bytes(image_xz), "lzma.LZMAError"),
                                  # detect() passes, decompression fails
                                  ("half.img.gz", image_gz[:len(image_gz) // 2], "EOFError"),
                                  ("crc.img.gz", bytes(bad_crc), "gzip.BadGzipFile"),
                                  ("block.img.gz", bytes(bad_block), "zlib.error")):
            with self.subTest(name), self.assertRaisesRegex(image.InputError,
                                                            rf"compressed data is damaged \({error}: "):
                image.prepare(self.write(name, data), self.dir / "work", lambda _line: None)
        result = run_py("prepare", str(self.dir / "truncated.img.gz"), "--work", str(self.dir / "work"))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(len(result.stderr.strip().splitlines()), 1, result.stderr)
        self.assertIn("compressed data is damaged (EOFError", result.stderr)

    def test_unknown_required_check_is_a_usage_error(self):
        """Exit 2 before preparing anything: the input does not even exist."""
        result = run_py("smoke", str(self.dir / "absent.img"), "--require", "guest,configfs-gadet")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("unknown checks ['configfs-gadet']", result.stderr)
        self.assertNotIn("no such file", result.stderr)
        self.assertEqual(run.required("all"), set(checks.SmokeSet.CHECKS))
        self.assertEqual(run.required("guest,identify"), {"guest", "identify"})

    def test_missing_tool_is_an_input_error(self):
        with self.assertRaisesRegex(image.InputError, "not-a-tool is not installed"):
            image._run("not-a-tool", "--version")
        lines = "; ".join(f"echo line {n} >&2" for n in range(1, 8))
        with self.assertRaises(image.InputError) as raised:
            image._run("sh", "-c", f"{lines}; exit 3")
        self.assertEqual(str(raised.exception), "sh failed (exit status 3):\n"
                         + "\n".join(f"line {n}" for n in range(3, 8)))  # the last STDERR_LINES


def run_py(*args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    """run.py with these arguments in a fresh interpreter; its exit status and output."""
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
        """A root file system tarball with a BusyBox inittab, an init and these files."""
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
        # A cache record that does not read back whole is stale: the guest is made again.
        stamp_file = guest.root_disk.parent / "prepared.json"
        for damaged in ("{not json", "[]", '{"stamp": 1}', b"\xff\xfe"):
            with self.subTest(damaged=damaged):
                (stamp_file.write_bytes if isinstance(damaged, bytes) else stamp_file.write_text)(damaged)
                logged.clear()
                self.assertEqual(image.prepare(source, self.dir / "work", logged.append), guest)
                self.assertFalse(any(line.startswith("reusing ") for line in logged), logged)

    def test_a_removed_pin_makes_the_guest_again(self):
        """A guest prepared under a pin is not reused once the pin is gone: the profile runs again, and refuses."""
        tools = self.dir / "tools"
        (tools / "kernel").mkdir(parents=True)
        for name in ("guest-profile.sh", "stage-root.sh", "image.py", "kernel/virt.config"):
            shutil.copy2(HERE / name, tools / name)
        (tools / "profile-pins.txt").write_text(pin_line("avb-gptp.sh", GPTP))
        config = "".join(f"{name}={value}\n" for name, value in image.required_options().items())
        kernel = gzip.compress(b"Image IKCFG_ST" + gzip.compress(config.encode()) + b"IKCFG_ED")
        source = self.tarball({"boot/Image.gz": kernel, "usr/sbin/avb-gptp.sh": GPTP})
        saved = image.HERE
        image.HERE = tools
        try:
            logged = []
            image.prepare(source, self.dir / "work", logged.append)
            image.prepare(source, self.dir / "work", logged.append)
            self.assertTrue(logged[-1].startswith("reusing "), logged)
            (tools / "profile-pins.txt").write_text("# no version listed\n")
            logged.clear()
            with self.assertRaises(image.InputError) as raised:
                image.prepare(source, self.dir / "work", logged.append)
            self.assertFalse(any(line.startswith("reusing ") for line in logged), logged)
            self.assertIn(f"guest-profile: avb-gptp.sh (sha256 {hashlib.sha256(GPTP.encode()).hexdigest()}) "
                          "is not a version tests/virtual/profile-pins.txt lists", str(raised.exception))
        finally:
            image.HERE = saved

    def test_profile_refusal_reaches_the_user(self):
        source = self.tarball({"etc/avb/avb.env": "AVB_XSK=1,2\n",
                               "usr/sbin/avb-gptp.sh": GPTP.replace("-i $IF", "-I $IF")})
        result = run_py("prepare", str(source), "--work", str(self.dir / "work"))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("stage-root.sh failed (exit status 1)", result.stderr)
        self.assertIn("guest-profile: avb-gptp.sh (sha256 ", result.stderr)
        self.assertIn(") is not a version tests/virtual/profile-pins.txt lists", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_a_kernel_link_out_of_the_root_is_refused(self):
        """/boot/Image as a link out of the staged root, absolute or relative: an InputError, nothing copied."""
        config = "".join(f"{name}={value}\n" for name, value in image.required_options().items())
        host_kernel = self.dir / "host-kernel"
        host_kernel.write_bytes(gzip.compress(b"Image IKCFG_ST" + gzip.compress(config.encode()) + b"IKCFG_ED"))
        for target in (str(host_kernel), "../" * 12 + str(host_kernel).lstrip("/")):
            with self.subTest(target=target):
                source = self.tarball({})
                with tarfile.open(source, "a") as archive:
                    info = tarfile.TarInfo("boot/Image")
                    info.type, info.linkname = tarfile.SYMTYPE, target
                    archive.addfile(info)
                with self.assertRaisesRegex(image.InputError, "its kernel 'boot/Image' leads outside the input"):
                    image.prepare(source, self.dir / "work", lambda _line: None)
                self.assertEqual([p.name for p in (self.dir / "work").rglob("Image")], [])

    def test_a_member_out_of_the_root_is_never_written(self):
        """Tar members named with "..", absolutely, or below a link out of the root: nothing is written outside the
        staged root. tar refuses a ".." member and a member below such a link, so prepare is an InputError; it
        unpacks an absolute name below the root, so that input still gives a guest."""
        outside = self.dir / "outside"
        outside.mkdir()
        config = "".join(f"{name}={value}\n" for name, value in image.required_options().items())
        kernel = gzip.compress(b"Image IKCFG_ST" + gzip.compress(config.encode()) + b"IKCFG_ED")
        for member, link, refused in (("../../../outside/dotdot", None, True), (f"{outside}/absolute", None, False),
                                      ("etc/init.d/S99x", str(outside), True),
                                      ("etc/init.d/S99x", "../../outside", True)):
            with self.subTest(member=member, link=link):
                remove(self.dir / "work")
                source = self.tarball({"boot/Image.gz": kernel})
                with tarfile.open(source, "a") as archive:
                    if link:
                        info = tarfile.TarInfo("etc/init.d")  # after the tarball's own etc/init.d directory
                        info.type, info.linkname = tarfile.SYMTYPE, link
                        archive.addfile(info)
                    info = tarfile.TarInfo(member)
                    info.size = 7
                    archive.addfile(info, io.BytesIO(b"escaped"))
                if refused:
                    with self.assertRaisesRegex(image.InputError, "stage-root.sh failed"):
                        image.prepare(source, self.dir / "work", lambda _line: None)
                else:
                    image.prepare(source, self.dir / "work", lambda _line: None)
                self.assertEqual(list(outside.iterdir()), [])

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
# Board-shaped avb-gptp.sh and milan-bridge.sh: settings and helpers as stubs,
# then a start() with the board's commands, comments and blank lines, then the
# dispatch. The profile tests pin these exact texts as read versions.
GPTP_START = r'''start() {
	[ -d "/sys/class/net/$IF" ] || die "no $IF (booted without the ethcap label?)"
	[ -r "$CONF" ] || die "no $CONF"

	mkdir -p "$RUN"

	if running; then
		echo "avb-gptp: flexptpd already running (pid $(cat "$PIDF"))"
		return 0
	fi

	# out of a login's cgroup, if start was typed in one (avb-cgroup.sh)
	/usr/sbin/avb-cgroup.sh daemons $$ || die "flexptpd would start in a login's cgroup"

	# the shell execs flexptpd, so the pid file names the daemon; -P puts
	# every thread of it on SCHED_FIFO
	start-stop-daemon -S -b -m -p "$PIDF" -x /bin/sh -- -c \
		"exec /usr/sbin/flexptpd -i $IF -c $CONF -P $PRIO -q >> $LOG 2>&1"

	sleep 1

	running || die "flexptpd exited at once (see $LOG)"
	echo "avb-gptp: flexptpd pid $(cat "$PIDF") on $IF, SCHED_FIFO $PRIO"
}
'''
GPTP = r'''#!/bin/sh
# exec /usr/sbin/flexptpd -i $IF in a comment is no command
set -e
IF=${AVB_INTERFACE:-eth0}
RUN=/run/avb
PIDF=$RUN/flexptpd.pid
die() { echo "avb-gptp: $*" >&2; exit 1; }
running() { [ -f "$PIDF" ] && kill -0 "$(cat "$PIDF")" 2>/dev/null; }
''' + GPTP_START + r'''
stop() { start-stop-daemon -K -q -p "$PIDF" || true; }

case "${1:-status}" in
start)   start ;;
stop)    stop ;;
restart) stop; start ;;
*) echo "usage: $0 {start|stop|restart|status}" >&2; exit 1 ;;
esac
'''
BRIDGE_MEDIAD = r'''	daemon milan-mediad \
		-i "$IF" \
		$xsk \
		-D "hw:CARD=$CARD,DEV=0" \
		-E "hw:CARD=$CARD,DEV=0" \
		-C "hw:CARD=$CARD" \
		-c "$USBCH" \
'''
BRIDGE_START = r'''start() {
	if [ -n "$CGROUP_HELPER" ]; then
		"$CGROUP_HELPER" daemons $$ || return 1
	fi
	mkdir -p "$RUN"
	# the journal's directory, or, when it is a link not yet resolving, its target
	jdir=$(dirname "$JOURNAL")
	if [ ! -d "$jdir" ]; then
		mkdir -p "$(readlink "$jdir" || echo "$jdir")"
	fi

	nosrp=
	shaper=
	if [ "$SRP" = none ]; then
		nosrp=-n
	elif [ -r "$RUN/shaper-class-a" ]; then
		shaper="-Q $(cat "$RUN/shaper-class-a")"
	fi

	daemon milan-ctrld \
		-i "$IF" \
		-B auto \
		-e "$ENTITY" \
		-V "$VID" \
		-N "$JOURNAL" \
		$nosrp \
		$shaper \
		-s || return 1

	pid=$(cat "$(pidf milan-ctrld)")
	chrt -f -p "$PRIO" "$pid" >/dev/null
	echo "milan-bridge: milan-ctrld pid $pid on $IF, SCHED_FIFO $PRIO"

	# each thread sets its own priority and CPU; it waits for the gadget.
	xsk=
	if [ -n "$XSK" ]; then
		xsk="-x $XSK"
	fi
''' + BRIDGE_MEDIAD + r'''		-t "$TCH" \
		-l "$LCH" \
		-o "$PTO" \
		-L "$LEVEL" \
		-M "$LEVEL_MAX" \
		-R "$INFLIGHT" \
		-Q "$QUEUE" \
		-P "$MPRIO" \
		-a "$CPU" \
		-b "$RXCPU" \
		-A "$PLAYCPU" \
		-s || return 1

	pid=$(cat "$(pidf milan-mediad)")
	echo "milan-bridge: milan-mediad pid $pid on hw:CARD=$CARD ($USBCH channels each way): talkers" \
	     "($TCH) SCHED_FIFO $MPRIO on CPU $CPU, listeners ($LCH) on CPU $RXCPU, playout on CPU $PLAYCPU"
}
'''
BRIDGE = r'''#!/bin/sh
XSK=${AVB_XSK-1,2}
CARD=${AVB_GADGET_CARD:-MilanUSB}
pidf() { echo "$RUN/$1.pid"; }
daemon() { start-stop-daemon -S -b -m -p "$(pidf "$1")" -x "/usr/sbin/$1" -- "$@"; }
''' + BRIDGE_START + r'''
stop() { :; }
case "${1:-status}" in
start)   start ;;
stop)    stop ;;
journal-path) printf '%s\n' "$JOURNAL" ;;
*) echo "usage: $0 {start|stop|status}" >&2; exit 1 ;;
esac
'''
# A board-shaped avb-shaper.sh: its settings, the vlan_up() the profiled
# start() keeps, and the board's start(); the rest is stubs.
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


def start_lines(text: str) -> tuple[int, int]:
    """The first and last line of a fixture's start(): its "start() {" line and the first "}" line after it."""
    lines = text.splitlines()
    first = lines.index("start() {")
    return first + 1, lines.index("}", first) + 1


def pin_line(name: str, text: str, lines: tuple[int, int] | None = None) -> str:
    """A profile-pins.txt line listing this exact text of the script NAME."""
    first, last = lines or start_lines(text)
    return f"{name} {hashlib.sha256(text.encode()).hexdigest()} {first} {last}\n"


# Constructs that change what a pinned script runs, each added to it. Each is a version the pins do not list, so the profile
# refuses it before changing anything. The marker probes would run code on the host if anything read the
# script by running a shell on it.
VERSION_PROBES = (
    ("start unset after its definition", "unset -f start\n"),
    ("start aliased away", "alias start=other\n"),
    ("an alias that runs more than start", "alias start='echo EXTRA; start'\n"),
    ("start redefined in an else", 'if [ -n "" ]; then :; else start() { echo other; }; fi\n'),
    ("start redefined after ||", '[ -n "" ] || start() { echo other; }\n'),
    ("start redefined in an until", 'until [ -n "" ]; do start() { echo other; }; break; done\n'),
    ("start redefined in a case arm", "case x in x) start() { echo other; } ;; esac\n"),
    ("exit before the dispatch", "exit 0\n"),
    ("exec before the dispatch", "exec echo EXEC\n"),
    ("a loop before the dispatch", "while false; do :; done\n"),
    ("printf defined", 'printf() { touch "{marker}"; }\n'),
    ("echo defined", 'echo() { touch "{marker}"; }\n'),
    ("[ defined", '[() { touch "{marker}"; }\n'),
    ("set defined", "set() { :; }\n"),
    ("a command that would run", 'touch "{marker}"\n'),
)


# Every path below ROOT guest-profile.sh reads or writes, and every directory on the way (VT-5).
PROFILE_PATHS = ("etc", "etc/inittab", "etc/virtual-test", "etc/virtual-test/profile.txt",
                 "etc/virtual-test/early", "etc/virtual-test/ready", "etc/network", "etc/network/interfaces",
                 "etc/fstab", "etc/init.d", "etc/init.d/S04watchdog", "etc/init.d/S05growrootfs",
                 "etc/init.d/S41ptp0prio", "etc/init.d/S99bootgood", "usr", "usr/sbin",
                 "usr/sbin/avb-shaper.sh", "usr/sbin/avb-gptp.sh", "usr/sbin/milan-bridge.sh")
# Shells the profile's diagnostics are checked under: sh always, dash (Debian's sh) where installed.
SHELLS = tuple(shell for shell in ("sh", "dash", "bash") if shutil.which(shell))


def remove(path: Path) -> None:
    """Remove PATH, a directory tree, a file or a link (never followed), if it is there."""
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def snapshot(path: Path) -> dict[str, bytes] | None:
    """Every file below PATH (or PATH itself) with its bytes; None when nothing is there."""
    if path.is_file():
        return {"": path.read_bytes()}
    if path.is_dir():
        return {str(f.relative_to(path)): f.read_bytes() for f in sorted(path.rglob("*")) if f.is_file()}
    return None


class Profile(unittest.TestCase):
    """guest-profile.sh against the shapes of the BSP's files it adapts.

    Each test runs a copy of the profile beside its own profile-pins.txt, which lists the board-shaped fixtures
    above, so a fixture stands for a version a maintainer has read. The shipped list is tested on its own.
    """

    AVB_ENV = "AVB_INTERFACE=eth0\nAVB_XSK=1,2; AVB_CONTROL_RELAY=yes\n"  # a compound line stays as it is
    BOARD = {"avb-gptp.sh": GPTP, "milan-bridge.sh": BRIDGE, "avb-shaper.sh": SHAPER}

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="vt-profile-"))
        self.root = self.dir / "root"
        self.make_root()
        self.tools = self.dir / "tools"
        self.tools.mkdir()
        for script in HERE.glob("*.sh"):
            shutil.copy2(script, self.tools)
        self.pins("".join(pin_line(name, text) for name, text in self.BOARD.items()))
        self.marker = self.dir / "ran-on-the-host"

    def tearDown(self):
        shutil.rmtree(self.dir)

    def make_root(self) -> None:
        """The test's root: a BusyBox inittab, an fstab with an SD card line, one init script."""
        for sub in ("etc/init.d", "etc/network", "etc/avb", "usr/sbin"):
            (self.root / sub).mkdir(parents=True)
        (self.root / "etc/inittab").write_text(BUSYBOX_INITTAB)
        (self.root / "etc/network/interfaces").write_text("auto eth0\niface eth0 inet dhcp\n")
        (self.root / "etc/fstab").write_text("proc /proc proc defaults 0 0\n/dev/mmcblk1p4 /mnt/sd ext4 defaults 0 2\n")
        (self.root / "etc/init.d/S05growrootfs").write_text("#!/bin/sh\nresize\n")

    def pins(self, text: str) -> None:
        """The profile-pins.txt the copied profile reads."""
        (self.tools / "profile-pins.txt").write_text("# test pins\n" + text)

    def profile(self, shell: str = "sh") -> subprocess.CompletedProcess:
        """guest-profile.sh under SHELL on the test's root; its exit status and output."""
        return subprocess.run([shell, str(self.tools / "guest-profile.sh"), str(self.root),
                               image.ETH_MAC, image.USB_MAC], capture_output=True, text=True, timeout=60)

    def avb_stack(self, changed: dict[str, str] | None = None) -> None:
        """avb.env and the three AVB scripts the profile adapts, as the board has them unless changed."""
        files = {"etc/avb/avb.env": self.AVB_ENV,
                 **{f"usr/sbin/{name}": text for name, text in self.BOARD.items()}}
        for path, text in {**files, **(changed or {})}.items():
            (self.root / path).write_text(text)
            (self.root / path).chmod(0o755)

    def refused(self, why: str, shell: str = "sh") -> None:
        """The profile exits 1 with this reason as its one line of error output."""
        result = self.profile(shell)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(result.stderr, f"guest-profile: {why}\n")

    def avb_notes(self) -> list[str]:
        """The profile's notes about the AVB scripts."""
        notes = (self.root / "etc/virtual-test/profile.txt").read_text().splitlines()
        return [line for line in notes if line.startswith(("avb", "milan"))]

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
        self.assertEqual(self.avb_notes(), [])

    def test_avb_stack(self):
        self.avb_stack()
        result = self.profile()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "etc/avb/avb.env").read_text(), self.AVB_ENV)  # never edited
        gptp = (self.root / "usr/sbin/avb-gptp.sh").read_text()
        self.assertIn('\t\t"exec /usr/sbin/flexptpd -s -i $IF -c $CONF', gptp)
        self.assertEqual(gptp.count("flexptpd -s -i"), 1)
        bridge = (self.root / "usr/sbin/milan-bridge.sh").read_text()
        self.assertNotIn('"hw:CARD=$CARD,DEV=0"', bridge)
        self.assertNotIn("$xsk", bridge)
        self.assertIn('\t\t-i "$IF" \\\n\t\t-S 0 \\\n\t\t-c "$USBCH" \\\n', bridge)
        notes = self.avb_notes()
        self.assertEqual(len(notes), 3, notes)
        for name, board in self.BOARD.items():
            with self.subTest(name):
                path = self.root / "usr/sbin" / name
                self.assertEqual(path.stat().st_mode & 0o777, 0o755)
                # Every line outside the pinned start() is the board's, byte for byte, in place.
                first, last = start_lines(board)
                before, after = board.splitlines(True)[:first - 1], board.splitlines(True)[last:]
                result = path.read_text().splitlines(True)
                self.assertEqual(result[:first - 1], before)
                self.assertEqual(result[len(result) - len(after):], after)
                self.assertTrue(any(line.startswith(f"{name} (sha256 "
                                                    f"{hashlib.sha256(board.encode()).hexdigest()}): "
                                                    f"start(), lines {first}-{last}, replaced: ")
                                    for line in notes), notes)
                for shell in ("sh", "bash"):
                    self.assertEqual(subprocess.run([shell, "-n", str(path)]).returncode, 0)

    def test_another_avb_stack_is_left_alone(self):
        """An avb.env without the Milan bridge's scripts (the myir board's) changes nothing."""
        myir = "AVB_INTERFACE=eth1\nAVB_VLAN_ID=2\nPW_HELPER_DIR=/opt/pipewire-helper\nUAC2_SRATE=48000\n"
        (self.root / "etc/avb/avb.env").write_text(myir)
        (self.root / "etc/init.d/S95avb").write_text("#!/bin/sh\n/usr/sbin/setup-uac2-gadget.sh\n")
        result = self.profile()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "etc/avb/avb.env").read_text(), myir)
        self.assertEqual(self.avb_notes(), [])

    def test_profiled_shaper_makes_only_the_vlan(self):
        """The profiled avb-shaper.sh start: the board's vlan_up runs, ethtool and mqprio do not."""
        self.avb_stack()
        self.assertEqual(self.profile().returncode, 0)
        stubs, calls = self.dir / "stubs", self.dir / "calls"
        stubs.mkdir()
        for tool in ("ip", "tc", "ethtool"):
            (stubs / tool).write_text(f'#!/bin/sh\necho "{tool} $*" >> "{calls}"\n')
            (stubs / tool).chmod(0o755)
        env = {**os.environ, "PATH": f"{stubs}:{os.environ['PATH']}", "AVB_ENV": "/nonexistent",
               "AVB_INTERFACE": "lo", "AVB_RUN_DIR": str(self.dir / "run")}
        started = subprocess.run(["sh", str(self.root / "usr/sbin/avb-shaper.sh"), "start"],
                                 capture_output=True, text=True, env=env)
        self.assertEqual(started.returncode, 0, started.stderr)
        self.assertIn("no hardware shaper", started.stdout)
        self.assertEqual(calls.read_text().splitlines(),
                         ["ip link add link lo name lo.2 type vlan id 2 egress-qos-map 3:3 2:2",
                          "ip link set lo.2 up", "tc qdisc del dev lo root"])

    def test_unlisted_versions_are_refused_unchanged(self):
        """A version the pins do not list is refused before any change, with nothing of it run on the host."""
        dispatch = 'case "${1:-status}" in\n'
        for name, board in self.BOARD.items():
            for what, added in VERSION_PROBES:
                first_line = added[:-1] + "; start() {\n"
                for where, text in (("before the dispatch", board.replace(dispatch, added + dispatch, 1)),
                                    ("after the first closing brace", board.replace("\n}\n", "\n}; " + added, 1)),
                                    ("on start()'s first line", board.replace("start() {\n", first_line, 1))):
                    text = text.replace("{marker}", str(self.marker))
                    with self.subTest(script=name, probe=what, where=where):
                        self.avb_stack({f"usr/sbin/{name}": text})
                        digest = hashlib.sha256(text.encode()).hexdigest()
                        self.refused(f"{name} (sha256 {digest}) is not a version tests/virtual/profile-pins.txt "
                                     "lists; read its start() before listing it")
                        self.assertEqual((self.root / "usr/sbin" / name).read_text(), text)
                        self.assertFalse(self.marker.exists())
        # One byte of layout makes another version too: a comment changed.
        changed = GPTP.replace("# exec /usr/sbin/flexptpd", "#  exec /usr/sbin/flexptpd")
        self.avb_stack({"usr/sbin/avb-gptp.sh": changed})
        self.refused(f"avb-gptp.sh (sha256 {hashlib.sha256(changed.encode()).hexdigest()}) is not a version "
                     "tests/virtual/profile-pins.txt lists; read its start() before listing it")

    def test_a_listed_version_is_never_run(self):
        """A listed version is edited by its lines only: commands and functions in it never run on the host."""
        hostile = GPTP.replace('case "${1:-status}" in\n',
                               f'touch "{self.marker}"\nprintf() {{ touch "{self.marker}"; }}\n'
                               'case "${1:-status}" in\n', 1)
        self.pins(pin_line("avb-gptp.sh", hostile))
        (self.root / "usr/sbin/avb-gptp.sh").write_text(hostile)
        result = self.profile()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("flexptpd -s -i", (self.root / "usr/sbin/avb-gptp.sh").read_text())
        self.assertFalse(self.marker.exists())

    def test_a_pin_must_name_start(self):
        """A pin must give start()'s "start() {" line and the first "}" line after it, or it is refused unchanged."""
        # A stop() over several lines puts another "}" line after start()'s own.
        text = GPTP.replace('stop() { start-stop-daemon -K -q -p "$PIDF" || true; }\n',
                            'stop() {\n\tstart-stop-daemon -K -q -p "$PIDF" || true\n}\n')
        lines = text.splitlines()
        first, last = start_lines(text)
        stop_end = lines.index("}", last) + 1
        # The "}" of vlan_up(), the last "}" line before the shaper's start().
        before = max(number for number, line in enumerate(SHAPER.splitlines()[:start_lines(SHAPER)[0] - 1], 1)
                     if line == "}")
        for name, script, pin in (("avb-gptp.sh", text, (first + 1, last)), ("avb-gptp.sh", text, (first, last - 1)),
                                  ("avb-gptp.sh", text, (first, last + 1)), ("avb-gptp.sh", text, (first, stop_end)),
                                  ("avb-shaper.sh", SHAPER, (start_lines(SHAPER)[0], before))):
            with self.subTest(name=name, lines=pin):
                self.only_script(name, script)
                self.pins(pin_line(name, script, pin))
                self.refused(f"tests/virtual/profile-pins.txt, the line of {name} (sha256 "
                             f"{hashlib.sha256(script.encode()).hexdigest()}): lines {pin[0]}-{pin[1]} "
                             "are not its start()")
                self.assertEqual((self.root / "usr/sbin" / name).read_text(), script)
        digest = hashlib.sha256(GPTP.encode()).hexdigest()
        where = f"tests/virtual/profile-pins.txt, the line of avb-gptp.sh (sha256 {digest})"
        first, last = start_lines(GPTP)
        for fields, why in ((f"0 {last}", "'0' is not a line number"),
                            (f"{first} {last}x", f"'{last}x' is not a line number"),
                            (f"0{first} {last}", f"'0{first}' is not a line number"),
                            (f"{first} -{last}", f"'-{last}' is not a line number"),
                            (f"{first}", "3 fields, not 4"),
                            (f"{first} {last} {last}", "5 fields, not 4"),
                            # A backslash is printed as it is, on one line, by every shell: never expanded.
                            (f"{first}\\nx {last}", f"'{first}\\nx' is not a line number"),
                            (f"{first}\\cx {last}", f"'{first}\\cx' is not a line number"),
                            (f"{first} {last}\\nx", f"'{last}\\nx' is not a line number"),
                            (f"{first} {last}\\c", f"'{last}\\c' is not a line number")):
            for shell in SHELLS:
                with self.subTest(fields=fields, shell=shell):
                    self.only_script("avb-gptp.sh", GPTP)
                    self.pins(f"avb-gptp.sh {digest} {fields}\n")
                    self.refused(f"{where}: {why}", shell)
                    self.assertEqual((self.root / "usr/sbin/avb-gptp.sh").read_text(), GPTP)

    def only_script(self, name: str, text: str) -> None:
        """Make this text the root's one AVB script, whatever an earlier subtest left."""
        for other in self.BOARD:
            (self.root / "usr/sbin" / other).unlink(missing_ok=True)
        (self.root / "usr/sbin" / name).write_text(text)

    def test_a_version_is_listed_for_its_own_name(self):
        """A script's sha256 listed under another script's name only is not a listed version of it."""
        self.pins(pin_line("milan-bridge.sh", GPTP, start_lines(GPTP)))
        (self.root / "usr/sbin/avb-gptp.sh").write_text(GPTP)
        self.refused(f"avb-gptp.sh (sha256 {hashlib.sha256(GPTP.encode()).hexdigest()}) is not a version "
                     "tests/virtual/profile-pins.txt lists; read its start() before listing it")
        self.assertEqual((self.root / "usr/sbin/avb-gptp.sh").read_text(), GPTP)

    def test_the_mode_is_kept(self):
        """An edited script keeps the mode the image gave it."""
        self.avb_stack()
        (self.root / "usr/sbin/avb-gptp.sh").chmod(0o750)
        self.assertEqual(self.profile().returncode, 0)
        self.assertEqual((self.root / "usr/sbin/avb-gptp.sh").stat().st_mode & 0o777, 0o750)

    def full_root(self) -> None:
        """A fresh root holding every path in PROFILE_PATHS, each as the board has it."""
        remove(self.root)
        self.make_root()
        self.avb_stack()
        for name in ("S04watchdog", "S41ptp0prio", "S99bootgood"):
            (self.root / "etc/init.d" / name).write_text("#!/bin/sh\nboard\n")
        (self.root / "etc/virtual-test").mkdir()
        for name in ("profile.txt", "early", "ready"):
            (self.root / "etc/virtual-test" / name).write_text("left by an earlier run\n")

    def test_no_path_is_read_or_written_through_a_symbolic_link(self):
        """Each path the profile reads or writes, and each directory on the way, as a symbolic link: absolute,
        relative out through "..", relative inside the root, or dangling. Each is refused with one line naming it,
        and nothing outside the root, or at the link's target inside it, is written or made."""
        self.full_root()
        self.assertEqual(sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*")
                                if not p.is_relative_to(self.root / "etc/avb")
                                and p != self.root / "etc/avb"),
                         sorted(PROFILE_PATHS))  # the root holds the inventory and nothing else to link
        outside = self.dir / "outside"
        for path in PROFILE_PATHS:
            for kind in ("absolute", "relative out", "relative inside", "dangling"):
                with self.subTest(path=path, kind=kind):
                    remove(outside)
                    self.full_root()
                    link = self.root / path
                    if kind == "relative inside":
                        target = link.parent / f"{link.name}.real"
                        os.rename(link, target)
                        text = os.path.relpath(target, link.parent)
                    else:
                        target = outside
                        if kind != "dangling":
                            (shutil.copytree if link.is_dir() else shutil.copyfile)(link, target)
                        remove(link)
                        text = str(target) if kind != "relative out" else os.path.relpath(target, link.parent)
                    before = snapshot(target)
                    link.symlink_to(text)
                    self.refused(f"/{path} is a symbolic link; the profile reads and writes nothing through one")
                    self.assertEqual(os.readlink(link), text)
                    self.assertEqual(snapshot(target), before)

    def test_temporary_names_are_never_written(self):
        """The names the profile once built files under (etc/inittab.vt, etc/fstab.vt) are not used: a link
        there is left as it is, and so is its target."""
        outside = self.dir / "outside"
        outside.write_text("outside\n")
        for name in ("inittab.vt", "fstab.vt"):
            (self.root / "etc" / name).symlink_to(outside)
        result = self.profile()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(outside.read_text(), "outside\n")

    def test_a_path_that_is_not_a_file_or_directory_is_refused(self):
        """A FIFO where the profile reads is refused, not waited on; so is a file where it needs a directory, and a
        missing directory it writes into."""
        for path, make, why in (("etc/fstab", os.mkfifo, "is not a regular file"),
                                ("usr/sbin/avb-gptp.sh", os.mkfifo, "is not a regular file"),
                                ("etc/virtual-test", lambda p: p.write_text(""), "is not a directory"),
                                ("etc/init.d", lambda p: p.write_text(""), "is not a directory"),
                                ("etc/network", lambda p: None, "is not a directory")):
            with self.subTest(path=path):
                remove(self.root)
                self.make_root()
                remove(self.root / path)
                make(self.root / path)
                self.refused(f"/{path} {why}")

    def test_an_fstab_of_sd_card_lines_alone(self):
        """An fstab whose every line is an SD card partition is emptied, not a failure without a reason."""
        (self.root / "etc/fstab").write_text("/dev/mmcblk1p4 /mnt/sd ext4 defaults 0 2\n")
        result = self.profile()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / "etc/fstab").read_text(), "")

    def test_checked_refuses_a_path_that_is_not_plain(self):
        """checked(), the profile's path check, refuses a path with ".", ".." or an empty part, before any link
        test: the profile's own paths are plain, and must stay so."""
        text = (self.tools / "guest-profile.sh").read_text()
        functions = text[:text.index("# Write standard input to a checked path")]
        driver = self.dir / "driver.sh"
        driver.write_text(functions + 'checked "$4"\necho passed\n')
        for path in ("etc/../../outside", "../outside", "etc/./inittab", "etc//inittab", "etc/inittab/.."):
            with self.subTest(path=path):
                result = subprocess.run(["sh", str(driver), str(self.root), image.ETH_MAC, image.USB_MAC, path],
                                        capture_output=True, text=True)
                self.assertEqual((result.returncode, result.stdout), (1, ""))
                self.assertEqual(result.stderr, f"guest-profile: {path} is not a plain path below ROOT\n")
        result = subprocess.run(["sh", str(driver), str(self.root), image.ETH_MAC, image.USB_MAC, "etc/inittab"],
                                capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stdout), (0, "passed\n"), result.stderr)

    def test_only_put_and_note_write_below_root(self):
        """The construction behind VT-5: every write below ROOT goes through put() or note(), which check the
        path first, and the only other changes there (mkdir, chmod) follow a check of the same path. Here-documents
        are skipped: they are the text of files the guest runs, not commands the host runs."""
        host_lines, end = [], None
        for line in (HERE / "guest-profile.sh").read_text().splitlines():
            if end is not None:
                end = None if line.strip() == end else end
                continue
            host_lines.append(line.strip())
            heredoc = re.search(r"<<-?'?(\w+)'?", line)
            end = heredoc.group(1) if heredoc else None
        changes = [line for line in host_lines
                   if re.search(r'>>? *"\$(root|vt|script|inittab)', line)
                   or re.match(r"(mv|cp|ln|rm|tee|touch|install|mkdir|chmod|chown)\b", line)]
        self.assertEqual(changes, ['cat > "$root/$1"',
                                   'note() { printf \'%s\\n\' "$*" >> "$vt/profile.txt"; }',
                                   'chmod 755 "$root/etc/init.d/$1"',
                                   'mkdir -p "$vt"',
                                   'chmod 755 "$vt/early" "$vt/ready"'])

    def test_another_init_is_refused(self):
        """An image whose init is not the BSP's BusyBox init: an inittab that does not run rcS, or none."""
        (self.root / "etc/inittab").write_text("::sysinit:/sbin/openrc sysinit\n")
        self.refused("/etc/inittab does not run /etc/init.d/rcS: not the BSP's BusyBox init")
        (self.root / "etc/inittab").unlink()
        self.refused("no /etc/inittab: not a BusyBox init image")

    def test_shipped_pins(self):
        """The shipped list: well-formed lines, one per version, naming only the three scripts the profile edits."""
        seen = set()
        for number, row in enumerate((HERE / "profile-pins.txt").read_text().splitlines(), 1):
            if row.startswith("#"):
                continue
            with self.subTest(line=number):
                fields = row.split()
                self.assertEqual(len(fields), 4, row)  # the profile's rule: four fields
                name, digest, first, last = fields
                self.assertIn(name, self.BOARD)
                self.assertRegex(digest, r"\A[0-9a-f]{64}\Z")
                for number in (first, last):  # decimal, from 1, with no leading zero
                    self.assertRegex(number, r"\A[1-9][0-9]*\Z")
                self.assertLess(int(first), int(last))
                self.assertNotIn((name, digest), seen)
                seen.add((name, digest))
        self.assertEqual({name for name, _ in seen}, set(self.BOARD))


# -- a simulated guest -----------------------------------------------------------------------

UDC_BUSY = "/usr/sbin/tdm8-uac2.sh: line 340: echo: write error: Device or resource busy|"
MODEL_ID = 0x001BC5BBEE031384
# entity_capabilities: AEM, vendor unique, class A, gPTP, and both index-valid
# bits, AEM_IDENTIFY_CONTROL_INDEX_VALID among them (clause 6.2).
CAPABILITIES = 0xC588
VALID_TIME = 10  # ADP's valid_time field (units of 2 s), in the top 5 bits of the length field


def available_frame(identify_index: int = 1, capabilities: int = CAPABILITIES) -> bytes:
    """The entity's ENTITY_AVAILABLE to the ADP multicast, naming this IDENTIFY control."""
    adpdu = bytearray(struct.pack(">BBHQQI", av.SUBTYPE_ADP, av.ADP_ENTITY_AVAILABLE,
                                  (VALID_TIME << 11) | av.ADP_CONTROL_DATA_LENGTH,
                                  ENTITY_ID, MODEL_ID, capabilities))
    adpdu += bytes(av.COMMON_HEADER + av.ADP_CONTROL_DATA_LENGTH - len(adpdu))
    struct.pack_into(">H", adpdu, av.ADP_IDENTIFY_CONTROL_INDEX, identify_index)
    return av.ethernet(av.ADP_MULTICAST, ENTITY_MAC, av.ETHERTYPE_AVTP, bytes(adpdu))


def aem_response(command: bytes, status: int, payload: bytes) -> bytes:
    """The entity's AEM_RESPONSE to an AEM_COMMAND frame: its IDs and command echoed, this status and payload."""
    pdu = command[ETH_HEADER:]
    target, controller, sequence, command_type = struct.unpack_from(">QQHH", pdu, 4)
    body = struct.pack(">BBHQQHH", av.SUBTYPE_AECP, av.AECP_AEM_RESPONSE,
                       (status << 11) | (av.AECP_HEADER_AFTER_TARGET + len(payload)), target, controller,
                       sequence, command_type) + payload
    return av.ethernet(command[6:12], ENTITY_MAC, av.ETHERTYPE_AVTP, body)


def entity_descriptor(entity_id: int = ENTITY_ID, configurations: int = 1, current: int = 0) -> bytes:
    """An ENTITY descriptor (clause 7.2.1) naming this entity and its configurations."""
    d = bytearray(av.ENTITY_LENGTH)
    struct.pack_into(">HHQQ", d, 0, av.DESCRIPTOR_ENTITY, 0, entity_id, MODEL_ID)
    name = b"Virtual entity"
    d[av.ENTITY_NAME:av.ENTITY_NAME + len(name)] = name
    struct.pack_into(">HH", d, av.ENTITY_CONFIGURATIONS, configurations, current)
    return bytes(d)


def configuration_descriptor(counts: dict[int, int], index: int = 0, offset: int = 74) -> bytes:
    """A CONFIGURATION descriptor (clause 7.2.2) whose descriptor_counts start at offset."""
    d = bytearray(av.CONFIGURATION_FIXED)
    struct.pack_into(">HH", d, 0, av.DESCRIPTOR_CONFIGURATION, index)
    struct.pack_into(">HH", d, av.CONFIGURATION_COUNTS, len(counts), offset)
    return bytes(d) + b"".join(struct.pack(">HH", k, v) for k, v in counts.items())


def control_descriptor(kind: int, index: int, values_offset: int = 104, length: int = 104) -> bytes:
    """A CONTROL descriptor (clause 7.2.22) of this type, index, values_offset and length in octets."""
    d = bytearray(length)
    struct.pack_into(">HH", d, 0, av.DESCRIPTOR_CONTROL, index)
    struct.pack_into(">Q", d, av.CONTROL_TYPE, kind)
    struct.pack_into(">H", d, av.CONTROL_VALUES_OFFSET, values_offset)
    return bytes(d)


class Port:
    """A FramePort whose far end is a Python function instead of QEMU."""

    def __init__(self):
        self.inbox: deque[bytes] = deque()
        self.on_send = lambda frame: None

    def send(self, frame: bytes) -> None:
        """Hand the frame to the simulated guest."""
        self.on_send(frame)

    def drain(self) -> None:
        """Drop every frame queued so far, as FramePort.drain does."""
        self.inbox.clear()

    def wait_for(self, _seconds, match):
        """The first queued frame match() accepts, discarding those before it; None when none does."""
        while self.inbox:
            frame = self.inbox.popleft()
            if match(frame):
                return frame
        return None


OTHER_CONTROL = 0x90E0F00000000005  # a control type that is not IDENTIFY


class SimulatedGuest:
    """A guest whose entity, gadget and relay behave as the Milan bridge image's do, unless broken.

    broken names one defect (each is described where it is applied). The
    entity has `configurations` configurations, `current` the current one,
    and in it `controls` CONTROL descriptors: those in `identify` are IDENTIFY,
    the rest another control. ADP names `adp_index` as identify_control_index,
    valid unless `index_valid` is false.
    """

    def __init__(self, broken: str = "", files=("tdm8-uac2.sh", "milan-ctrld", "control-relay.sh"),
                 configurations: int = 1, current: int = 0, controls: int = 2, identify=(1,),
                 adp_index: int = 1, index_valid: bool = True):
        self.broken, self.files, self.identify = broken, set(files), 0
        self.configurations, self.current = configurations, current
        self.controls, self.identify_controls = controls, set(identify)
        self.capabilities = CAPABILITIES if index_valid else CAPABILITIES & ~av.AEM_IDENTIFY_CONTROL_INDEX_VALID
        self.adp_index = adp_index
        self.control_reads: list[int] = []  # the configuration_index of each CONTROL read
        self.set_controls: list[int] = []  # the descriptor_index of each SET_CONTROL
        self.eth, self.usb = Port(), Port()
        self.eth.on_send, self.usb.on_send = self.from_eth, self.from_usb

    def run(self, command: str, _seconds: float = 60.0):
        """Answer the commands the checks type: file tests, identity, the gadget program; others succeed."""
        if command.startswith("[ -x /usr/sbin/"):
            return (0 if command.split("/")[-1].rstrip(" ]") in self.files else 1), ""
        if command.startswith("uname -m"):
            cpus = 1 if self.broken == "one-cpu" else 4
            return 0, f"aarch64\n7.1.0-rt\n#1 SMP PREEMPT_RT\n{cpus}\neth0\nlo\nusb0\n"
        if command == checks.GADGET_SCRIPT:
            return 0, self.gadget()
        return 0, ""  # pidof, control-relay.sh status

    def gadget(self) -> str:
        """The gadget program's KEY=value lines: binding refused for the absent UDC, unless broken."""
        status = {"profile": "/etc/avb/uac2-milan.env", "up_rc": "1", "up_err": UDC_BUSY,
                  "udc_refused": "1", "functions": "ncm.usb0 uac2.0", "links": "ncm.usb0 uac2.0",
                  "udc": "", "ncm_id": "WINNCM", "down_rc": "0", "after": "removed"}
        defects = {
            "gadget-binds": {"up_rc": "0", "up_err": "", "udc_refused": "0"},
            # stopped before binding, for another reason
            "gadget-unrelated-failure": {"up_rc": "2", "up_err": "tdm8-uac2: unsupported TDM8_FORMAT=S8|",
                                         "udc_refused": "0"},
            "gadget-teardown-fails": {"down_rc": "1", "after": "left"},
            "gadget-left-behind": {"after": "left"},  # gadget-down says 0, but the directory stays
            "gadget-no-uac2": {"functions": "ncm.usb0", "links": "ncm.usb0"},
            "gadget-ncm-not-winncm": {"ncm_id": "RNDIS"},
            "gadget-udc-bound": {"udc": checks.NO_UDC},
        }
        status.update(defects.get(self.broken, {}))
        if self.broken == "gadget-missing-status":
            del status["up_rc"]
        return "".join(f"{key}={value}\n" for key, value in status.items())

    def from_eth(self, frame: bytes) -> None:
        """A frame the host sent to eth0: ADP is answered and relayed to usb0, AEM answered."""
        adp = av.parse_adp(frame)
        if adp and adp.message_type == av.ADP_ENTITY_DISCOVER:
            if adp.entity_id == 0 and self.broken != "silent":
                available = available_frame(0 if self.broken == "identify-index-mismatch" else self.adp_index,
                                            self.capabilities)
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
                struct.pack_into(">Q", foreign, CONTROLLER_ENTITY_ID, checks.CONTROLLER_ID ^ 0xFF)
                self.eth.inbox.append(bytes(foreign))
            self.eth.inbox.append(self.altered(frame, self.answer(frame)))

    def from_usb(self, frame: bytes) -> None:
        """A frame from the USB host's side: the relay passes it to eth0."""
        self.eth.inbox.append(frame)

    def answer(self, command: bytes, foreign: bool = False) -> bytes:
        """The entity's response to an AEM command; foreign: as if to another controller, with other values."""
        command_type = struct.unpack_from(">H", command, COMMAND_TYPE)[0]
        payload = command[AEM_PAYLOAD:]
        if command_type == av.CMD_READ_DESCRIPTOR:
            configuration, _, kind, index = struct.unpack_from(">HHHH", payload, 0)
            if foreign or self.broken == "entity-mismatch":
                named = ENTITY_ID ^ 1
            else:
                named = ENTITY_ID
            if kind == av.DESCRIPTOR_ENTITY:
                descriptor = entity_descriptor(named, self.configurations, self.current)
            elif kind == av.DESCRIPTOR_CONFIGURATION:
                counts = {av.DESCRIPTOR_CONTROL: 65 if self.broken == "too-many-controls" else self.controls}
                offset = 70 if self.broken == "counts-overlap-header" else 74
                descriptor = configuration_descriptor(counts, index, offset)
            else:
                self.control_reads.append(configuration)
                if configuration != self.current:
                    return aem_response(command, 2, payload[:8])  # NO_SUCH_DESCRIPTOR
                identify = index in self.identify_controls and self.broken != "no-identify"
                descriptor = control_descriptor(av.CONTROL_TYPE_IDENTIFY if identify else OTHER_CONTROL, index)
                if self.broken == "short-control":
                    descriptor = descriptor[:90]
            return aem_response(command, 0, payload[:4] + descriptor)
        if command_type == av.CMD_SET_CONTROL and not foreign:
            self.set_controls.append(struct.unpack_from(">H", payload, 2)[0])
            if self.broken != "identify-stuck":
                self.identify = payload[4]
        return aem_response(command, 0, payload[:4] + bytes([self.identify ^ (0xFF if foreign else 0)]))

    def altered(self, command: bytes, response: bytes) -> bytes:
        """The response, with the one field a malformed-response defect breaks."""
        response = bytearray(response)
        if self.broken == "wrong-target":
            struct.pack_into(">Q", response, TARGET_ENTITY_ID, ENTITY_ID ^ 1)
        elif self.broken == "wrong-source":
            response[6:12] = bytes.fromhex("025654009999")
        elif self.broken == "wrong-destination":
            response[0:6] = bytes.fromhex("025654009999")
        elif self.broken == "wrong-descriptor-index":
            if struct.unpack_from(">H", command, COMMAND_TYPE)[0] == av.CMD_READ_DESCRIPTOR:
                struct.pack_into(">H", response, RESPONSE_DESCRIPTOR_INDEX, 99)
        elif self.broken == "nonzero-version":
            response[SUBTYPE_DATA] |= 0x10
        elif self.broken == "sv-set":
            response[SUBTYPE_DATA] |= 0x80
        elif self.broken == "unsolicited":  # the u bit: a notification, not this command's response
            response[COMMAND_TYPE] |= 0x80
        elif self.broken == "other-command":  # the response names a command type this one is not
            struct.pack_into(">H", response, COMMAND_TYPE,
                             struct.unpack_from(">H", response, COMMAND_TYPE)[0] ^ 0x0040)
        elif self.broken == "other-sequence":  # the response to an earlier or later command
            struct.pack_into(">H", response, SEQUENCE_ID, struct.unpack_from(">H", response, SEQUENCE_ID)[0] ^ 1)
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

    def stand_in(self, name: str, body: str) -> str:
        """A stand-in QEMU: a shell script with this body."""
        path = self.dir / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)
        return str(path)

    def smoke(self) -> tuple[int, str]:
        """run.smoke on the test's guest; its exit status and its error output."""
        (self.dir / "input").write_bytes(b"input")
        args = argparse.Namespace(report=str(self.dir / "report"), input=str(self.dir / "input"),
                                  append=machine.DEFAULT_APPEND, require=set(), boot_timeout=1.0)
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors), contextlib.redirect_stdout(io.StringIO()):
            return run.smoke(args, self.guest), errors.getvalue()

    def test_smoke_exits_2_with_how_qemu_ended(self):
        """smoke's one line for each way QEMU fails to give a console: never ran, exited, killed, still running."""
        missing, log = "/nonexistent/qemu-system-aarch64", self.dir / "report" / "qemu.log"
        saved = machine.CONSOLE_WAIT
        machine.CONSOLE_WAIT = 2.0
        try:
            for qemu, line in (
                    (missing, f"QEMU did not start: [Errno 2] No such file or directory: '{missing}'"),
                    (shutil.which("false"), "QEMU did not start: QEMU exited before it opened its console socket "
                                            f"(QEMU exited with status 1; see {log})"),
                    (self.stand_in("killed", "kill -KILL $$"),
                     "QEMU did not start: QEMU exited before it opened its console socket "
                     f"(QEMU was killed by signal 9; see {log})"),
                    (self.stand_in("silent", "exec sleep 60"),
                     "QEMU did not start: QEMU did not open its console socket within 2 s "
                     f"(QEMU was still running, and was stopped; see {log})")):
                with self.subTest(qemu=qemu):
                    machine.QEMU = qemu
                    began = time.monotonic()
                    self.assertEqual(self.smoke(), (2, f"smoke: {line}\n"))
                    self.assertLess(time.monotonic() - began, machine.CONSOLE_WAIT + 1)  # waits CONSOLE_WAIT only
                    self.assertEqual(list(self.sockets.iterdir()), [])
        finally:
            machine.CONSOLE_WAIT = saved

    def test_boot_exits_2_when_qemu_gives_no_guest(self):
        """The interactive console: QEMU's error status is exit 2 with one line; a normal end is 0."""
        saved = image.prepare, sys.argv
        image.prepare = lambda _source, _work: self.guest
        try:
            killed = self.dir / "killed-qemu"
            killed.write_text("#!/bin/sh\nkill -KILL $$\n")
            killed.chmod(0o755)
            missing = "/nonexistent/qemu-system-aarch64"
            # In this mode QEMU writes to the terminal, so no reason names qemu.log, which is never written.
            for qemu, status, reason in (
                    (missing, 2, f"boot: QEMU did not start: [Errno 2] No such file or directory: '{missing}'"),
                    (shutil.which("false"), 2, "boot: QEMU exited with status 1 (QEMU's reason is above)"),
                    (str(killed), 2, "boot: QEMU was killed by signal 9"),
                    (shutil.which("true"), 0, "")):
                with self.subTest(qemu=qemu):
                    machine.QEMU = qemu
                    sys.argv = ["run.py", "boot", str(self.dir / "input"), "--work", str(self.dir / "work")]
                    errors = io.StringIO()
                    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(errors):
                        self.assertEqual(run.main(), status)
                    self.assertEqual(errors.getvalue(), reason + "\n" if reason else "")
                    self.assertEqual(list(self.sockets.iterdir()), [])
        finally:
            image.prepare, sys.argv = saved

    def test_unbindable_frame_socket_exits_2(self):
        """A socket directory too deep for a Unix socket path: no machine, exit 2, nothing left."""
        deep = self.sockets / ("d" * 120)
        deep.mkdir()
        os.environ["XDG_RUNTIME_DIR"] = str(deep)
        self.assertEqual(self.smoke()[0], 2)
        self.assertEqual(list(deep.iterdir()), [])


class Checks(unittest.TestCase):
    """Every check against the simulated guest: conforming, then with each defect."""

    def results(self, guest: SimulatedGuest) -> dict[str, checks.Result]:
        """Each check's result against this guest, by name."""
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
                ("gadget-left-behind", "configfs-gadget", "gadget-down left the gadget behind"),
                ("gadget-no-uac2", "configfs-gadget", "functions ['ncm.usb0']: want uac2 and ncm or ecm"),
                ("gadget-ncm-not-winncm", "configfs-gadget", "NCM has no WINNCM compatible ID"),
                ("gadget-udc-bound", "configfs-gadget", "UDC attribute is 'virtual-test-no-udc'"),
                ("silent", "adp-discovery", "no ENTITY_AVAILABLE from 02:56:54:00:00:01"),
                ("adp-unicast", "adp-discovery", "no ENTITY_AVAILABLE from 02:56:54:00:00:01 to the ADP multicast"),
                ("entity-mismatch", "aecp-descriptors",
                 "ENTITY descriptor names 0x025654fffe000000, ADP 0x025654fffe000001"),
                ("wrong-target", "aecp-descriptors", "target_entity_id 0x025654fffe000000 is not the entity"),
                ("wrong-source", "aecp-descriptors", "sent from 02:56:54:00:99:99, not the entity's"),
                ("wrong-destination", "aecp-descriptors", "sent to 02:56:54:00:99:99, not the controller"),
                ("nonzero-version", "aecp-descriptors", "no valid AEM response to command 0x0004"),
                ("sv-set", "aecp-descriptors", "no valid AEM response to command 0x0004"),
                ("unsolicited", "aecp-descriptors", "rejected: command_type 0x0004 (unsolicited) is not "
                                                    "the response to 0x0004"),
                ("other-command", "aecp-descriptors", "rejected: command_type 0x0044 is not the response to 0x0004"),
                ("other-sequence", "aecp-descriptors", "no valid AEM response to command 0x0004"),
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

    def test_identify_control_boundaries(self):
        """64 controls are scanned; ADP's index counts only when valid, and picks among several."""
        guest = SimulatedGuest(controls=checks.MAX_CONTROLS, identify=(63,),
                               adp_index=63)
        self.assertEqual(self.results(guest)["identify"].verdict, "PASS")
        self.assertEqual(guest.set_controls, [63, 63])
        unnamed = SimulatedGuest(adp_index=0, index_valid=False)  # identify_control_index 0, marked invalid
        self.assertEqual(self.results(unnamed)["identify"].verdict, "PASS", self.results(unnamed)["identify"])
        for named in (0, 2, 4):  # the first, an interior and the last of three IDENTIFY controls
            with self.subTest(named=named):
                several = SimulatedGuest(controls=5, identify=(0, 2, 4), adp_index=named)
                result = self.results(several)["identify"]
                self.assertEqual((result.verdict, result.data), ("PASS", {"control_index": named}), result)
                self.assertEqual(several.set_controls, [named, named])
        result = self.results(SimulatedGuest(controls=4, identify=(1, 3), index_valid=False))["identify"]
        self.assertEqual((result.verdict, result.detail),
                         ("FAIL", "IDENTIFY controls [1, 3], and ADP marks no identify_control_index valid "
                                  "to choose one"))

    def test_stale_frames_do_not_answer_discovery(self):
        """An ENTITY_AVAILABLE queued before discovery starts is drained, not taken as the answer."""
        guest = SimulatedGuest("silent")
        guest.eth.inbox.append(available_frame())
        result = self.results(guest)["adp-discovery"]
        self.assertEqual(result.verdict, "FAIL", result)

    def test_controls_are_read_in_the_current_configuration(self):
        guest = SimulatedGuest(configurations=2, current=1)
        results = self.results(guest)
        self.assertEqual(results["identify"].verdict, "PASS", results["identify"])
        self.assertEqual(guest.control_reads, [1, 1])
        self.assertEqual(results["aecp-descriptors"].data["current_configuration"], 1)


if __name__ == "__main__":
    checks.DISCOVERY_S = 2.0  # the simulated entity answers at once
    unittest.main(verbosity=2 if "-v" in sys.argv else 1, argv=[sys.argv[0]])
