#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Write the build receipt next to the images: what went into them, and with which tools.

Usage: make release LOADERS=DIR [SK_LOADERS=DIR], or make receipt LOADERS="DIR..."
       tools/build-receipt.py --version V --images DIR --br-src DIR --br-host DIR [--loaders DIR...]

Writes IMAGES/receipt-V.json; docs/build/container.md#the-receipt lists what it holds.
Its host and tools are those of the shell it runs in: make release runs it in the shell
that built the images. It stops when git cannot say what the tree holds.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
# The tools the release recipe takes from PATH: the kernel's, the slot archive's, the cards'.
HOST_TOOLS = {
    "aarch64-linux-gnu-gcc": ["--version"],
    "aarch64-linux-gnu-ld": ["--version"],
    "gcc": ["--version"],
    "make": ["--version"],
    "python3": ["--version"],
    "openssl": ["version"],
    "depmod": ["--version"],
    "tar": ["--version"],
    "gzip": ["--version"],
    "xz": ["--version"],
    "fakeroot": ["--version"],
    "mke2fs": ["-V"],
    "mcopy": ["--version"],
}
# The ones it takes from Buildroot's host folder: the bundle's, the boot folder's, the card's.
BR_HOST_TOOLS = {
    "rauc": ["--version"],
    "mksquashfs": ["-version"],
    "mkimage": ["-V"],
    "dtc": ["--version"],
    "genimage": ["--version"],
}
# Programs whose paths Buildroot's target packages record (docs/build/reproducible-build.md).
RECORDED_PROGRAMS = ("rsh", "xauth", "passwd")


def checked(*command, cwd=None):
    """What the command prints, trailing space stripped; the receipt stops when it fails."""
    cwd = cwd or ROOT
    done = subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=False)
    if done.returncode:
        sys.exit(f"build-receipt: {' '.join(command)} in {cwd}: {done.stderr.strip()}")
    return done.stdout.rstrip()


def tool_version(path, args):
    """The first line the tool prints for its version; "not found" or "exit N" instead."""
    try:
        done = subprocess.run([str(path), *args], capture_output=True, text=True, check=False)
    except OSError:
        return "not found"
    if done.returncode:
        return f"exit {done.returncode}"
    return next(iter((done.stdout + done.stderr).strip().splitlines()), "")


def tool_versions(br_host):
    host = {name: tool_version(name, args) for name, args in HOST_TOOLS.items()}
    buildroot = {name: tool_version(Path(br_host) / "bin" / name, args)
                 for name, args in BR_HOST_TOOLS.items()}
    return {"host": host, "buildroot": buildroot}


def sha256(path, length=None):
    """The sha256 of the file, or of its first length bytes."""
    digest = hashlib.sha256()
    left = os.path.getsize(path) if length is None else length
    with open(path, "rb") as stream:
        while left:
            block = stream.read(min(left, 1 << 20))
            if not block:
                sys.exit(f"build-receipt: {path} is shorter than {length} bytes")
            digest.update(block)
            left -= len(block)
    return digest.hexdigest()


def raucb_payload_sha256(path):
    """The sha256 of a bundle without its signature, which carries the signing time.

    A RAUC bundle is the payload, the CMS signature, then the signature's size
    as a big-endian 64-bit number."""
    size = os.path.getsize(path)
    with open(path, "rb") as stream:
        stream.seek(size - 8)
        signature = struct.unpack(">Q", stream.read(8))[0]
    return sha256(path, size - 8 - signature)


def images(folder, version):
    """{relative path: sha256} of this version's outputs under folder, work folders aside."""
    folder = Path(folder)
    found = {}
    for path in sorted(folder.rglob(f"*{version}*")):
        relative = path.relative_to(folder)
        if (path.is_file() and not path.name.startswith("receipt-")
                and not any(part.startswith("work-") for part in relative.parts)):
            found[str(relative)] = sha256(path)
    return found


