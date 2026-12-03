# SPDX-License-Identifier: Apache-2.0
"""Turn a built bundle or image into what QEMU boots: a root disk and a kernel.

Inputs are recognised by their content, never by their name:

- a RAUC bundle (.raucb): a squashfs whose manifest names the slot's root file
  system tarball; needs unsquashfs (squashfs-tools, or Buildroot's
  output/host/bin/unsquashfs through $UNSQUASHFS);
- a root file system tarball (rootfs.tar, .tar.gz, .tar.xz);
- an SD card image (.img, also xz- or gzip-compressed): the first ext4
  partition holding /sbin/init is the root.

The kernel is the image's own: /boot/Image* in the root file system (the RAUC
slot layout), else the kernel the default extlinux label of a FAT boot
partition names. Its embedded configuration must enable every option of
kernel/virt.config. The image is only read; everything made from it goes to
the work directory, keyed by the input's sha256 so a second run reuses it.
Anything that keeps an input from giving a guest is an InputError with one
line of reason: a failed staging tool (its own reason follows), damaged
compressed data, and a file name the input chose that would take the host
outside the input's own tree (see inside()). A prepared.json that does not
read back is stale, so the guest is prepared again. Requirement VT-1 of
docs/virtual-testing.md.
"""

from __future__ import annotations

import configparser
import gzip
import hashlib
import json
import lzma
import os
import re
import shutil
import subprocess
import tempfile
import zlib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
ETH_MAC = "02:56:54:00:00:01"  # locally administered; the guest names this NIC eth0
USB_MAC = "02:56:54:00:01:01"  # and this one usb0
SECTOR = 512
CHUNK = 1 << 20
STDERR_LINES = 5  # of a failed tool's stderr, kept in the InputError: its reason, not its noise
# What gzip and lzma raise for truncated or corrupt data (gzip.BadGzipFile is an
# OSError); prepare() turns each into an InputError naming the input.
DECOMPRESSION_ERRORS = (EOFError, lzma.LZMAError, zlib.error, gzip.BadGzipFile)


class InputError(Exception):
    """The input cannot be turned into a bootable guest; the message says why."""


@dataclass(frozen=True)
class Guest:
    """What prepare() made: the root disk, the kernel and where they came from."""

    root_disk: Path
    kernel: Path
    kind: str
    kernel_source: str


def plain_name(name: str, what: str) -> str:
    """NAME, a relative path the input chose; InputError when it is empty, holds a NUL, is absolute
    or has a ".." part. WHAT names it in the refusal."""
    if "\0" in name:
        raise InputError(f"{what} holds a NUL byte")
    if not name or PurePosixPath(name).is_absolute() or ".." in PurePosixPath(name).parts:
        raise InputError(f"{what} {name!r} is not a plain path inside the input")
    return name


def inside(root: Path, name: str, what: str) -> Path:
    """ROOT/NAME resolved on the host, for a NAME the input chose; InputError unless it stays below ROOT.

    NAME must pass plain_name(). The path is then resolved through every symbolic link, as the host
    would open it, and must still be below ROOT resolved: a link the image made, absolute or
    relative, that leaves ROOT is refused.
    """
    plain_name(name, what)
    base = Path(os.path.realpath(root))
    resolved = Path(os.path.realpath(base / name))
    if not resolved.is_relative_to(base):
        raise InputError(f"{what} {name!r} leads outside the input, through a symbolic link")
    return resolved


