#!/usr/bin/env python3
"""The output-folder checks of make release (docs/build/reproducible-build.md).

  claim BR_OUT BR_SRC  before the kernel: BR_OUT is created if absent, lies outside BR_SRC, is empty, and is
                       this release's alone (an atomic mkdir of BR_OUT/.kl-release).
  vars BR_SRC BR_OUT   after the defconfig, before any package builds, in the environment the build gets: the
                       values Buildroot builds with (make printvars) have no ccache, no package built from a
                       local source override, and the configuration in BR_OUT. Saved in BR_OUT/kl-release-vars.txt.
  built BR_OUT         after the root file system, before the bundle: what the build did agrees.

Any failure, including a folder that cannot be listed or read, stops the release.
"""
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT
import os
from pathlib import Path
import re
import subprocess
import sys

CLAIM = '.kl-release'
VARS_FILE = 'kl-release-vars.txt'
# CCACHE is set only when Buildroot uses ccache, whatever set BR2_CCACHE. <PKG>_VERSION is "custom" for a
# package built from <PKG>_OVERRIDE_SRCDIR (environment, command line or the override file, local.mk);
# printvars leaves out variables that come from the environment, these two never do.
PRINTVARS = 'BR2_CCACHE CCACHE CONFIG_DIR PACKAGE_OVERRIDE_FILE %_VERSION'
NAME = re.compile(r'^([A-Za-z0-9_]+)=(.*)$')


class Refused(Exception):
    pass


def claim(out, src):
    out, src = Path(os.path.abspath(out)), Path(src).resolve()

    def outside(path):
        if path == src or src in path.parents:
            raise Refused(f'{path} is inside BR_SRC: Buildroot would take its configuration and local.mk from {src}')
    outside(out.resolve())  # before it is created
    try:
        out.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise Refused(f'{out} cannot be created: {e.strerror}')
    out = out.resolve()
    outside(out)
    try:
        (out / CLAIM).mkdir()
    except FileExistsError:
        raise Refused(f'{out} is in use by another make release')
    except OSError as e:
        raise Refused(f'{out} cannot be claimed: {e.strerror}')
    try:
        entries = os.listdir(out)
    except OSError as e:
        (out / CLAIM).rmdir()
        raise Refused(f'{out} cannot be listed: {e.strerror}')
    if entries != [CLAIM]:
        (out / CLAIM).rmdir()
        raise Refused(f'{out} is not empty: give a new BR_OUT')


def parse(text):
    found = {}
    for line in text.splitlines():
        m = NAME.match(line)
        if m:
            found[m.group(1)] = m.group(2)
    return found


def check_vars(found, out):
    out = Path(out).resolve()
    problems = []
    if found.get('CONFIG_DIR') != str(out):
        problems.append(f'Buildroot reads its configuration from {found.get("CONFIG_DIR", "(not reported)")}, not {out}')
    if found.get('BR2_CCACHE') == 'y' or found.get('CCACHE'):
        problems.append('Buildroot would build with ccache')
    custom = sorted(k[:-len('_VERSION')] for k, v in found.items() if k.endswith('_VERSION') and v == 'custom')
    if custom:
        problems.append('built from a local source override (<PKG>_OVERRIDE_SRCDIR): ' + ' '.join(custom))
    override = found.get('PACKAGE_OVERRIDE_FILE', '')
    if override and os.path.lexists(override):
        problems.append(f'the package override file {override} exists')
    if problems:
        raise Refused('; '.join(problems))


def vars_(src, out):
    run = subprocess.run(['make', '-s', '--no-print-directory', '-C', src, f'O={out}', 'printvars',
                          f'VARS={PRINTVARS}'], capture_output=True, text=True)
    if run.returncode:
        raise Refused(f'make printvars failed ({run.returncode}): {run.stderr.strip()[-400:]}')
    (Path(out) / VARS_FILE).write_text(run.stdout)
    check_vars(parse(run.stdout), out)


def built(out):
    out = Path(out)
    try:
        config = (out / '.config').read_text().splitlines()
        os.stat(out / VARS_FILE)
        names = os.listdir(out / 'build')
    except OSError as e:
        raise Refused(f'{e.filename} cannot be read: {e.strerror}')
    problems = []
    if '# BR2_CCACHE is not set' not in config or 'BR2_CCACHE=y' in config:
        problems.append('the configuration does not say "# BR2_CCACHE is not set"')
    ccache = [n for n in names if n == 'host-ccache' or n.startswith('host-ccache-')]
    if ccache or os.path.lexists(out / 'per-package' / 'host-ccache'):
        problems.append('host-ccache was built')
    custom = sorted(n for n in names if n.endswith('-custom'))
    if custom:
        problems.append('built from a local source override: ' + ' '.join(custom))
    if problems:
        raise Refused('; '.join(problems))


def main(argv):
    commands = {'claim': (claim, 2), 'vars': (vars_, 2), 'built': (built, 1)}
    if len(argv) < 2 or argv[1] not in commands or len(argv) - 2 != commands[argv[1]][1]:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        commands[argv[1]][0](*argv[2:])
    except Refused as e:
        print(f'make release: {e}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
