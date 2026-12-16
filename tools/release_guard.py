#!/usr/bin/env python3
"""The checks tools/release.sh runs (docs/build/reproducible-build.md#what-make-release-guarantees).

  env                     nothing in the environment but the release's inputs and its fixed PATH, LANG and
                          CCACHE_DISABLE: make release starts tools/release.sh under env -i.
  pristine BR_SRC ROOT    before anything is built: the BSP checkout, the Buildroot checkout at buildroot.pin and
                          linux/ (empty, or a clone at linux.pin) hold nothing git does not track, ignored files
                          included, and hide nothing from git status: no sparse checkout, no index entry marked
                          skip-worktree or assume-unchanged; ROOT, where the output folder is made, lies outside
                          them. Prints the state of each checkout as JSON, for the receipt.
  kernel                  after the kernel step: linux/ is at linux.pin.
  tools BR_OUT            before the bundle: each Buildroot tool packaging runs is the one found first, in
                          BR_OUT/host/bin, and is a file of BR_OUT's once its links are followed.

Any failure stops the release.
"""
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
# tools/release.sh sets these; a test holds the two files to the same values.
PATH = '/usr/local/bin:/usr/bin:/bin:/usr/local/sbin:/usr/sbin:/sbin'
FIXED = {'PATH': PATH, 'LANG': 'C', 'CCACHE_DISABLE': '1'}
# The release's inputs (the Makefile passes these on, when set), and what bash adds.
INPUTS = ('LOADERS', 'SK_LOADERS', 'RAUC_KEY', 'BR_SRC', 'BR2_DL_DIR', 'BR_JOBS', 'KL_RELEASE_ROOT', 'TZ',
          'HOME', 'BUILD_CONTAINER')
SHELL = ('PWD', 'OLDPWD', 'SHLVL', '_')
# Ignored files a checkout may hold: Python's byte code, and Buildroot's download cache (each archive the release
# downloads has a .hash file: tools/test_package_hashes.py).
ALLOWED = {'bsp': ('__pycache__',), 'buildroot': ('__pycache__', 'dl')}
# The Buildroot tools the bundle, the boot folder and the cards run.
PACKAGING_TOOLS = ('rauc', 'mksquashfs', 'unsquashfs', 'mkimage', 'dtc', 'genimage')


class Refused(Exception):
    pass


def pin(name, key):
    for line in (ROOT / name).read_text().splitlines():
        if line.startswith(f'{key}='):
            return line.split('=', 1)[1]
    raise Refused(f'{name} has no {key}')


def git(folder, *args):
    run = subprocess.run(['git', '-C', str(folder), *args], capture_output=True, text=True)
    if run.returncode:
        raise Refused(f'git {" ".join(args)} in {folder}: {run.stderr.strip()}')
    return run.stdout


def env():
    problems = [f'{k}={os.environ.get(k)!r}, not {v!r}' for k, v in FIXED.items() if os.environ.get(k) != v]
    extra = set(os.environ) - set(FIXED) - set(INPUTS) - set(SHELL)
    # Python itself sets LC_CTYPE under LANG=C (PEP 538), in its own environment only
    if os.environ.get('LC_CTYPE') in ('C.UTF-8', 'C.utf8', 'UTF-8'):
        extra.discard('LC_CTYPE')
    extra = sorted(extra)
    if extra:
        problems.append('not a release input: ' + ' '.join(extra))
    jobs = os.environ.get('BR_JOBS')
    if jobs is not None and not (jobs.isdigit() and int(jobs) > 0):
        problems.append(f'BR_JOBS={jobs!r} is not a number of jobs')
    if problems:
        raise Refused('the environment: ' + '; '.join(problems) + ' (run make release, not tools/release.sh)')


def is_top(folder):
    run = subprocess.run(['git', '-C', str(folder), 'rev-parse', '--show-toplevel'], capture_output=True, text=True)
    return run.returncode == 0 and Path(run.stdout.strip()) == folder


def status(name, folder):
    """git status of everything, ignored files included, less what ALLOWED lets a checkout hold."""
    lines = git(folder, 'status', '--porcelain', '--ignored', '--untracked-files=all',
                '--ignore-submodules=all').splitlines()
    allowed = ALLOWED.get(name, ())
    kept = [line for line in lines
            if not (line.startswith('!! ') and set(Path(line[3:]).parts) & set(allowed))]
    if kept:
        shown = ', '.join(kept[:5]) + (f' and {len(kept) - 5} more' if len(kept) > 5 else '')
        raise Refused(f'{folder} is not a clean checkout ({shown}): make release builds from clean clones')
    return lines