def sha256_file(path: Path) -> str:
    """The file's sha256, in hex, read in CHUNK pieces."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def _opener(head: bytes):
    """The decompressing open() for a gzip or xz stream, or None for plain data."""
    if head.startswith(b"\x1f\x8b"):
        return gzip.open
    if head.startswith(b"\xfd7zXZ\x00"):
        return lzma.open
    return None


def _is_tar(block: bytes) -> bool:
    """Whether a first block carries the POSIX tar magic at offset 257."""
    return len(block) >= 262 and block[257:262] == b"ustar"


def detect(path: Path) -> str:
    """'raucb', 'tar' or 'img' from the first bytes; InputError for anything else."""
    with path.open("rb") as stream:
        head = stream.read(SECTOR)
    if head.startswith(b"hsqs"):
        return "raucb"
    opener = _opener(head)
    if opener is not None:
        with opener(path, "rb") as stream:
            head = stream.read(SECTOR)
        if _is_tar(head):
            return "tar"
        if head[510:512] == b"\x55\xaa":
            return "img"
        raise InputError(f"{path}: compressed, but neither a tarball nor a disk image")
    if _is_tar(head):
        return "tar"
    if head[510:512] == b"\x55\xaa":
        return "img"
    raise InputError(f"{path}: not a RAUC bundle, a root file system tarball or a disk image")


def _run(*args: str) -> subprocess.CompletedProcess:
    """Run one staging tool; InputError with the end of its stderr when it fails."""
    tool = Path(args[0]).name
    try:
        return subprocess.run(args, check=True, text=True, capture_output=True)
    except FileNotFoundError:
        raise InputError(f"{tool} is not installed (tests/virtual/host-deps.sh lists the host tools)") from None
    except subprocess.CalledProcessError as error:
        reason = "\n".join(error.stderr.strip().splitlines()[-STDERR_LINES:]) or "no error output"
        what = Path(args[2]).name if tool == "fakeroot" else tool  # fakeroot runs stage-root.sh
        raise InputError(f"{what} failed (exit status {error.returncode}):\n{reason}") from None


def _plain_image(path: Path, scratch: Path) -> Path:
    """The disk image itself, decompressed into scratch when it is compressed."""
    with path.open("rb") as stream:
        opener = _opener(stream.read(8))
    if opener is None:
        return path
    plain = scratch / "disk.img"
    with opener(path, "rb") as source, plain.open("wb") as target:
        shutil.copyfileobj(source, target, CHUNK)
    return plain


def _partitions(disk: Path) -> list[int]:
    """Byte offsets of the disk image's partitions, in table order."""
    table = json.loads(_run("sfdisk", "-J", str(disk)).stdout).get("partitiontable")
    if not table:
        raise InputError(f"{disk.name}: sfdisk finds no partition table")
    sector = int(table.get("sectorsize", SECTOR))
    return [int(part["start"]) * sector for part in table.get("partitions", [])]


def _ext4_has_init(disk: Path, offset: int) -> bool:
    """Whether the ext4 partition at this byte offset holds /sbin/init (debugfs stat)."""
    stat = subprocess.run(["debugfs", "-R", "stat /sbin/init", f"{disk}?offset={offset}"],
                          text=True, capture_output=True)
    return stat.returncode == 0 and "Inode:" in stat.stdout


def _fat_kernel(disk: Path, offset: int, into: Path) -> str | None:
    """Copy the kernel a FAT partition's default extlinux label names; its name, or None."""
    volume = f"{disk}@@{offset}"
    listing = subprocess.run(["mdir", "-b", "-i", volume, "::/"], text=True, capture_output=True)
    if listing.returncode != 0:
        return None
    conf = subprocess.run(["mtype", "-i", volume, "::/extlinux/extlinux.conf"],
                          text=True, capture_output=True)
    name = _extlinux_kernel(conf.stdout) if conf.returncode == 0 else None
    if name is None:
        images = [line[3:] for line in listing.stdout.split() if re.fullmatch(r"::/Image[^/]*", line)]
        name = images[0] if len(images) == 1 else None
    if name is None:
        return None
    # A path inside the FAT volume, which mtools reads, not the host: only its form is checked.
    path = plain_name(name.lstrip("/"), "the boot partition's kernel name")
    _run("mcopy", "-n", "-i", volume, f"::/{path}", str(into))
    return name


