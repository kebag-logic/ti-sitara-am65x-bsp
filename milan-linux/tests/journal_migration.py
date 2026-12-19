#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Independent KLJ3/BLG1 fixtures; keep test directories for inspection."""
import binascii
import hashlib
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

DRIVER = REMOVED_DRIVER = ""
ROOT = None
OLD = 0x001BC5BBEE031383  # frozen predecessor fixture
NEW = int(dict(line.split("=", 1) for line in (Path(__file__).resolve().parents[1] / "config/entity.conf").read_text().splitlines() if line and not line.startswith("#"))["entity_model_id"], 0)
# The current model's name records, from its generated shape: the last is
# CLOCK_DOMAIN 0's (the name runs end with it)
NAMES = int(next(l.split()[2] for l in (Path(__file__).resolve().parents[1] / "config/nvm_shape_gen.h").read_text().splitlines()
                 if l.startswith("#define MILAN_NVM3_N_NAME ")).rstrip("u"), 16)
CLOCK_DOMAIN_NAME = 222 + NAMES - 1
# and its STREAM_PORT_INPUT maps' records: 8 octets a mapping, a port's every cluster
MAPIN = 8 * int(next(l.split()[2] for l in (Path(__file__).resolve().parents[1] / "config/nvm_shape_gen.h").read_text().splitlines()
                     if l.startswith("#define MILAN_NVM3_MAPIN_ENTRIES_0 ")).rstrip("u"), 16)
ENTITY = 0x020000FFFE000002
SLOT = 327680
# Frozen shipping ...383 layout; includes deliberately erased SUID and MCR.
GROUPS = [(0,[2]),(1,[8]),(2,[4]),(10,[2]),(18,[66]),(26,[20]*5),
          (59,[8]*5),(92,[8]*5),(125,[4]*5),(158,[64,64,32,32]),
          (190,[320]*4),(222,[64]*71)]
RECORDS = [(base+i, n) for base, sizes in GROUPS for i,n in enumerate(sizes)]
SAVED = {0:b"\0\0", 2:struct.pack(">I",48000), 10:b"\0\0",
         26:struct.pack(">BBHQQ",3,0,1,0x020000FFFE000001,0x0200C0FFEE000001),
         59:bytes.fromhex("0205022000806000"), 92:bytes.fromhex("0205022000806000"),
         126:struct.pack(">I",1234567),158:struct.pack(">4H",0,0,0,0)+b"\xff"*56,
         190:struct.pack(">4H",0,0,0,0)+b"\xff"*312,
         222:b"Saved controller name".ljust(64,b"\0"),
         292:b"Clock domain name".ljust(64,b"\0")}
EXPECTED = dict(SAVED)
EXPECTED[CLOCK_DOMAIN_NAME] = EXPECTED.pop(292)
EXPECTED[158] = EXPECTED[158].ljust(MAPIN, b"\xff")

def frame(i,p):
    h=struct.pack(">HBBHH",0x1722,3,0,i,len(p))
    return h+struct.pack(">H",binascii.crc_hqx(h+p,0xffff))+p

def container(saved=SAVED, entity=ENTITY, seq=7, corrupt_erased=False, model=OLD):
    area=b"".join(frame(i,saved[i]) if i in saved else b"\xff"*(10+n) for i,n in RECORDS)
    if corrupt_erased:
        area=bytearray(area); area[12+10]=0; area=bytes(area) # SUID erased header, dirty payload
    area+=b"\0"*(-len(area)%4)
    h=struct.pack("<5IQQI",0x334a4c4b,0x30000,seq,len(RECORDS),44+len(area),entity,model,3)
    blob=h+area
    return (blob+struct.pack("<I",zlib.crc32(blob))).ljust(SLOT,b"\xff")

def decode(blob):
    length=struct.unpack_from("<I",blob,16)[0]
    assert zlib.crc32(blob[:length-4])==struct.unpack_from("<I",blob,length-4)[0]
    pos=40; out={}
    for base, sizes in GROUPS:
        if base == 158: sizes = [MAPIN]*4
        if base == 222: sizes = [64]*NAMES
        for offset,n in enumerate(sizes):
            i = base+offset
            r=blob[pos:pos+10+n]; pos+=10+n
            if r==b"\xff"*len(r): continue
            assert struct.unpack_from(">H",r,4)[0]==i
            out[i]=r[10:]
    return out

