#!/usr/bin/env python3
"""Read the release version, stamp an assembled target, or check a branch."""
import argparse
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]
# MAJOR.MINOR.PATCH, optionally a release candidate -rcN (4.0.2-rc0 comes before 4.0.2, after 4.0.1)
SEMVER = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-rc(0|[1-9][0-9]*))?\n?\Z")


def key(value):
    """Order versions: by MAJOR.MINOR.PATCH, a release candidate before its release."""
    m = SEMVER.fullmatch(value)
    return (int(m[1]), int(m[2]), int(m[3]), float('inf') if m[4] is None else int(m[4]))


def version(root=ROOT):
    value = (root / "VERSION").read_text()
    if not SEMVER.fullmatch(value):
        raise ValueError("VERSION must contain MAJOR.MINOR.PATCH[-rcN] without leading zeros")
    major, minor, patch = key(value)[:3]
    # From 4.0.0 the USB bcdDevice packs MAJOR, MINOR and PATCH as 0xAMPP (usb-bcd-device, docs/versioning.md)
    if major >= 4 and (major > 9 or minor > 9 or patch > 99):
        raise ValueError("From 4.0.0 VERSION must fit bcdDevice 0xAMPP: MAJOR <= 9, MINOR <= 9, PATCH <= 99")
    return value.strip()


def git(*args, root=ROOT):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def epoch(root=ROOT):
    """The commit's date in seconds, every reproducible build's date; None without git metadata."""
    try:
        result = subprocess.run(["git", "-C", str(root), "log", "-1", "--format=%ct"],
                                capture_output=True, text=True)
    except OSError:
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def build_id(root=ROOT):
    return version(root) + "+" + git("rev-parse", "--short=12", "HEAD", root=root)


def stamp(target, root=ROOT):
    etc = target / "etc"
    etc.mkdir(parents=True, exist_ok=True)
    (etc / "bsp-version").write_text(version(root) + "\n")
    path = etc / "os-release"
    lines = path.read_text().splitlines() if path.exists() else []
    lines = [line for line in lines if not re.match(r"(?:VERSION|VERSION_ID|BUILD_ID)=", line)]
    lines += [f'VERSION_ID="{version(root)}"', f'VERSION="{build_id(root)}"', f'BUILD_ID="{build_id(root)}"']
    path.write_text("\n".join(lines) + "\n")


def check(base, root=ROOT, target=None, manifest=None, artifact=None):
    current = version(root)
    # The first versioned release may have an unversioned public base.
    exists = subprocess.run(["git", "-C", str(root), "cat-file", "-e", f"{base}:VERSION"],
                            capture_output=True).returncode == 0
    changed = git("diff", "--name-only", base, root=root).splitlines()
    if exists:
        old = git("show", f"{base}:VERSION", root=root)
        if not SEMVER.fullmatch(old):
            raise ValueError("Base VERSION is invalid")
        if any(not name.startswith("docs/") for name in changed):
            if key(current) <= key(old):
                raise ValueError("Changes outside docs/ require VERSION above the base")
    if target:
        if (target / "etc/bsp-version").read_text().strip() != current:
            raise ValueError("Installed version disagrees with VERSION")
        fields = dict(line.split('=', 1) for line in (target / 'etc/os-release').read_text().splitlines()
                      if '=' in line and not line.startswith('#'))
        if fields.get('VERSION_ID', '').strip('"') != current:
            raise ValueError("os-release disagrees with VERSION")
        if fields.get('BUILD_ID', '').strip('"') != build_id(root):
            raise ValueError("Build identity disagrees with source")
        if fields.get('VERSION', '').strip('"') != build_id(root):
            raise ValueError("Display version disagrees with source")
    if manifest:
        import configparser
        config = configparser.ConfigParser()
        config.read(manifest)
        if config['update']['version'] != build_id(root):
            raise ValueError("Bundle manifest disagrees with VERSION")
    # one bundle for both boards; a factory card per board (the SK-AM62B-P1's: build-tdm8-uac2-sk.sh sdcard)
    names = [f'bosphorus-{current}.raucb']
    for board in ('', 'sk-am62b-p1-'):
        names += [f'sdcard-{board}{current}.img', f'sdcard-{board}{current}.img.xz']
    if artifact and artifact.name not in names:
        raise ValueError("Artifact filename disagrees with VERSION")
    consumers = {
        'build-tdm8-uac2-pb2.sh': ['tools/version.py" version', 'tools/version.py" build-id'],
        'build-tdm8-uac2-sk.sh': ['tools/version.py" version', 'tools/version.py" build-id'],
        'br2-external/board/bb-pocketbeagle2/post-build.sh': ['tools/version.py" stamp'],
        'res/sdcard/build-sdcard.py': ['"VERSION").read_text()'],
        # the AEM ENTITY's firmware_version (IEEE 1722.1-2021 7.2.1)
        'milan-linux/scripts/milan-bridge.sh': ['/etc/bsp-version'],
    }
    for name, required in consumers.items():
        path = root / name
        if path.exists() and any(token not in path.read_text() for token in required):
            raise ValueError(f"Version consumer bypasses VERSION: {name}")
    for path in (root / 'docs').rglob('*.md'):
        # Current-release declarations must reference VERSION, never a mirrored number.
        if re.search(r'(?im)^Current version:\s*\d', path.read_text()):
            raise ValueError(f"Mirrored current version: {path}")
    return current


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['version', 'build-id', 'epoch', 'stamp', 'check'])
    parser.add_argument('--base', default='origin/main')
    parser.add_argument('--target', type=Path)
    parser.add_argument('--manifest', type=Path)
    parser.add_argument('--artifact', type=Path)
    args = parser.parse_args()
    if args.action == 'version':
        print(version())
    elif args.action == 'build-id':
        print(build_id())
    elif args.action == 'epoch':
        value = epoch()
        if value is None:
            raise SystemExit(1)
        print(value)
    elif args.action == 'stamp':
        if not args.target:
            parser.error('stamp requires --target')
        stamp(args.target)
    else:
        print('Version check:', check(args.base, target=args.target, manifest=args.manifest, artifact=args.artifact))


if __name__ == '__main__':
    main()