def _extlinux_kernel(conf: str) -> str | None:
    """The kernel path of the default label in an extlinux.conf, else of its first label."""
    labels, default, current = {}, None, None
    for line in conf.splitlines():
        words = line.split(None, 1)
        if len(words) != 2:
            continue
        key, value = words[0].lower(), words[1].strip()
        if key == "default":
            default = value
        elif key == "label":
            current = value
        elif key in ("kernel", "linux") and current is not None:
            labels.setdefault(current, value)
    if not labels:
        return None
    return labels.get(default, next(iter(labels.values())))


def _raucb_rootfs(bundle: Path, scratch: Path) -> Path:
    """The root file system tarball a RAUC bundle's manifest names, unpacked into scratch."""
    unsquashfs = os.environ.get("UNSQUASHFS") or shutil.which("unsquashfs")
    if not unsquashfs:
        raise InputError("a RAUC bundle needs unsquashfs: install squashfs-tools, or set "
                         "UNSQUASHFS to Buildroot's output/host/bin/unsquashfs")
    content = scratch / "bundle"
    _run(unsquashfs, "-no-xattrs", "-d", str(content), str(bundle))
    manifest = configparser.ConfigParser()
    try:
        manifest.read(content / "manifest.raucm")
    except configparser.Error as error:
        raise InputError(f"{bundle}: its manifest does not parse: {error}") from None
    if not manifest.has_option("image.rootfs", "filename"):
        raise InputError(f"{bundle}: its manifest has no [image.rootfs] filename")
    tarball = inside(content, manifest.get("image.rootfs", "filename"), f"{bundle}: its rootfs filename")
    if not tarball.is_file() or detect(tarball) != "tar":
        raise InputError(f"{bundle}: its rootfs image {tarball.name} is not a tarball")
    return tarball


def _decompressed_kernel(source: Path, target: Path) -> None:
    """QEMU loads an arm64 Image uncompressed; a gzip'd Image.gz is inflated."""
    with source.open("rb") as stream:
        gzipped = stream.read(2) == b"\x1f\x8b"
    with (gzip.open if gzipped else open)(source, "rb") as src, target.open("wb") as dst:
        shutil.copyfileobj(src, dst, CHUNK)


def kernel_config(kernel: Path) -> dict[str, str] | None:
    """The configuration an Image embeds (CONFIG_IKCONFIG), or None when it embeds none."""
    data = kernel.read_bytes()
    start = data.find(b"IKCFG_ST")
    end = data.find(b"IKCFG_ED", start)
    if start < 0 or end < 0:
        return None
    try:
        text = gzip.decompress(data[start + 8:end]).decode()
    except (OSError, EOFError, zlib.error, UnicodeDecodeError) as error:
        raise InputError(f"the kernel's embedded configuration does not decompress: {error}") from None
    return dict(re.findall(r"^(CONFIG_\w+)=(.*)$", text, re.M))


def required_options() -> dict[str, str]:
    """kernel/virt.config: what a guest kernel needs on QEMU's virt machine."""
    text = (HERE / "kernel" / "virt.config").read_text()
    return dict(re.findall(r"^(CONFIG_\w+)=(.*)$", text, re.M))


def missing_options(config: dict[str, str]) -> list[str]:
    """Each required option the configuration does not set to the required value."""
    return [f"{name}={value}" for name, value in required_options().items()
            if config.get(name) != value]


def _stamp(input_sha256: str) -> str:
    """What decides whether a prepared guest is still current: the input, and the code
    and options that stage, profile and vet it."""
    tools = b"".join((HERE / name).read_bytes()
                     for name in ("guest-profile.sh", "profile-pins.txt", "stage-root.sh", "image.py",
                                  "kernel/virt.config"))
    return f"{input_sha256} {hashlib.sha256(tools).hexdigest()} {ETH_MAC} {USB_MAC}"


