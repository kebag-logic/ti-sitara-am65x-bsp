#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""A signal while apply-ethcap-kernel.sh writes into a kernel tree.

The tree's own apply-ethcap-kernel.sh, copied beside a series of its own (two
patches over five files of a stand-in kernel tree, one file new, written in
order: arch/arm64/Kconfig, am65-cpsw-ethtool.c, the new am65-cpsw-new.c,
am65-cpsw-nuss.c, net/core/netdev-genl.c), so no kernel tree is needed.
SIGTERM and SIGINT are sent to the script by the cp(1) it writes with
(ETHCAP_CP), at each of the five writes:

- after the write is done, or with the write cut short and failing: every
  file of the tree as it was (its sha256, a file the series makes gone, no
  file removed that was there), exit 1, "back as it was (read back)" said,
  the scratch directory gone; then a run without the signal applies it all;
- with the copies kept aside removed first (what round 3's trap did on a
  signal): no file that was there is removed; each written one is named
  "NOT put back", nothing claims "back as it was", the scratch directory is
  kept, exit 1;
- in the final check after the last write (patch(1) sends it): put back, as
  above;
- before the first write (patch(1) sends it while the series is applied to
  the scratch copy): nothing written, said so.

The script starts with SIGINT and SIGTERM at their default: a shell started
in the background (selftest.sh run with &) ignores SIGINT, and sh cannot trap
a signal ignored when it started. The fixtures are removed on a pass.
"""
from pathlib import Path
import difflib
import hashlib
import os
import shutil
import signal
import subprocess
import sys
import tempfile

bsp = Path(__file__).resolve().parents[2]
script = bsp/'res/tdm8-pb2/apply-ethcap-kernel.sh'
root = Path(tempfile.mkdtemp(prefix='ethcap-signal-'))
kit = root/'kit'
(kit/'ethcap-patches').mkdir(parents=True)
shutil.copyfile(script, kit/'apply-ethcap-kernel.sh')
apply = ['sh', str(kit/'apply-ethcap-kernel.sh')]

ti = 'drivers/net/ethernet/ti/'
orig = {
    'Makefile': 'VERSION = 7\n',
    'arch/arm64/Kconfig': ''.join(f'config ARM64_{i}\n\tbool\n' for i in range(12)),
    ti + 'am65-cpsw-ethtool.c': ''.join(f'static int ethtool_{i}(void) {{ return {i}; }}\n' for i in range(12)),
    ti + 'am65-cpsw-nuss.c': ''.join(f'static int nuss_{i}(void) {{ return {i}; }}\n' for i in range(12)),
    ti + 'other.c': 'int other;\n',
    'net/core/netdev-genl.c': ''.join(f'static int genl_{i}(void) {{ return {i}; }}\n' for i in range(12)),
}


def changed(text, tag):
    lines = text.splitlines(keepends=True)
    lines[5] = lines[5].rstrip('\n') + f' /* {tag} */\n'
    return ''.join(lines)


def diff(path, a, b):
    old = '/dev/null' if a is None else 'a/' + path
    return ''.join(difflib.unified_diff((a or '').splitlines(keepends=True), b.splitlines(keepends=True), old, 'b/' + path))


new_file = ti + 'am65-cpsw-new.c'
step1 = {'arch/arm64/Kconfig': changed(orig['arch/arm64/Kconfig'], '0001'),
         ti + 'am65-cpsw-ethtool.c': changed(orig[ti + 'am65-cpsw-ethtool.c'], '0001')}
step2 = {ti + 'am65-cpsw-nuss.c': changed(orig[ti + 'am65-cpsw-nuss.c'], '0002'),
         'net/core/netdev-genl.c': changed(orig['net/core/netdev-genl.c'], '0002'),
         new_file: 'int am65_cpsw_new;\n'}
(kit/'ethcap-patches/0001-first.patch').write_text(
    'Subject: first\n---\n' + ''.join(diff(p, orig[p], t) for p, t in step1.items()))
(kit/'ethcap-patches/0002-second.patch').write_text(
    'Subject: second\n---\n' + ''.join(diff(p, orig.get(p), t) for p, t in step2.items()))
written_order = sorted([*step1, *step2])
assert written_order[2] == new_file, written_order
existing = [f for f in written_order if f != new_file]


def stage(name):
    tree = root/name
    for p, t in orig.items():
        (tree/p).parent.mkdir(parents=True, exist_ok=True)
        (tree/p).write_text(t)
    return tree


def digest(tree):
    return {str(p.relative_to(tree)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(tree.rglob('*')) if p.is_file()}


# the series applied, without a signal: the tree a retry must end with
ref = stage('reference')
r = subprocess.run([*apply, str(ref)], capture_output=True, text=True)
assert r.returncode == 0, (r.stdout, r.stderr)
applied = digest(ref)
assert applied[new_file] and len(applied) == len(orig) + 1, applied

bin = root/'bin'       # patch(1), first in PATH
bin.mkdir()
cpdir = root/'cp'      # cp(1) for the writes alone (ETHCAP_CP), not in PATH
cpdir.mkdir()
# cp(1), as ETHCAP_CP: at write AT (1-5) MODE copied (the write done), failed (cut short, exit 1) or nobackup
# (done, the copies kept aside removed first), then SIG to the script; "written" after the last write
(cpdir/'cp').write_text('''#!/bin/sh
n=$(($(cat "$COUNT") + 1)); echo "$n" > "$COUNT"
[ "$n" -lt 5 ] || : > "$FLAGS/written"
[ "$n" = "${AT:-0}" ] || exec cp "$@"
grep -q apply-ethcap-kernel.sh "/proc/$PPID/cmdline" || { echo "cp stand-in: $PPID is not the script" >&2; exit 99; }
for d; do :; done
case "$MODE" in
copied) cp "$@" || exit 1 ;;
failed) head -c 10 "$2" > "$d" ;;
nobackup) rm -rf "$TMPDIR"/*/b; cp "$@" || exit 1 ;;
esac
kill -s "$SIG" "$PPID"
[ "$MODE" != failed ] || { echo "cp: write error" >&2; exit 1; }
''')
# patch(1): with WHEN=verify, the signal at the first reverse application after the last write (the final check);
# with WHEN=scratch, at the first forward application (the series on the scratch copy)
(bin/'patch').write_text('''#!/bin/sh
real=$(cat "$FLAGS/patch")
send=
case "${WHEN:-} $*" in
"verify "*-R*) [ -e "$FLAGS/written" ] && [ ! -e "$FLAGS/sent" ] && send=1 ;;
scratch*-R*) ;;
"scratch "*) [ ! -e "$FLAGS/sent" ] && send=1 ;;
esac
if [ -n "$send" ]; then
	: > "$FLAGS/sent"
	grep -q apply-ethcap-kernel.sh "/proc/$PPID/cmdline" || { echo "patch stand-in: $PPID is not the script" >&2; exit 99; }
	kill -s "$SIG" "$PPID"
fi
exec "$real" "$@"
''')
for f in (*bin.iterdir(), *cpdir.iterdir()):
    f.chmod(0o755)
real_patch = shutil.which('patch')
assert real_patch, 'no patch(1)'


def default_signals():
    for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(s, signal.SIG_DFL)


def run(name, sig, **env):
    tree = stage(name)
    before = digest(tree)
    flags = root/f'{name}.flags'
    flags.mkdir()
    (flags/'patch').write_text(real_patch)
    count = root/f'{name}.count'
    count.write_text('0')
    tmp = root/f'{name}.tmp'
    tmp.mkdir()
    e = {**os.environ, 'PATH': f'{bin}:{os.environ["PATH"]}', 'ETHCAP_CP': str(cpdir/'cp'), 'COUNT': str(count),
         'FLAGS': str(flags), 'TMPDIR': str(tmp), 'SIG': sig, **env}
    r = subprocess.run([*apply, str(tree)], capture_output=True, text=True, env=e, preexec_fn=default_signals)
    return tree, before, r, tmp


def retry(tree, name):
    r = subprocess.run([*apply, str(tree)], capture_output=True, text=True)
    assert r.returncode == 0 and digest(tree) == applied, (name, r.stdout, r.stderr)


fails = 0


def check(cond, what, r):
    global fails
    if cond:
        print(f'PASS {what}')
    else:
        fails += 1
        print(f'FAIL {what}\n  exit {r.returncode}\n  ' + r.stderr.replace('\n', '\n  '))


for sig in ('TERM', 'INT'):
    for at in range(1, 6):
        for mode in ('copied', 'failed'):
            name = f'{sig}-{at}-{mode}'
            tree, before, r, tmp = run(name, sig, AT=str(at), MODE=mode)
            whole = digest(tree) == before
            said = 'back as it was (read back)' in r.stderr and 'NOT put back' not in r.stderr
            clean = not any(tmp.iterdir())
            check(r.returncode == 1 and whole and said and clean,
                  f'SIG{sig} at write {at} ({written_order[at - 1].rsplit("/", 1)[-1]}, {mode}): every file as it '
                  'was, said so, the scratch directory gone', r)
            if r.returncode == 1 and whole:
                retry(tree, name)
    # the copies kept aside gone before the signal: nothing that was there is removed, nothing claimed
    name = f'{sig}-nobackup'
    tree, before, r, tmp = run(name, sig, AT='3', MODE='nobackup')
    now = digest(tree)
    kept = all(f in now for f in before)
    named = [f for f in existing if written_order.index(f) < 3]
    said = (f'NOT put back in {tree}: ' + ' '.join(named)) in r.stderr and 'back as it was' not in r.stderr
    check(r.returncode == 1 and kept and new_file not in now and said and any(tmp.iterdir()),
          f'SIG{sig} at write 3 with the copies kept aside removed: no file that was there removed, '
          f'{len(named)} named NOT put back, no "back as it was", the scratch directory kept', r)
    for when in ('verify', 'scratch'):
        name = f'{sig}-{when}'
        tree, before, r, tmp = run(name, sig, WHEN=when)
        whole = digest(tree) == before
        if when == 'verify':
            said = 'while writing' in r.stderr and 'back as it was (read back)' in r.stderr
            what = 'in the final check after the last write: every file as it was, said so'
        else:
            said = 'before writing' in r.stderr and 'nothing written' in r.stderr
            what = 'while the series is applied to the scratch copy: nothing written, said so'
        check(r.returncode == 1 and whole and said and not any(tmp.iterdir()), f'SIG{sig} {what}', r)
        if r.returncode == 1 and whole:
            retry(tree, name)

if fails:
    print(f'FAIL test-ethcap-signal: {fails} failed; fixtures kept in {root}')
    sys.exit(1)
shutil.rmtree(root)
print('PASS test-ethcap-signal: 0 failed')