def binding(p):
    h=struct.pack("<IIQHH",0x31474c42,11,OLD,0,20)+p
    return (h+struct.pack("<I",zlib.crc32(h))).ljust(64,b"\0")+b"\0"*576

class Migration(unittest.TestCase):
    def setUp(self):
        self.d=Path(tempfile.mkdtemp(prefix=self._testMethodName+"-",dir=ROOT))
        self.old=self.d/f"journal-{OLD:X}.bin"; self.new=self.d/f"journal-{NEW:X}.bin"
    def seed(self,**kw):
        self.old.write_bytes(container(**kw)+b"\xff"*SLOT)
    def run_import(self, driver=None):
        p=subprocess.run([driver or DRIVER,str(self.new)],capture_output=True,text=True)
        (self.d/"import.log").write_text(p.stdout+p.stderr)
        return p
    def test_upgrade_all_groups_and_latest_binding(self):
        self.seed(); latest=struct.pack(">BBHQQ",3,0,2,0x020000FFFE000003,0x0200C0FFEE000002)
        Path(str(self.old)+".bindings").write_bytes(binding(latest))
        p=self.run_import(); self.assertEqual(p.returncode,0,p.stderr)
        saved=decode(self.new.read_bytes())
        for i,v in EXPECTED.items(): self.assertEqual(saved.get(i),latest if i==26 else v,f"record {i}")
    def test_immediate_predecessor_384_is_imported(self):
        previous = 0x001BC5BBEE031384  # frozen shipping model, not the current identity
        blob = bytearray(container())
        struct.pack_into("<Q", blob, 28, previous)
        length = struct.unpack_from("<I", blob, 16)[0]
        struct.pack_into("<I", blob, length - 4, zlib.crc32(blob[:length - 4]))
        old = self.d / f"journal-{previous:X}.bin"
        old.write_bytes(bytes(blob) + b"\xff" * SLOT)
        result = self.run_import()
        self.assertEqual(result.returncode, 0, result.stderr)
        saved = decode(self.new.read_bytes())
        for key, value in EXPECTED.items():
            self.assertEqual(saved.get(key), value, f"record {key}")

    def test_24_channel_upgrade(self):
        previous = 0x024B4C4250420101
        old = self.d / f"journal-{previous:X}.bin"
        small = bytes.fromhex("0205022001006000")
        row = struct.pack(">4H", 2, 1, 0, 0)
        name = b"Last port".ljust(64, b"\0")
        saved = {61: small, 94: small, 160: row.ljust(32, b"\xff"),
                 192: row.ljust(320, b"\xff"), 222+21+44: name}
        good = container(saved=saved, model=previous)
        torn = bytearray(container(seq=8, model=previous))
        torn[64] ^= 1
        original = good + torn
        old.write_bytes(original)
        inode = old.stat().st_ino
        self.seed()  # ...0101 takes priority over an older installed layout.
        self.assertEqual(self.run_import().returncode, 0)
        added = b"".join(struct.pack(">4H", 2, ch, ch, 0) for ch in range(4,8))
        actual = decode(self.new.read_bytes())
        # "Last port": the first cluster of STREAM_PORT_OUTPUT 3, after this model's 4 input ports and 3 output
        # ports of MAPIN // 8 clusters each
        self.assertEqual(actual, {61:small, 94:bytes.fromhex("0205022002006000"), 160:row.ljust(MAPIN,b"\xff"),
                                  192:(row+added).ljust(320,b"\xff"), 222+21+7*(MAPIN//8):name})
        self.assertEqual(self.run_import().returncode, 0)
        self.assertEqual(old.stat().st_ino, inode)
        self.assertEqual(old.read_bytes(), original)
        self.assertEqual(decode(self.new.read_bytes()), actual)

    def test_fallback_keeps_old_journal_and_archive(self):
        self.seed(); original=self.old.read_bytes(); self.run_import()
        self.assertEqual(self.old.read_bytes(),original)
        self.assertEqual(Path(str(self.old)+".migrated").read_bytes(),original)
        # An old-slot write cannot mutate the archive or the new model.
        new=self.new.read_bytes(); self.old.write_bytes(container(seq=8)+b"\xff"*SLOT)
        self.assertEqual(Path(str(self.old)+".migrated").read_bytes(),original)
        self.assertEqual(self.new.read_bytes(),new)
    def test_removed_descriptor_is_dropped_and_logged(self):
        saved=dict(SAVED); saved[63]=SAVED[59]  # STREAM_INPUT 4, absent in target
        self.seed(saved=saved)
        p=self.run_import(REMOVED_DRIVER)
        self.assertEqual(p.returncode,0,p.stderr)
        self.assertTrue(self.new.exists(),p.stdout+p.stderr)
        self.assertEqual((p.stdout+p.stderr).count("drop record 63"),1)
    def test_foreign_entity_is_not_imported(self):
        self.seed(entity=ENTITY+1); self.run_import(); self.assertFalse(self.new.exists())
    def test_erased_header_dirty_payload_is_rejected(self):
        self.seed(corrupt_erased=True); self.run_import(); self.assertFalse(self.new.exists())
    def test_old_inode_is_archived_with_independent_fallback_copy(self):
        self.seed(); inode=self.old.stat().st_ino; self.run_import()
        self.assertEqual(Path(str(self.old)+".migrated").stat().st_ino,inode)
        self.assertNotEqual(self.old.stat().st_ino,inode)
    def test_latest_unbind_overrides_stale_bound_journal(self):
        self.seed(); Path(str(self.old)+".bindings").write_bytes(binding(b"\0"*20))
        self.run_import(); self.assertEqual(decode(self.new.read_bytes())[26],b"\0"*20)
    def test_corrupt_binding_log_slot_uses_other_slot(self):
        self.seed()
        first=binding(SAVED[26])[:64]
        torn=bytearray(binding(b"\0"*20)[:64]); torn[25]^=1
        Path(str(self.old)+".bindings").write_bytes(first+torn+b"\0"*512)
        self.run_import(); self.assertEqual(decode(self.new.read_bytes())[26],SAVED[26])
    def test_archive_collision_stops_without_hiding_retry(self):
        self.seed(); before=self.old.read_bytes()
        archive=Path(str(self.old)+".migrated"); archive.write_bytes(b"other snapshot")
        p=self.run_import(); self.assertNotEqual(p.returncode,0)
        self.assertFalse(self.new.exists()); self.assertEqual(self.old.read_bytes(),before)
        self.assertEqual(archive.read_bytes(),b"other snapshot")
    def test_retry_after_archive_publication(self):
        self.seed(); before=self.old.read_bytes()
        Path(str(self.old)+".migrated").write_bytes(before)
        Path(str(self.new)+".import").write_bytes(b"interrupted")
        self.assertEqual(self.run_import().returncode,0)
        self.assertEqual(decode(self.new.read_bytes()),EXPECTED)
    def test_custom_path_and_lowercase_current_name(self):
        self.seed(); self.new=self.d/"operator-chosen.bin"
        self.assertEqual(self.run_import().returncode,0)
        self.assertEqual(decode(self.new.read_bytes()),EXPECTED)
    def test_blank_records_remain_entirely_erased(self):
        self.seed(saved={}); self.run_import()
        self.assertEqual(decode(self.new.read_bytes()),{})
    def test_valid_newer_slot_wins(self):
        self.seed(); saved=dict(SAVED); saved[126]=struct.pack(">I",2345678)
        self.old.write_bytes(container()+container(saved=saved,seq=8))
        self.run_import(); self.assertEqual(decode(self.new.read_bytes()),EXPECTED | {126:saved[126]})
    def test_invalid_record_crc_rejects_whole_container(self):
        data=bytearray(container()); data[50]^=1
        n=struct.unpack_from("<I",data,16)[0]
        struct.pack_into("<I",data,n-4,zlib.crc32(data[:n-4]))
        self.old.write_bytes(data+b"\xff"*SLOT)
        self.run_import(); self.assertFalse(self.new.exists())
    def test_orphan_current_binding_log_stops_import(self):
        self.seed(); Path(str(self.new)+".bindings").write_bytes(b"acknowledged")
        self.assertNotEqual(self.run_import().returncode,0)
        self.assertFalse(self.new.exists())
    def other_model(self):
        # a journal of a model with no frozen schema here (the previous 32-channel model's)
        data=bytearray(container()); unknown=0x1bc5bbee031380
        struct.pack_into("<Q",data,28,unknown)
        n=struct.unpack_from("<I",data,16)[0]
        struct.pack_into("<I",data,n-4,zlib.crc32(data[:n-4]))
        path=self.d/f"journal-{unknown:X}.bin"; blob=bytes(data)+b"\xff"*SLOT
        path.write_bytes(blob)
        return path,blob
    def test_other_model_left_as_it_is_on_defaults(self):
        """another model's journal is not carried: the import publishes nothing (the store starts this
        model on its defaults), names the file in a warning, and leaves it byte for byte"""
        path,blob=self.other_model()
        p=self.run_import(); self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertIn(f"{path.name} is model",p.stdout+p.stderr)
        self.assertIn("does not carry",p.stdout+p.stderr)
        self.assertFalse(self.new.exists())
        self.assertEqual(path.read_bytes(),blob)
    def test_other_model_newer_than_a_24_channel_one(self):
        """a 24-channel journal beside another model's is older (it stays in place when carried): not carried"""
        self.seed(); seeded=self.old.read_bytes()
        path,blob=self.other_model()
        p=self.run_import(); self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertFalse(self.new.exists())
        self.assertEqual(self.old.read_bytes(),seeded)
        self.assertEqual(path.read_bytes(),blob)
    def test_unreadable_other_model_beside_a_24_channel_one(self):
        """another model's journal that cannot be read in full (torn, a directory, no permission) still
        counts as one: nothing is carried, the import does not fail, and no file is touched"""
        for kind in ("short", "directory", "unreadable"):
            with self.subTest(kind=kind):
                self.setUp(); self.seed(); seeded=self.old.read_bytes()
                other=self.d/f"journal-{0x1bc5bbee031380:X}.bin"
                if kind == "directory": other.mkdir()
                else: other.write_bytes(container()[:20])
                if kind == "unreadable": other.chmod(0)
                p=self.run_import(); self.assertEqual(p.returncode,0,p.stdout+p.stderr)
                self.assertIn("does not carry",p.stdout+p.stderr)
                self.assertFalse(self.new.exists())
                self.assertEqual(self.old.read_bytes(),seeded)
                if kind != "directory": other.chmod(0o600); self.assertEqual(other.read_bytes(),container()[:20])
    def provisioned(self):
        return self.d/f"journal-soc-1-{NEW:X}.bin", self.d/"journal-soc-1.bin"
    def test_fixed_name_that_is_not_a_journal_file(self):
        """a provisioned board's fixed name that is a directory, a symbolic link or unreadable: the import
        does not fail, carries nothing and leaves it as it is"""
        for kind in ("directory", "symlink", "dangling", "unreadable"):
            with self.subTest(kind=kind):
                self.setUp(); self.seed(); seeded=self.old.read_bytes()
                self.new, fixed = self.provisioned()
                target=self.d/"elsewhere.bin"
                if kind == "directory": fixed.mkdir()
                elif kind == "unreadable": fixed.write_bytes(b"x"); fixed.chmod(0)
                else:
                    if kind == "symlink": target.write_bytes(b"x")
                    fixed.symlink_to(target.name)
                p=self.run_import(); self.assertEqual(p.returncode,0,p.stdout+p.stderr)
                self.assertIn(f"{fixed.name} is an earlier image's journal",p.stdout+p.stderr)
                self.assertFalse(self.new.exists())
                self.assertEqual(self.old.read_bytes(),seeded)
                if kind in ("symlink","dangling"): self.assertEqual(os.readlink(fixed),target.name)
                self.assertEqual(target.exists(),kind=="symlink")
    def test_previous_model_keeps_a_journal_of_its_own(self):
        """the model this one replaces gets an erased journal of its own, created once and never
        touched after, so a fallback to its image never scans the directory and finds this one"""
        previous=self.d/f"journal-{NEW-1:X}.bin"
        p=self.run_import(); self.assertEqual(p.returncode,0,p.stdout+p.stderr)
        self.assertEqual(previous.read_bytes(),b"\xff"*2*SLOT)
        self.assertIn("created blank",p.stdout)
        previous.write_bytes(b"its settings"); self.new.write_bytes(b"existing")
        p=self.run_import(); self.assertEqual(p.returncode,0)
        self.assertEqual(previous.read_bytes(),b"its settings")
        self.assertEqual(self.new.read_bytes(),b"existing")
        previous.unlink(); self.run_import()  # a board whose journal an earlier image of this model made
        self.assertEqual(previous.read_bytes(),b"\xff"*2*SLOT)
        self.assertEqual(self.new.read_bytes(),b"existing")
    def test_previous_model_keeps_its_fixed_name_when_provisioned(self):
        self.new, fixed = self.provisioned()
        self.assertEqual(self.run_import().returncode,0)
        self.assertEqual(fixed.read_bytes(),b"\xff"*2*SLOT)
        self.assertFalse((self.d/f"journal-{NEW-1:X}.bin").exists())
    def test_24_channel_carry_creates_the_previous_journal_after(self):
        """the blank previous journal is made after the scan, so it never stops a 24-channel carry"""
        self.seed(); self.assertEqual(self.run_import().returncode,0)
        self.assertEqual(decode(self.new.read_bytes()),EXPECTED)
        self.assertEqual((self.d/f"journal-{NEW-1:X}.bin").read_bytes(),b"\xff"*2*SLOT)
    def test_blank_other_journal_does_not_stop_a_24_channel_carry(self):
        """a blank journal, as made for the previous model, holds no settings: a 24-channel one beside it
        is carried, by model name and beside a provisioned board's blank fixed name; one byte written in
        it, and it counts again"""
        for provisioned in (False, True):
            with self.subTest(provisioned=provisioned):
                self.setUp(); self.seed()
                blank=self.d/f"journal-{NEW-1:X}.bin"
                if provisioned: self.new, blank = self.provisioned()
                blank.write_bytes(b"\xff"*2*SLOT)
                p=self.run_import(); self.assertEqual(p.returncode,0,p.stdout+p.stderr)
                self.assertNotIn("does not carry",p.stdout)
                self.assertEqual(decode(self.new.read_bytes()),EXPECTED)
                self.assertEqual(blank.read_bytes(),b"\xff"*2*SLOT)
                self.new.unlink(); blank.write_bytes(b"\0"+b"\xff"*(2*SLOT-1))
                self.assertEqual(self.run_import().returncode,0)
                self.assertFalse(self.new.exists())
    def test_existing_current_is_untouched(self):
        self.seed(); self.new.write_bytes(b"existing"); self.run_import()
        self.assertEqual(self.new.read_bytes(),b"existing")
    def test_torn_newer_slot_uses_complete_older(self):
        self.seed(); damaged=bytearray(container(seq=8)); damaged[70]^=1
        self.old.write_bytes(container()+damaged); self.run_import()
        self.assertEqual(decode(self.new.read_bytes()),EXPECTED)

if __name__=="__main__":
    DRIVER = str(Path(sys.argv.pop(1)).resolve())
    REMOVED_DRIVER = str(Path(sys.argv.pop(1)).resolve())
    ROOT = Path(os.environ["JOURNAL_TEST_DIR"]) if "JOURNAL_TEST_DIR" in os.environ else Path(tempfile.mkdtemp(prefix="journal-test-"))
    ROOT.mkdir(parents=True, exist_ok=True)
    print("fixtures:",ROOT)
    unittest.main()
