#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
"""The 32-channel predecessors (model_update.c predecessors[]) carried into the
current model: the PocketBeagle 2's ...0202, the SK-AM62B-P1's ...0102 and
...0101, as 3.96.29 to 4.0.2-rc12 left them.

Each predecessor's framing is restated here from its own generated shape, not
from model_update.c, so a wrong frozen table there fails here:

  - every group carries: a binding, formats, a PTO, an input and an output map,
    the entity's name, a cluster's name and CLOCK_DOMAIN 0's name, the last two
    at their new ordinals; the clusters the model added (the loopback's) have
    no record, so they take the model's defaults;
  - the predecessor is archived: the original inode beside, a copy in its place
    with the input maps' receipt, so the 4.0.2-rc12 fallback finds its journal
    as it left it; a second boot imports nothing;
  - a ...0202 journal without the input maps' receipt (its binary never
    widened its legacy four-row input maps) has them widened as it would
    have; with the receipt, in the attributes or beside it, they stay;
  - a predecessor never edited (both slots erased) carries as an empty state;
    a damaged one fails the import and stays as it was;
  - a provisioned board's fixed journal-soc-<id>.bin is the predecessor of
    journal-soc-<id>-<model>.bin, by the model its newest slot names; one
    this model already wrote is copied as it is, with its binding log;
  - another board's journal is not carried: its clusters are other channels,
    and the import stops as for any unknown predecessor.

usage: journal_32.py <journal_driver> <config dir>   (config or config/sk-am62b)
"""
import binascii
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zlib

DRIVER = CONF = None
ENTITY = 0x020000FFFE000002          # journal_driver's entity
SLOT = 327680
RECEIPT = "user.milan.input-maps-39627"
PB2, SK = 0x024B4C4250420202, 0x024B4C534B000102
SK_JACK_OUT = 0x024B4C534B000101
CH24 = 0x024B4C4250420101

# frozen predecessors: names, input map octets per port, the AUDIO_CLUSTER run
# (count) and the ordinals of IDENTIFY's CONTROL and CLOCK_DOMAIN 0's names
OLD = {
    PB2: dict(names=87, mapin=[64, 64, 64, 64], clusters=64, board=0x024B4C425042),
    SK: dict(names=90, mapin=[64, 64, 64, 80], clusters=67, board=0x024B4C534B00),
    SK_JACK_OUT: dict(names=89, mapin=[64, 64, 64, 80], clusters=66, board=0x024B4C534B00),
    # the 24-channel model (any board's predecessor): 24 input clusters, then 24 output
    CH24: dict(names=71, mapin=[64, 64, 32, 32], clusters=48, board=0),
}


def shape(model):
    o = OLD[model]
    return [(0, [2]), (1, [8]), (2, [4]), (10, [2]), (18, [66]), (26, [20] * 5), (59, [8] * 5), (92, [8] * 5),
            (125, [4] * 5), (158, o["mapin"]), (190, [320] * 4), (222, [64] * o["names"])]


def current():
    conf = dict(l.split("=", 1) for l in (CONF / "entity.conf").read_text().splitlines() if l and not l.startswith("#"))
    gen = {l.split()[1]: int(l.split()[2].rstrip("u"), 16) for l in (CONF / "nvm_shape_gen.h").read_text().splitlines()
           if l.startswith("#define MILAN_NVM3_")}
    return int(conf["entity_model_id"], 0), gen


def frame(i, p):
    h = struct.pack(">HBBHH", 0x1722, 3, 0, i, len(p))
    return h + struct.pack(">H", binascii.crc_hqx(h + p, 0xffff)) + p


def container(model, saved, seq=7):
    records = [(base + i, n) for base, sizes in shape(model) for i, n in enumerate(sizes)]
    area = b"".join(frame(i, saved[i]) if i in saved else b"\xff" * (10 + n) for i, n in records)
    area += b"\0" * (-len(area) % 4)
    h = struct.pack("<5IQQI", 0x334a4c4b, 0x30000, seq, len(records), 44 + len(area), ENTITY, model, 3)
    return (h + area + struct.pack("<I", zlib.crc32(h + area))).ljust(SLOT, b"\xff")


