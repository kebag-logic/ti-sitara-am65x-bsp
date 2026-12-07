#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Apply the real Ethernet patch series from each supported prior prefix."""
from pathlib import Path
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile

bsp = Path(__file__).resolve().parents[2]
kernel = Path(sys.argv[1])
series = sorted((bsp/'res/tdm8-pb2/ethcap-patches').glob('*.patch'))
numbers = [int(p.name[:4]) for p in series]
# 3.96.11's 0001-0017, then any later patches, each number once and in order; a gap is allowed (a build may carry
# a lane's patch without the ones numbered before it)
assert numbers[:17] == list(range(1, 18)) and numbers == sorted(set(numbers)), numbers
n = len(series)
files = sorted({line[6:] for p in series for line in p.read_text().splitlines() if line.startswith('+++ b/')})
root = Path(tempfile.mkdtemp(prefix='q8-patch-prefix-'))

def digest(tree):
    return {f: hashlib.sha256((tree/f).read_bytes()).hexdigest() for f in files}

def stage(prefix, name=None):
    tree = root/(name or str(prefix))
    tree.mkdir()
    (tree/'Makefile').touch()
    for f in files:
        (tree/f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(kernel/f, tree/f)
    for patch in reversed(series[prefix:]):
        with patch.open() as f:
            subprocess.run(['patch', '-p1', '-F0', '-R', '-f', '-s'], stdin=f, cwd=tree, check=True)
    return tree

def fits(tree, patches):
    scratch = root/'scratch-fits'
    if scratch.exists():
        shutil.rmtree(scratch)
    shutil.copytree(tree, scratch)
    for patch in patches:
        with patch.open() as f:
            if subprocess.run(['patch', '-p1', '-F0', '-f', '-s'], stdin=f, cwd=scratch,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
                return False
    return True

def read_lines(patch):
    """(file, line) for every line the patch reads (context or removed)."""
    target = None
    for line in patch.read_text().splitlines():
        if line.startswith('+++ b/'):
            target = line[6:]
        elif target and line[:1] in ('-', ' ') and len(line[1:].strip()) > 12 and not line.startswith('---'):
            yield target, line[1:]

expected = digest(kernel)
# the prefixes a released tree can carry: none, 0001-0013 to 0001-0017, then each later patch's
for prefix in (0, *range(13, n + 1)):
    tree = stage(prefix)
    for repeat in range(2):
        with (root/f'{prefix}-{repeat}.log').open('w') as log:
            subprocess.run(['sh', str(bsp/'res/tdm8-pb2/apply-ethcap-kernel.sh'), str(tree)],
                           stdout=log, stderr=subprocess.STDOUT, check=True)
        assert digest(tree) == expected, (prefix, repeat)
    # each patch written is logged against what it went onto (from no prefix: its file name)
    said = (root/f'{prefix}-0.log').read_text()
    for i in range(prefix, n):
        if prefix:
            line = f'patch: applied {series[i].name[:4]} after verifying the complete 0001-{series[i - 1].name[:4]} prefix'
        else:
            line = f'patch: applied {series[i].name}'
        assert line in said.splitlines(), (prefix, line, said)
    print(f'PASS prefix {prefix}: complete {n}-patch tree, idempotent, each patch logged against its prefix')

# Writing into the tree, from no prefix: a file that cannot be written is found before the first write, and a write
# that fails after others were made puts them back; either way every file is as it was and a retry applies the series.
apply = ['sh', str(bsp/'res/tdm8-pb2/apply-ethcap-kernel.sh')]
nuss = 'drivers/net/ethernet/ti/am65-cpsw-nuss.c'
written_first = [f for f in files if f < nuss]
assert written_first, 'no file is written before am65-cpsw-nuss.c'


def retry(tree, name):
    r = subprocess.run([*apply, str(tree)], capture_output=True, text=True)
    assert r.returncode == 0 and digest(tree) == expected, (name, r.stdout, r.stderr)


tree = stage(0, 'readonly')
before = digest(tree)
(tree/nuss).chmod(0o444)
r = subprocess.run([*apply, str(tree)], capture_output=True, text=True)
assert r.returncode != 0 and digest(tree) == before, (r.stdout, r.stderr)
assert f'{nuss} cannot be written or kept aside: nothing written' in r.stderr, r.stderr
(tree/nuss).chmod(0o644)
retry(tree, 'readonly')
print(f'PASS a read-only {nuss.rsplit("/", 1)[1]}: refused before the first write, every file as it was; retried, applied')

# a cp(1) that writes half of am65-cpsw-nuss.c and fails, after the files before it were written
cp = root/'cp-fails'
cp.write_text(f'''#!/bin/sh
for a; do d=$a; done
case "$d" in
*/{nuss}) head -c 1000 "$2" > "$d"; [ -z "${{MAKE_RO:-}}" ] || chmod 444 "${{d%/{nuss}}}/$MAKE_RO"; echo "cp: write error" >&2; exit 1 ;;
esac
exec cp "$@"
''')
cp.chmod(0o755)
tree = stage(0, 'write-fails')
before = digest(tree)
r = subprocess.run([*apply, str(tree)], capture_output=True, text=True, env={**os.environ, 'ETHCAP_CP': str(cp)})
assert r.returncode != 0 and digest(tree) == before, (r.stdout, r.stderr)
assert 'every file of' in r.stderr and 'back as it was (read back)' in r.stderr, r.stderr
retry(tree, 'write-fails')
print(f'PASS a write of {nuss.rsplit("/", 1)[1]} failing after {len(written_first)} files were written: '
      'all put back, every file as it was; retried, applied')

# the put-back itself refused: named, the originals kept
tree = stage(0, 'putback-fails')
work = root/'putback-tmp'
work.mkdir()
r = subprocess.run([*apply, str(tree)], capture_output=True, text=True,
                   env={**os.environ, 'ETHCAP_CP': str(cp), 'MAKE_RO': written_first[0], 'TMPDIR': str(work)})
assert r.returncode != 0 and f'NOT put back in {tree}: {written_first[0]}' in r.stderr, r.stderr
print(f'PASS a put-back refused ({written_first[0]} made read-only): named, exit 1')

# A bad active-port hunk must not leave the map-only half installed.
tree = root/'bad-tail'
shutil.copytree(root/'15', tree)
for patch in reversed(series[15:]):
    with patch.open() as f:
        subprocess.run(['patch', '-p1', '-F0', '-R', '-f', '-s'], stdin=f, cwd=tree, check=True)
p = tree/'drivers/net/ethernet/ti/am65-cpsw-ethtool.c'
p.write_text(p.read_text().replace('u32 ale_entries, i, j, pos, *reg = p;', 'u32 altered_signature;'))
before = digest(tree)
with (root/'bad-tail.log').open('w') as log:
    rc = subprocess.run(['sh', str(bsp/'res/tdm8-pb2/apply-ethcap-kernel.sh'), str(tree)],
                        stdout=log, stderr=subprocess.STDOUT).returncode
assert rc != 0 and digest(tree) == before
print('PASS mismatched 0017 refused without partial writes')

# A 3.96.11 tree (0001-0017) whose CPSW driver does not take the strict-bins patch gets none of the patches after
# 0017 written, the ones before it in the series (0022, 0023, the binding and the glue's) included. The changed line is
# one the strict-bins patch reads and no patch before it touches, so the tree still verifies as 0001-0017 and every
# patch up to the strict-bins one fits: the refusal is that patch's, and the log must name it.
strict = [i for i, p in enumerate(series) if p.name[5:] == 'am65-cpsw-tx-dma-strict-bins.patch']
assert len(strict) == 1, 'the strict-bins patch is not in the series once'
s = strict[0]
three = root/'17-pristine'
shutil.copytree(root/'17', three)
for patch in reversed(series[17:]):
    with patch.open() as f:
        subprocess.run(['patch', '-p1', '-F0', '-R', '-f', '-s'], stdin=f, cwd=three, check=True)
tree = None
for target, c in read_lines(series[s]):
    text = (three/target).read_text()
    if text.count(c) != 1:
        continue
    t = root/'bad-strict'
    if t.exists():
        shutil.rmtree(t)
    shutil.copytree(three, t)
    (t/target).write_text(text.replace(c, c + ' /* local */'))
    if fits(t, series[17:s]) and not fits(t, series[17:s + 1]):
        tree = t
        break
assert tree is not None, 'no line of the strict-bins patch is left untouched by every patch before it'
before = digest(tree)
with (root/'bad-strict.log').open('w') as log:
    rc = subprocess.run(['sh', str(bsp/'res/tdm8-pb2/apply-ethcap-kernel.sh'), str(tree)],
                        stdout=log, stderr=subprocess.STDOUT).returncode
said = (root/'bad-strict.log').read_text()
assert rc != 0 and digest(tree) == before, said
assert f'patch: {series[s].name} does not apply after the complete 0001-0017 prefix' in said, said
print(f'PASS mismatched {series[s].name[:4]} on a 0001-0017 tree refused by name, none of '
      f'{series[17].name[:4]}-{series[s - 1].name[:4]} written alone, no partial writes')

# A tree with every patch before the classifier rewrite whose cpsw_ale.c does not take it gets nothing written.
classifier = [i for i, p in enumerate(series) if p.name[5:] == 'am65-cpsw-ale-classifier-rewritten-in-place.patch']
assert len(classifier) == 1, 'the classifier rewrite is not in the series once'
tree = root/'bad-classifier'
shutil.copytree(root/str(classifier[0]), tree)
for patch in reversed(series[classifier[0]:]):
    with patch.open() as f:
        subprocess.run(['patch', '-p1', '-F0', '-R', '-f', '-s'], stdin=f, cwd=tree, check=True)
p = tree/'drivers/net/ethernet/ti/cpsw_ale.c'
# a line of the rewrite's hunks that no earlier patch's hunk holds, so the earlier ones still verify
line = '/* enables/disables the custom thread value for the specified policer index */'
assert p.read_text().count(line) == 1
p.write_text(p.read_text().replace(line, line[:-3] + ' (x) */'))
before = digest(tree)
with (root/'bad-classifier.log').open('w') as log:
    rc = subprocess.run(['sh', str(bsp/'res/tdm8-pb2/apply-ethcap-kernel.sh'), str(tree)],
                        stdout=log, stderr=subprocess.STDOUT).returncode
assert rc != 0 and digest(tree) == before
print(f'PASS mismatched {series[classifier[0]].name[:4]} refused, no partial writes; fixtures {root}')

# From every prefix a tree can carry before the TX NAPI ID patch (none, 0001-0013 to 0001-0017, then each later
# patch's), a tree whose TX NAPI line differs takes nothing: the whole rest is checked on a copy before any write, so
# the patches between the prefix and the TX NAPI ID patch are not written either, and the one that does not fit is
# named.
txnapi = [i for i, p in enumerate(series) if p.name[5:] == 'am65-cpsw-tx-napi-id.patch']
assert len(txnapi) == 1, 'the TX NAPI ID patch is not in the series once'
line = 'netif_napi_add_tx(common->dma_ndev, &tx_chn->napi_tx,'
for prefix in (0, *range(13, txnapi[0] + 1)):
    tree = root/f'bad-txnapi-{prefix}'
    shutil.copytree(root/str(prefix), tree)
    for patch in reversed(series[prefix:]):
        with patch.open() as f:
            subprocess.run(['patch', '-p1', '-F0', '-R', '-f', '-s'], stdin=f, cwd=tree, check=True)
    p = tree/'drivers/net/ethernet/ti/am65-cpsw-nuss.c'
    assert p.read_text().count(line) == 1, prefix
    p.write_text(p.read_text().replace(line, 'netif_napi_add_tx(common->dma_ndev, &tx_chn->napi_tx /* x */,'))
    before = digest(tree)
    log = root/f'bad-txnapi-{prefix}.log'
    with log.open('w') as out:
        rc = subprocess.run(['sh', str(bsp/'res/tdm8-pb2/apply-ethcap-kernel.sh'), str(tree)],
                            stdout=out, stderr=subprocess.STDOUT).returncode
    said = log.read_text()
    assert rc != 0 and digest(tree) == before, (prefix, said)
    assert 'does not apply after' in said and 'nothing written' in said, (prefix, said)
    named = said.split('patch: ', 1)[1].split(' ', 1)[0]
    assert named == series[txnapi[0]].name, (prefix, named)
    print(f'PASS prefix {prefix} with a TX NAPI line that differs: refused, every file as it was, {named} named')

# A pristine tree with a local change that only a late patch meets: every
# patch before it would fit, so a script that applied as it checked would have
# written them all before failing. Nothing may be written. The patch is the
# latest one that reads a line of the pristine tree no earlier patch touches
# (the last patches may read only lines earlier ones wrote).

# the prefix-0 tree now holds the whole series (the loop above applied it): back to pristine
pristine = root/'pristine'
shutil.copytree(root/'0', pristine)
for patch in reversed(series):
    with patch.open() as f:
        subprocess.run(['patch', '-p1', '-F0', '-R', '-f', '-s'], stdin=f, cwd=pristine, check=True)
tree = late = late_k = None
for k in range(n - 1, 12, -1):  # from the last patch back to 0014
    for target, c in read_lines(series[k]):
        text = (pristine/target).read_text()
        if text.count(c) != 1:
            continue
        t = root/'bad-late'
        if t.exists():
            shutil.rmtree(t)
        shutil.copytree(pristine, t)
        (t/target).write_text(text.replace(c, c + ' /* local */'))
        if fits(t, series[:k]) and not fits(t, series[:k + 1]):
            tree, late, late_k = t, series[k], k
            break
    if tree:
        break
assert tree is not None, 'no patch from 0014 on reads a pristine line no earlier patch touches'
assert late_k >= n - 5, f'the latest such patch is {late.name[:4]}, far from the end of the series'
before = digest(tree)
with (root/'bad-late.log').open('w') as log:
    rc = subprocess.run(['sh', str(bsp/'res/tdm8-pb2/apply-ethcap-kernel.sh'), str(tree)],
                        stdout=log, stderr=subprocess.STDOUT).returncode
assert rc != 0 and digest(tree) == before, 'a late mismatch on a pristine tree left patches applied'
print(f'PASS a pristine tree whose change only {late.name[:4]} meets, patch {late_k + 1} of {n} '
      '(every patch before it fits): refused, every file as it was')
print(f'fixtures {root}')