def loader_names(folders):
    """{name: folder}: each name is the shortest tail of the folder's path no other shares."""
    paths = sorted({Path(folder).resolve() for folder in folders})
    depth = 1
    while True:
        names = ["/".join(path.parts[-depth:]) for path in paths]
        if len(set(names)) == len(names):
            return dict(zip(names, paths))
        depth += 1


def loaders(folders):
    found = {}
    for name, folder in loader_names(folders).items():
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                found[f"{name}/{path.relative_to(folder)}"] = sha256(path)
    return found


def checkout(folder):
    """The commit of the git checkout at folder; None when folder is not the top of one."""
    folder = Path(folder).resolve()
    if not folder.is_dir():
        return None
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=folder,
                         capture_output=True, text=True, check=False)
    if top.returncode or Path(top.stdout.strip()) != folder:
        return None
    return checked("git", "rev-parse", "HEAD", cwd=folder)


def inputs(br_src, loader_folders):
    kernel = checkout(ROOT / "linux")
    # The kernel script clones the tag in KVER, not the gitlink, into an empty linux/.
    tags = kernel and checked("git", "tag", "--points-at", "HEAD", cwd=ROOT / "linux").split()
    return {
        "buildroot_tree": checkout(br_src),
        "kernel_tree": kernel,
        "kernel_tag": " ".join(sorted(tags)) if tags else None,
        "loaders": loaders(loader_folders),
    }


def epoch():
    """The date the build scripts stamp: SOURCE_DATE_EPOCH, else the commit's (res/build-date.sh)."""
    value = os.environ.get("SOURCE_DATE_EPOCH") or checked(
        sys.executable, str(ROOT / "tools" / "version.py"), "epoch")
    return int(value)


def host(stamp):
    """The host facts that change bytes, and the container that was the host."""
    return {
        "container": os.environ.get("BUILD_CONTAINER"),
        "utc_offset": time.strftime("%z", time.localtime(stamp)),
        "programs": {name: shutil.which(name) for name in RECORDED_PROGRAMS},
    }


def release(output):
    """make release's own output folder, and the checkouts as its check found them before the build."""
    checkouts = Path(output) / "kl-release-checkouts.json"
    try:
        state = json.loads(checkouts.read_text())
    except (OSError, ValueError) as e:
        sys.exit(f"build-receipt: {checkouts}: {e}")
    return {"output_dir": str(Path(output).resolve()), "checkouts": state}


def receipt(version, images_dir, br_src, br_host, loader_folders, release_output=None):
    stamp = epoch()
    hashes = images(images_dir, version)
    extra = {"release": release(release_output)} if release_output else {}
    return {
        **extra,
        "bsp": {
            "version": version,
            "commit": checked("git", "rev-parse", "HEAD"),
            # the kernel tree is the tag in KVER, not the gitlink: inputs record it
            "changes": checked("git", "status", "--porcelain", "--untracked-files=normal",
                               "--ignore-submodules=all").splitlines(),
            "source_date_epoch": stamp,
        },
        "host": host(stamp),
        "inputs": inputs(br_src, loader_folders),
        "tools": tool_versions(br_host),
        "images": hashes,
        "raucb_payloads": {name: raucb_payload_sha256(Path(images_dir) / name)
                           for name in hashes if name.endswith(".raucb")},
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--version", required=True)
    parser.add_argument("--images", required=True, type=Path)
    parser.add_argument("--br-src", required=True)
    parser.add_argument("--br-host", required=True)
    parser.add_argument("--loaders", nargs="*", default=[])
    parser.add_argument("--release-output", help="make release's output folder (tools/release.sh)")
    args = parser.parse_args(argv)
    if not args.version:
        parser.error("empty --version: tools/version.py version failed")
    if not args.images.is_dir():
        parser.error(f"no images folder {args.images}")
    content = receipt(args.version, args.images, args.br_src, args.br_host, args.loaders, args.release_output)
    target = args.images / f"receipt-{args.version}.json"
    target.write_text(json.dumps(content, indent=2, sort_keys=True) + "\n")
    print(target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