def decode(blob, gen):
    length = struct.unpack_from("<I", blob, 16)[0]
    assert zlib.crc32(blob[:length - 4]) == struct.unpack_from("<I", blob, length - 4)[0]
    mapin = [gen[f"MILAN_NVM3_MAPIN_ENTRIES_{k}"] * 8 for k in range(4)]
    groups = [(0, [2]), (1, [8]), (2, [4]), (10, [2]), (18, [66]), (26, [20] * 5), (59, [8] * 5), (92, [8] * 5),
              (125, [4] * 5), (158, mapin), (190, [320] * 4), (222, [64] * gen["MILAN_NVM3_N_NAME"])]
    pos, out = 40, {}
    for base, sizes in groups:
        for k, n in enumerate(sizes):
            r = blob[pos:pos + 10 + n]
            pos += 10 + n
            if r != b"\xff" * len(r):
                assert struct.unpack_from(">H", r, 4)[0] == base + k
                out[base + k] = r[10:]
    return out


def name(text):
    return text.encode().ljust(64, b"\0")


class Predecessor32(unittest.TestCase):
    def setUp(self):
        self.model, self.gen = current()
        self.d = Path(tempfile.mkdtemp(prefix=self._testMethodName + "-", dir=ROOT))
        self.new = self.d / f"journal-{self.model:X}.bin"

    def run_import(self):
        import subprocess
        p = subprocess.run([DRIVER, str(self.new)], capture_output=True, text=True)
        (self.d / "import.log").write_text(p.stdout + p.stderr)
        return p

    def mine(self):
        return [m for m in OLD if self.model >> 16 == OLD[m]["board"]]

    def carry(self, old_model):
        o = OLD[old_model]
        names = self.gen["MILAN_NVM3_N_NAME"]
        out_01 = 32 if o["clusters"] == 64 else 34          # "AVB Out 01": after the SK's jack outputs
        row = struct.pack(">4H", 3, 0, 7, 0)                 # stream 3 channel 0 <- cluster 7
        saved = {
            26: struct.pack(">BBHQQ", 3, 0, 1, 0x020000FFFE000001, 0x0200C0FFEE000001),
            59 + 3: bytes.fromhex("0205022002006000"), 92 + 3: bytes.fromhex("0205022002006000"),
            125 + 3: struct.pack(">I", 1234567),
            158 + 3: row.ljust(o["mapin"][3], b"\xff"), 190 + 3: row.ljust(320, b"\xff"),
            222: name("Saved controller name"),
            222 + 21 + out_01: name("Renamed out 01"),
            222 + o["names"] - 1: name("Clock domain name"),
        }
        if o["clusters"] == 67:
            saved[222 + 21 + 66] = name("Renamed mic")         # "Jack In"
        old = self.d / f"journal-{old_model:X}.bin"
        old.write_bytes(container(old_model, saved) + b"\xff" * SLOT)
        receipt = True
        try:
            os.setxattr(old, RECEIPT, b"1")
        except OSError:
            receipt = False                                  # a filesystem without user attributes
        inode = old.stat().st_ino
        p = self.run_import()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        got = decode(self.new.read_bytes(), self.gen)
        want = dict(saved)
        want[158 + 3] = row.ljust(self.gen["MILAN_NVM3_MAPIN_ENTRIES_3"] * 8, b"\xff")
        del want[222 + o["names"] - 1]
        want[222 + names - 1] = name("Clock domain name")
        self.assertEqual(got, want, f"from {old_model:X}")
        # the clusters' run, 21 names in, before IDENTIFY's and CLOCK_DOMAIN 0's:
        # the ones past the predecessor's (the loopback's, and on ...0101 "Jack In") are new
        clusters = names - 23
        self.assertGreaterEqual(clusters, o["clusters"] + 2)
        for k in range(o["clusters"], clusters):
            self.assertNotIn(222 + 21 + k, got, "an added cluster takes the model's default name")
        self.assertEqual((self.d / f"{old.name}.migrated").stat().st_ino, inode)
        self.assertNotEqual(old.stat().st_ino, inode)
        self.assertEqual(old.read_bytes()[:SLOT], container(old_model, saved))
        if receipt:
            self.assertEqual(os.getxattr(old, RECEIPT), b"1", "the copy keeps the input maps' receipt")
        again = self.new.read_bytes()
        self.assertEqual(self.run_import().returncode, 0)
        self.assertEqual(self.new.read_bytes(), again)

    def test_own_board_predecessors_carry(self):
        mine = self.mine()
        self.assertTrue(mine, f"no 32-channel predecessor for {self.model:X}")
        for m in mine:
            with self.subTest(model=f"{m:X}"):
                self.setUp()
                self.carry(m)

    def legacy_inputs(self, receipt):
        """A ...0202 journal with input ports 2 and 3 at the four legacy identity
        rows, port 2 under the eight-channel format, port 3 under none saved"""
        rows = lambda port, n: b"".join(struct.pack(">4H", port, ch, ch, 0) for ch in range(n))
        saved = {59 + 2: bytes.fromhex("0205022002006000"), 158 + 2: rows(2, 4).ljust(64, b"\xff"),
                 158 + 3: rows(3, 4).ljust(64, b"\xff")}
        old = self.d / f"journal-{PB2:X}.bin"
        old.write_bytes(container(PB2, saved) + b"\xff" * SLOT)
        if receipt == "xattr":
            try:
                os.setxattr(old, RECEIPT, b"1")
            except OSError:
                self.skipTest("no user attributes here")
        elif receipt == "sidecar":
            (self.d / f"{old.name}.maps-39627").write_bytes(b"1")
        p = self.run_import()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        got = decode(self.new.read_bytes(), self.gen)
        return got, rows, saved

    def test_unrepaired_legacy_inputs_widen(self):
        if self.model >> 16 != OLD[PB2]["board"]:
            self.skipTest("a PocketBeagle 2 journal")
        got, rows, saved = self.legacy_inputs(None)
        for port in (2, 3):
            self.assertEqual(got[158 + port], rows(port, 8), f"input port {port}: channels 4 to 7 mapped as ...0202 would")

    def test_repaired_inputs_stay(self):
        if self.model >> 16 != OLD[PB2]["board"]:
            self.skipTest("a PocketBeagle 2 journal")
        for receipt in ("xattr", "sidecar"):
            with self.subTest(receipt=receipt):
                self.setUp()
                got, rows, saved = self.legacy_inputs(receipt)
                for port in (2, 3):
                    self.assertEqual(got[158 + port], saved[158 + port], f"a deliberate four-row map ({receipt})")

    def test_never_edited_predecessor_carries(self):
        """a predecessor that ran but saved nothing (both slots erased) is an
        empty saved state: the import goes through, the daemon can start"""
        for m in self.mine():
            with self.subTest(model=f"{m:X}"):
                self.setUp()
                old = self.d / f"journal-{m:X}.bin"
                old.write_bytes(b"\xff" * (2 * SLOT))
                p = self.run_import()
                self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
                self.assertIn("import=1", p.stdout)
                self.assertEqual(decode(self.new.read_bytes(), self.gen), {}, "nothing saved, nothing carried")
                self.assertTrue((self.d / f"{old.name}.migrated").exists())
                self.assertEqual(old.read_bytes(), b"\xff" * (2 * SLOT), "the fallback's journal as it left it")

    def test_damaged_predecessor_fails_untouched(self):
        """a truncated predecessor is reported, and left as it is for a later try"""
        m = self.mine()[0]
        old = self.d / f"journal-{m:X}.bin"
        old.write_bytes(container(m, {222: name("cut short")})[:4096])
        p = self.run_import()
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(self.new.exists())
        self.assertEqual(old.read_bytes(), container(m, {222: name("cut short")})[:4096])
        self.assertFalse((self.d / f"{old.name}.migrated").exists())

    def provisioned(self, old_model, content):
        """a provisioned board: its journal at the fixed journal-soc-<id>.bin, the
        new model's at journal-soc-<id>-<model>.bin (milan-bridge.sh)"""
        legacy = self.d / "journal-soc-0123456789ab.bin"
        legacy.write_bytes(content)
        self.new = self.d / f"journal-soc-0123456789ab-{self.model:X}.bin"
        p = self.run_import()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("import=1", p.stdout)
        self.assertEqual(legacy.read_bytes(), content, "the fixed path keeps the previous model's journal")
        self.assertTrue((self.d / f"{legacy.name}.migrated").exists())
        return decode(self.new.read_bytes(), self.gen)

    def test_provisioned_journal_carries(self):
        for m in self.mine():
            with self.subTest(model=f"{m:X}"):
                self.setUp()
                saved = {222: name("Provisioned bridge"), 125 + 3: struct.pack(">I", 7654321)}
                got = self.provisioned(m, container(m, saved) + b"\xff" * SLOT)
                self.assertEqual(got, saved)

    def test_provisioned_never_edited_carries(self):
        self.assertEqual(self.provisioned(None, b"\xff" * (2 * SLOT)), {})

    def test_provisioned_other_board_refused(self):
        other = next(m for m in OLD if self.model >> 16 != OLD[m]["board"])
        legacy = self.d / "journal-soc-0123456789ab.bin"
        legacy.write_bytes(container(other, {222: name("other board")}) + b"\xff" * SLOT)
        self.new = self.d / f"journal-soc-0123456789ab-{self.model:X}.bin"
        p = self.run_import()
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse(self.new.exists())

    def test_provisioned_newest_slot_carries(self):
        """a fixed-name journal that went through a model change keeps the older
        model in its other slot: the newer slot's model and settings carry"""
        m = self.mine()[0]
        old_slot = container(CH24, {222: name("stale 24-channel")}, seq=3)
        newer = {222: name("Newest settings"), 125 + 3: struct.pack(">I", 1234567)}
        got = self.provisioned(m, old_slot + container(m, newer, seq=9))
        self.assertEqual(got, newer)

    def test_provisioned_own_model_adopted(self):
        """a fixed-name journal this model already wrote (an earlier image of it)
        is copied as it is, with its binding log, and left in place"""
        # this model's journal, as the import makes one, from a predecessor's
        m = self.mine()[0]
        (self.d / f"journal-{m:X}.bin").write_bytes(container(m, {222: name("Own model")}) + b"\xff" * SLOT)
        self.assertEqual(self.run_import().returncode, 0)
        content = self.new.read_bytes()
        self.setUp()
        legacy = self.d / "journal-soc-0123456789ab.bin"
        legacy.write_bytes(content)
        log = (bytes(range(256)) * 3)[:5 * 2 * 64]        # 5 sinks, 2 slots of 64 octets (binding_log.h)
        (self.d / f"{legacy.name}.bindings").write_bytes(log)
        self.new = self.d / f"journal-soc-0123456789ab-{self.model:X}.bin"
        p = self.run_import()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("import=1", p.stdout)
        self.assertEqual(self.new.read_bytes(), content, "this model's own journal, as it was")
        self.assertEqual((self.d / f"{self.new.name}.bindings").read_bytes(), log, "and its binding log")
        self.assertEqual(legacy.read_bytes(), content, "the fixed name kept for a fallback")
        self.assertFalse((self.d / f"{legacy.name}.migrated").exists())

    def test_24_channel_names_by_port(self):
        """a 24-channel journal's output cluster names land on the same USB
        outputs, after this model's input clusters (34 on the SK, whose jack
        outputs end the inputs), and the jack's names keep their defaults"""
        old = self.d / f"journal-{CH24:X}.bin"
        saved = {222 + 21 + 24: name("First USB out"), 222 + 21 + 47: name("Last USB out"),
                 222 + 21 + 0: name("First USB in")}
        old.write_bytes(container(CH24, saved) + b"\xff" * SLOT)
        p = self.run_import()
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        got = decode(self.new.read_bytes(), self.gen)
        inputs = sum(self.gen[f"MILAN_NVM3_MAPIN_ENTRIES_{k}"] for k in range(4))
        self.assertEqual(got.get(222 + 21 + 0), name("First USB in"))
        self.assertEqual(got.get(222 + 21 + inputs), name("First USB out"), "AVB Out 01")
        # the old last output was port 3's channel 3: "AVB Out 28"
        self.assertEqual(got.get(222 + 21 + inputs + 27), name("Last USB out"), "AVB Out 28")
        for k in range(32, inputs):
            self.assertNotIn(222 + 21 + k, got, "a jack output keeps its default name")

    def test_newest_predecessor_first(self):
        mine = self.mine()
        if len(mine) < 2:
            self.skipTest("one predecessor")
        for m in mine[1:]:
            (self.d / f"journal-{m:X}.bin").write_bytes(container(m, {222: name("older")}) + b"\xff" * SLOT)
        (self.d / f"journal-{mine[0]:X}.bin").write_bytes(container(mine[0], {222: name("newer")}) + b"\xff" * SLOT)
        self.assertEqual(self.run_import().returncode, 0)
        self.assertEqual(decode(self.new.read_bytes(), self.gen)[222], name("newer"))

    def test_other_board_is_not_carried(self):
        other = next(m for m in OLD if self.model >> 16 != OLD[m]["board"])
        (self.d / f"journal-{other:X}.bin").write_bytes(container(other, {222: name("other board")}) + b"\xff" * SLOT)
        p = self.run_import()
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("requires a registered source schema", p.stdout + p.stderr)
        self.assertFalse(self.new.exists())


if __name__ == "__main__":
    DRIVER = str(Path(sys.argv.pop(1)).resolve())
    CONF = Path(sys.argv.pop(1)).resolve()
    ROOT = Path(tempfile.mkdtemp(prefix="journal-32-", dir=os.environ.get("JOURNAL_TEST_DIR")))
    print("fixtures:", ROOT)
    unittest.main()