def index(folder):
    """What git status leaves out: a sparse checkout, and index entries marked skip-worktree (ls-files -v tag S, which
    a sparse checkout also sets) or assume-unchanged (a lowercase tag). Refused when there is any; else recorded."""
    sparse = subprocess.run(['git', '-C', str(folder), 'config', '--bool', '--get', 'core.sparseCheckout'],
                            capture_output=True, text=True).stdout.strip()
    sparse_file = Path(git(folder, 'rev-parse', '--git-path', 'info/sparse-checkout').strip())
    sparse_file = sparse_file if sparse_file.is_absolute() else folder / sparse_file
    entries = [e for e in git(folder, 'ls-files', '-v', '-z').split('\0') if e]
    hidden = [e for e in entries if not e.startswith('H ')]
    problems = ([f'core.sparseCheckout={sparse}'] if sparse == 'true' else []) + \
        ([f'{sparse_file} exists'] if sparse_file.exists() else []) + hidden[:5] + \
        ([f'and {len(hidden) - 5} more'] if len(hidden) > 5 else [])
    if problems:
        raise Refused(f'{folder} hides tracked files from git status ({", ".join(problems)}): '
                      'make release builds from complete clones')
    return {'entries': len(entries), 'skip_worktree_or_assume_unchanged': [], 'sparse_checkout': False}


def pristine(br_src, release_root):
    bsp, br_src = ROOT, Path(br_src).resolve()
    release_root = Path(os.path.abspath(release_root)).resolve()
    for name, folder in (('the BSP checkout', bsp), ('BR_SRC', br_src)):
        if release_root == folder or folder in release_root.parents:
            raise Refused(f'KL_RELEASE_ROOT {release_root} is inside {name} {folder}')
    state = {'bsp': {'path': str(bsp), 'head': git(bsp, 'rev-parse', 'HEAD').strip(),
                     'status': status('bsp', bsp), 'index': index(bsp)}}
    if not is_top(br_src):
        raise Refused(f'BR_SRC {br_src} is not the top of a git checkout')
    head, want = git(br_src, 'rev-parse', 'HEAD').strip(), pin('buildroot.pin', 'BUILDROOT_REV')
    if head != want:
        raise Refused(f'BR_SRC {br_src} is at {head}, not at buildroot.pin {want}')
    state['buildroot'] = {'path': str(br_src), 'head': head, 'status': status('buildroot', br_src),
                          'index': index(br_src)}
    linux = bsp / 'linux'
    if not linux.exists() or not any(linux.iterdir()):
        state['kernel'] = {'path': str(linux), 'head': None, 'status': [],
                           'note': 'empty: the kernel step clones linux.pin'}
    elif is_top(linux):
        kernel(linux)
        state['kernel'] = {'path': str(linux), 'head': git(linux, 'rev-parse', 'HEAD').strip(),
                           'status': status('kernel', linux), 'index': index(linux)}
    else:
        raise Refused(f'{linux} is neither empty nor a git clone')
    return state


def kernel(linux=None):
    linux = linux or ROOT / 'linux'
    head, want = git(linux, 'rev-parse', 'HEAD').strip(), pin('linux.pin', 'KERNEL_REV')
    if head != want:
        raise Refused(f'{linux} is at {head}, not at linux.pin {want}')


def tools(br_out):
    out = Path(br_out).resolve()
    bindir = out / 'host' / 'bin'
    problems = []
    for name in PACKAGING_TOOLS:
        found = shutil.which(name, path=f'{bindir}:{PATH}')
        if not found or Path(found).parent != bindir:
            problems.append(f'{name} ({found or "not found"})')
        elif out not in Path(found).resolve().parents:
            problems.append(f'{name} ({found} -> {Path(found).resolve()})')
    if problems:
        raise Refused(f'packaging takes its Buildroot tools from {bindir} only; not there: ' + ', '.join(problems))


def main(argv):
    commands = {'env': (env, 0), 'pristine': (pristine, 2), 'kernel': (kernel, 0), 'tools': (tools, 1)}
    if len(argv) < 2 or argv[1] not in commands or len(argv) - 2 != commands[argv[1]][1]:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        result = commands[argv[1]][0](*argv[2:])
    except Refused as e:
        print(f'make release: {e}', file=sys.stderr)
        return 1
    if result is not None:
        print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
