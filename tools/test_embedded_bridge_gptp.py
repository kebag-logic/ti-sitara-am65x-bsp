#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The embedded bridge's gPTP relay interface: a stub on the flexPTP fork that no image takes.

Usage: python3 tools/test_embedded_bridge_gptp.py FLEXPTP_TREE NEWDIR

FLEXPTP_TREE is a clone of the fork that holds the pinned revision
(docs/developer/offline-tests.md). NEWDIR must not exist; the source trees and
the test binaries stay there.

1. The stub is a patch series of its own, in a directory under the package.
   Buildroot applies the patches directly in the package directory, and the
   package's recipe does not name that directory: no image takes the stub.
2. On the release source, the pinned revision with the package's patches, the
   stub adds the interface, the stub and its test. It changes no other file.
3. No file of the release names the stub, and the fork lists its sources by
   name: the library and the daemon cannot contain it.
4. The stub and its test compile as the fork builds its units, warnings as
   errors, and the test passes.
5. The test can fail: a stub that takes a port it was not given fails it.
"""
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'br2-external/package/flexptp-gptp'
STUB = PACKAGE / 'embedded-bridge'
ADDED = {'src/flexptp/gptp_relay.h', 'src/flexptp/gptp_relay.c', 'tests/linux/test_relay_stub.c'}
CFLAGS = ['-std=gnu11', '-O2', '-D_GNU_SOURCE=1', '-Wall', '-Wextra', '-Werror']
# The planted fault: the stub takes every port it could have, set or not.
FAULT = ('return port < sPorts;', 'return port < PTP_RELAY_MAX_PORTS;')

failures = []


def check(condition, message):
    print(('PASS ' if condition else 'FAIL ') + message)
    if not condition:
        failures.append(message)


def pinned_revision():
    for line in (PACKAGE / 'flexptp.pin').read_text().splitlines():
        if line.startswith('FLEXPTP_REV='):
            return line.split('=', 1)[1]
    raise SystemExit('no FLEXPTP_REV in flexptp.pin')


def export(tree, revision, dest):
    """The pinned revision's files, whatever the clone has checked out."""
    dest.mkdir()
    archive = subprocess.run(['git', '-C', str(tree), 'archive', revision],
                             check=True, capture_output=True).stdout
    subprocess.run(['tar', '-x', '-C', str(dest)], input=archive, check=True)


def apply_series(dest, patches):
    """Buildroot's way: every patch in name order, none may fail."""
    for patch in patches:
        subprocess.run(['patch', '-g0', '-p1', '-E', '--no-backup-if-mismatch', '-t', '-N',
                        '-s', '-d', str(dest), '-i', str(patch)], check=True)
        print('applied', patch.name)


def files(top):
    """Every file under top: its path and its hash."""
    out = {}
    for path in sorted(top.rglob('*')):
        if path.is_file():
            out[path.relative_to(top).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def build(tree, binary):
    """The stub and its unit test, with the flags of the fork's unit tests."""
    return subprocess.run(['cc', *CFLAGS, f'-I{tree}/src', f'-I{tree}/linux', f'-I{tree}/src/flexptp',
                           '-o', str(binary), f'{tree}/tests/linux/test_relay_stub.c',
                           f'{tree}/src/flexptp/gptp_relay.c'],
                          capture_output=True, text=True)


def verdict():
    print(f'embedded bridge gPTP stub: {"FAIL" if failures else "OK"} ({len(failures)} failures)')
    return 1 if failures else 0


def main():
    if len(sys.argv) != 3:
        print('Usage: python3 tools/test_embedded_bridge_gptp.py FLEXPTP_TREE NEWDIR', file=sys.stderr)
        return 2
    tree = Path(sys.argv[1])
    newdir = Path(sys.argv[2])
    if newdir.exists():
        print(f'NEWDIR exists: {newdir}', file=sys.stderr)
        return 2
    newdir.mkdir()

    release = newdir / 'release'
    export(tree, pinned_revision(), release)
    apply_series(release, sorted(PACKAGE.glob('*.patch')))
    patches = sorted(STUB.glob('*.patch'))
    check(len(patches) > 0, 'the stub is a patch series of its own')
    check(STUB.parent == PACKAGE and STUB.name not in (PACKAGE / 'flexptp-gptp.mk').read_text(),
          'it lies under the package directory, where Buildroot takes no patch, and the recipe does not name it')
    if not patches:
        return verdict()

    stub = newdir / 'stub'
    shutil.copytree(release, stub)
    apply_series(stub, patches)
    before, after = files(release), files(stub)
    check(all(after.get(path) == digest for path, digest in before.items()),
          'the stub changes no file of the release source')
    for path, digest in before.items():
        if after.get(path) != digest:
            print('  ' + path)
    extra = set(after) - set(before)
    check(extra == ADDED, 'it adds the interface, the stub and its test, nothing else')
    if extra != ADDED:
        for path in sorted(extra):
            print('  ' + path)

    leaked = [path for path in sorted(after)
              if path not in ADDED and b'gptp_relay' in (stub / path).read_bytes()]
    check(not leaked, 'no build file or source of the release names the stub')
    for path in leaked:
        print('  ' + path)
    check('GLOB' not in (stub / 'CMakeLists.txt').read_text()
          and 'GLOB' not in (stub / 'linux/CMakeLists.txt').read_text(),
          'the library and the daemon list their sources, so an added file is not built into them')

    result = build(stub, newdir / 'test_relay_stub')
    check(result.returncode == 0,
          'the stub and its test compile as the fork builds its units, warnings as errors')
    if result.returncode == 0:
        run = subprocess.run([str(newdir / 'test_relay_stub')], capture_output=True, text=True)
        print(run.stdout, end='')
        check(run.returncode == 0 and run.stdout.splitlines()[-1:] == ['PASS'],
              'the stub answers as its interface says')
    else:
        print(result.stderr)

    faulty = newdir / 'faulty'
    shutil.copytree(stub, faulty)
    source = faulty / 'src/flexptp/gptp_relay.c'
    text = source.read_text()
    check(text.count(FAULT[0]) == 1, 'the planted fault has its one place')
    source.write_text(text.replace(FAULT[0], FAULT[1]))
    result = build(faulty, newdir / 'test_relay_stub_faulty')
    run = None
    if result.returncode == 0:
        run = subprocess.run([str(newdir / 'test_relay_stub_faulty')], capture_output=True, text=True)
    check(result.returncode == 0 and run is not None and run.returncode != 0
          and '[FAIL]' in run.stdout, 'a stub that takes a port it was not given fails its test')

    return verdict()


if __name__ == '__main__':
    sys.exit(main())