def _recorded(stamp_file: Path) -> dict | None:
    """What an earlier prepare() recorded, or None when it does not read back whole."""
    try:
        recorded = json.loads(stamp_file.read_text())
    except (OSError, ValueError):  # ValueError covers a UnicodeDecodeError too
        return None
    if not isinstance(recorded, dict) or not all(isinstance(recorded.get(key), str)
                                                 for key in ("stamp", "kind", "kernel_source")):
        return None
    return recorded


def prepare(source: Path, work: Path, log=print) -> Guest:
    """Make (or reuse) the root disk and kernel for one input; InputError when impossible."""
    try:
        return _prepare(source.resolve(), work, log)
    except DECOMPRESSION_ERRORS as error:
        kind = type(error)
        module = kind.__module__.lstrip("_")  # lzma's errors come from _lzma
        name = kind.__qualname__ if module == "builtins" else f"{module}.{kind.__qualname__}"
        raise InputError(f"{source}: its compressed data is damaged ({name}: {error})") from None


def _prepare(source: Path, work: Path, log) -> Guest:
    """prepare(), whose decompression errors the caller turns into an InputError."""
    if not source.is_file():
        raise InputError(f"{source}: no such file")
    kind = detect(source)
    digest = sha256_file(source)
    out = work / digest[:16]
    out.mkdir(parents=True, exist_ok=True)
    stamp_file, root_disk, kernel = out / "prepared.json", out / "root.ext4", out / "Image"
    stamp = _stamp(digest)
    recorded = _recorded(stamp_file) if stamp_file.is_file() else None
    if recorded is not None:
        if recorded["stamp"] == stamp and root_disk.is_file() and kernel.is_file():
            log(f"reusing {out} (prepared from this input before)")
            return Guest(root_disk, kernel, recorded["kind"], recorded["kernel_source"])

    with tempfile.TemporaryDirectory(prefix="vt-prepare-", dir=out) as scratch_name:
        scratch = Path(scratch_name)
        staging = scratch / "root"
        staging.mkdir()
        kernel_raw = scratch / "kernel"
        kernel_source = None
        if kind == "img":
            disk = _plain_image(source, scratch)
            offsets = _partitions(disk)
            root_offset = next((off for off in offsets if _ext4_has_init(disk, off)), None)
            if root_offset is None:
                raise InputError(f"{source}: no ext4 partition holds /sbin/init")
            stage_kind, stage_source = "ext4", f"{disk}?offset={root_offset}"
        else:
            stage_kind = "tar"
            stage_source = str(_raucb_rootfs(source, scratch) if kind == "raucb" else source)
        log(f"staging the root file system ({kind})")
        _run("fakeroot", "sh", str(HERE / "stage-root.sh"), stage_kind, stage_source,
             str(staging), str(root_disk), ETH_MAC, USB_MAC)

        boot_images = sorted(staging.glob("boot/Image*"))
        if boot_images:
            name = boot_images[0].relative_to(staging).as_posix()
            shutil.copyfile(inside(staging, name, f"{source}: its kernel"), kernel_raw)
            kernel_source = "/" + name
        elif kind == "img":
            for off in offsets:
                name = _fat_kernel(disk, off, kernel_raw)
                if name:
                    kernel_source = f"boot partition {name}"
                    break
        if kernel_source is None:
            raise InputError(f"{source}: no kernel in /boot of its root, nor on a boot partition")
        _decompressed_kernel(kernel_raw, kernel)

    config = kernel_config(kernel)
    if config is None:
        log("warning: the kernel embeds no configuration (CONFIG_IKCONFIG); "
            "kernel/virt.config cannot be checked")
    else:
        missing = missing_options(config)
        if missing:
            raise InputError("the image's kernel lacks options QEMU's virt machine needs: "
                             + ", ".join(missing) + " (merge kernel/virt.config into its configuration)")
    stamp_file.write_text(json.dumps({"stamp": stamp, "kind": kind,
                                      "kernel_source": kernel_source}, indent=1) + "\n")
    return Guest(root_disk, kernel, kind, kernel_source)
