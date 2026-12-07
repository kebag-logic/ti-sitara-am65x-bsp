#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run the kernel's ALE classifier writers against a model of the AM62x registers (test-ale-classifier.c).

Usage: test-ale-classifier.py PATCHED_KERNEL [NEW_OUTPUT_DIRECTORY]

Cuts the policer register #defines, the ale_fields enum and every function of cpsw_ale.c from
cpsw_ale_policer_read_idx() to cpsw_ale_policer_set_thread() out of the tree, unchanged, then builds and runs the
model around them: each of the board's steering rules must keep its RX flow while am65_cpsw_steer_sync() writes the
rules again (ethcap 0022).
"""
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ti = Path(sys.argv[1])/'drivers/net/ethernet/ti'
out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(tempfile.mkdtemp(prefix='ale-classifier-'))
out.mkdir(parents=True, exist_ok=True)
c = (ti/'cpsw_ale.c').read_text()
h = (ti/'cpsw_ale.h').read_text()

defs = []
for name in ('ALE_POLICER_PORT_OUI', 'ALE_POLICER_TBL_CTL', 'ALE_POLICER_TBL_WRITE_ENABLE',
             'ALE_POLICER_TBL_INDEX_MASK'):
    m = re.search(rf'^#define {name}\s+(.+)$', c, re.M)
    assert m, f'{name} not found in cpsw_ale.c'
    defs.append(f'#define {name} {m.group(1).strip()}')
m = re.search(r'^#define CPSW_ALE_POLICER_ENTRY_WORDS\s+(.+)$', h, re.M)
assert m, 'CPSW_ALE_POLICER_ENTRY_WORDS not found in cpsw_ale.h'
defs.append(f'#define CPSW_ALE_POLICER_ENTRY_WORDS {m.group(1).strip()}')
enum = re.search(r'^enum ale_fields \{.*?^\};', h, re.M | re.S)
assert enum, 'enum ale_fields not found in cpsw_ale.h'
start = re.search(r'^static void cpsw_ale_policer_read_idx\(', c, re.M)
end = re.search(r'^EXPORT_SYMBOL_GPL\(cpsw_ale_policer_set_thread\);', c, re.M)
assert start and end and start.start() < end.start(), \
    'cpsw_ale_policer_read_idx() .. cpsw_ale_policer_set_thread() not found in order'

(out/'extracted.h').write_text(f'/* cut from {ti}/cpsw_ale.c and cpsw_ale.h */\n' + '\n'.join(defs) + '\n\n' +
                               enum.group(0) + '\n\n' + c[start.start():end.start()])
subprocess.run(['cc', '-std=gnu11', '-O1', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function',
                '-Wno-unused-parameter', '-I', str(out), '-o', str(out/'test-ale-classifier'),
                str(Path(__file__).with_suffix('.c'))], check=True)
subprocess.run([str(out/'test-ale-classifier')], check=True)
