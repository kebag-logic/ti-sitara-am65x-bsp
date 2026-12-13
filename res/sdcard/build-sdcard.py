#!/usr/bin/env python3
"""Build a factory PB2 (or SK-AM62B-P1) SD card with genimage; never accesses a block device."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import uuid
import zlib

HERE = Path(__file__).resolve().parent


def pb2_conf(name):
    conf = subprocess.run(["sh", HERE.parents[1] / "tools/board-conf.sh", "pb2", name],
                          check=True, capture_output=True, text=True)
    return conf.stdout.strip()


def run(*args):
    subprocess.run([str(x) for x in args], check=True)


def layout_config(layout, image_name):
    table = layout["partitiontable"]
    assert table["label"] == "dos" and table["sectorsize"] == 512
    parts = table["partitions"]
    assert len(parts) == 4
    assert [int(p["type"], 16) for p in parts] == [12, 131, 131, 131]
    assert parts[0].get("bootable") and not any(p.get("bootable") for p in parts[1:])
    assert parts[0]["start"] == 2048
    assert parts[1]["start"] >= 2048 + 600 * 2048  # RAUC boot-mbr-switch region
    end = 0
    for part in parts:
        assert part["start"] >= end and part["size"] > 0
        end = part["start"] + part["size"]
    assert layout["device_bytes"] == end * 512
    assert parts[-1]["size"] == 256 * 2048
    assert table["id"] == "0x424f5350"
    lines = [f'image "{image_name}" {{', '  hdimage {',
             '    partition-table-type = "mbr"',
             f'    disk-signature = {table["id"]}', '  }',
             f'  size = {layout["device_bytes"]}']
    for name, offset in [("env-primary", 0x80000), ("env-redundant", 0xc0000)]:
        lines += [f'  partition {name} {{', '    in-partition-table = false',
                  f'    offset = {offset}', '    size = 126976',
                  f'    image = "{name}.bin"', '  }']
    for name, part in zip(["boot", "rootfs.0", "rootfs.1", "data"], parts):
        suffix = "vfat" if name == "boot" else "ext4"
        lines += [f'  partition {name} {{', f'    offset = {part["start"] * 512}',
                  f'    size = {part["size"] * 512}',
                  f'    partition-type = 0x{part["type"]}',
                  f'    image = "{name}.{suffix}"']
        if part.get("bootable"):
            lines += ['    bootable = true']
        lines += ['  }']
    return "\n".join(lines + ['}', ''])


def environment(path, flag):
    entries = {}
    for line in path.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        key, value = line.split("=", 1)
        if re.search(r"(^eth\d*addr$|^serial#$|password|secret|private.*key)", key, re.I):
            raise ValueError(f"device-specific environment variable: {key}")
        entries[key] = value
    entries.update(BOOT_ORDER="A B", BOOT_A_LEFT="3", BOOT_B_LEFT="3")
    assert "bootcmd" in entries and "kernel_comp_addr_r" in entries
    data = b"\0".join(f"{k}={v}".encode() for k, v in sorted(entries.items())) + b"\0\0"
    assert len(data) <= 0x1f000 - 5
    data = data.ljust(0x1f000 - 5, b"\xff")
    return struct.pack("<IB", zlib.crc32(data), flag) + data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rootfs-tar", type=Path, required=True)
    parser.add_argument("--boot-dir", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--name", default="sdcard-" + (HERE.parents[1] / "VERSION").read_text().strip() + ".img")
    parser.add_argument("--layout", type=Path, default=HERE / "layout.json")
    parser.add_argument("--env", type=Path, default=HERE / "factory-env.txt")
    parser.add_argument("--genimage", default="genimage")
    # the device tree each slot must carry: the PocketBeagle 2's Ethernet Cap
    # tree; the SK-AM62B-P1 card (build-tdm8-uac2-sk.sh sdcard) names its own
    parser.add_argument("--dtb", default=pb2_conf("DTB_ETHCAP_NAME") + ".dtb")
    args = parser.parse_args()
    assert Path(args.dtb).name == args.dtb and args.dtb.endswith(".dtb")
    assert Path(args.name).name == args.name and args.name.endswith(".img")
    # fakeroot spans extraction and mke2fs -d, preserving numeric target owners.
    if os.geteuid() != 0:
        raise SystemExit("run under fakeroot (or as root)")
    # Reproducible card: mtools and mke2fs date everything SOURCE_DATE_EPOCH,
    # by default the BSP commit's date (the kernel's KBUILD_BUILD_TIMESTAMP).
    if not os.environ.get("SOURCE_DATE_EPOCH"):
        epoch = subprocess.run([sys.executable, HERE.parents[1] / "tools/version.py", "epoch"],
                               capture_output=True, text=True)
        if epoch.returncode == 0:
            os.environ["SOURCE_DATE_EPOCH"] = epoch.stdout.strip()
        else:
            os.environ.pop("SOURCE_DATE_EPOCH", None)
    work = args.work_dir.resolve()
    out = args.output_dir.resolve()
    work.mkdir(parents=True, exist_ok=False)
    out.mkdir(parents=True, exist_ok=True)
    assert not (out / args.name).exists(), "refusing to overwrite an image"
    slot = work / "slot"
    slot.mkdir()
    inputs = work / "inputs"
    inputs.mkdir()
    exclusions = ["*/.ssh", "*/ssh_host_*", "./data/*", "data/*",
                  "*/rauc.status", "*/var/lib/rauc/*", "*/machine-id",
                  "*/random-seed"]
    run("tar", "--numeric-owner", *[f"--exclude={p}" for p in exclusions],
        "-xzf", args.rootfs_tar.resolve(), "-C", slot)
    for required in ["boot/Image.gz", f"boot/{args.dtb}",
                     "etc/rauc/system.conf", "usr/sbin/milan-ctrld"]:
        assert (slot / required).is_file(), required
    # The release bundle is already generic. Keep both slots byte-identical.
    assert not list((slot / "etc/ssh").glob("ssh_host_*"))
    assert not (slot / "root/.ssh/authorized_keys").exists()
    assert not list((slot / "data").iterdir())
    layout = json.loads(args.layout.read_text())
    parts = layout["partitiontable"]["partitions"]
    cfg = layout_config(layout, args.name)
    (out / "genimage.cfg").write_text(cfg)
    for name, flag in [("env-primary", 1), ("env-redundant", 0)]:
        (inputs / f"{name}.bin").write_bytes(environment(args.env, flag))
    boot = inputs / "boot.vfat"
    with boot.open("wb") as stream:
        stream.truncate(parts[0]["size"] * 512)
    # mformat preserves the exact FAT sector count required by the K3 ROM.
    # The volume serial and the ext4 UUIDs and hash seeds are otherwise random:
    # derived from the image name instead, so a rebuild is byte-identical.
    serial = f"{zlib.crc32(args.name.encode()):08x}"
    run("mformat", "-i", boot, "-R", "6", "-F", "-v", "BOOT", "-N", serial, "::")
    for name in ["tiboot3.bin", "tispl.bin", "u-boot.img", "boot.scr"]:
        source = args.boot_dir.resolve() / name
        assert source.is_file() and source.stat().st_size > 0, source
        run("mcopy", "-i", boot, source, f"::/{name}")
    for index, name in [(1, "rootfs.0"), (2, "rootfs.1"), (3, "data")]:
        image = inputs / f"{name}.ext4"
        with image.open("wb") as stream:
            stream.truncate(parts[index]["size"] * 512)
        fs_uuid = uuid.uuid5(uuid.NAMESPACE_URL, f"{args.name}/{name}")
        seed = uuid.uuid5(fs_uuid, "hash_seed")
        cmd = ["mke2fs", "-q", "-F", "-t", "ext4", "-L", name, "-U", fs_uuid,
               "-E", f"lazy_itable_init=0,lazy_journal_init=0,hash_seed={seed}"]
        if name != "data":
            cmd += ["-d", slot]
        run(*cmd, image)
    run(args.genimage, "--config", out / "genimage.cfg", "--inputpath", inputs,
        "--outputpath", out, "--tmppath", work / "genimage-tmp", "--rootpath", slot)
    run("python3", HERE / "test-sd-layout.py", "--layout", args.layout,
        "--image", out / args.name)
    receipt = {"rootfs_tar_sha256": hashlib.file_digest(args.rootfs_tar.open("rb"), "sha256").hexdigest(),
               "image": args.name, "bytes": (out / args.name).stat().st_size,
               "factory_changes": exclusions}
    (out / "build-receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(out / args.name)


if __name__ == "__main__":
    main()
