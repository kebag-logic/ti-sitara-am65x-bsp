#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""A receive the DMA channel teardown cut short, through the CPSW driver's own receive code (test-cpsw-rx-cut.c).

Usage: test-cpsw-rx-cut.py PATCHED_KERNEL [--expect-fail]

Cuts the buffer types, both receive polls, both descriptor pushes and the descriptor cleanup out of the tree, unchanged,
and runs them on a model of the DMA rings that accounts for every buffer. Such a descriptor comes back with a rewritten
header that has no protocol words (0x600000b0 in a board's panic), and its buffer must still go back to the owner it was
posted with, on a page-pool flow and on an AF_XDP zero-copy flow (ethcap 0044).

--expect-fail: the tree is one without ethcap 0044; pass when every case with such a descriptor fails (a mutation
control), and the whole frames still pass.
"""
from pathlib import Path
import re
import subprocess
import sys
import tempfile

kernel = Path(sys.argv[1]).resolve()
expect_fail = '--expect-fail' in sys.argv[2:]
ti = kernel/'drivers/net/ethernet/ti'
c = (ti/'am65-cpsw-nuss.c').read_text()
h = (ti/'am65-cpsw-nuss.h').read_text()


def cut(source, pattern, end, required=True):
    """From the line that matches `pattern` to the first `end` line after it."""
    m = re.search(rf'^{pattern}.*?^{end}$', source, re.M | re.S)
    assert m or not required, f'{pattern} not found in the kernel tree'
    return m.group(0) if m else ''


parts = [cut(h, r'enum am65_cpsw_rx_buf_type \{', r'\};'), cut(h, r'struct am65_cpsw_swdata \{', r'\};'),
         re.search(r'^#define AM65_CPSW_NAV_PS_DATA_SIZE .*$', c, re.M).group(0)]
for name, required in (('struct am65_cpsw_swdata \\*am65_cpsw_nuss_rx_swdata', not expect_fail),
                       ('int am65_cpsw_nuss_rx_push', True), ('inline void am65_cpsw_put_page', True),
                       ('void am65_cpsw_nuss_rx_cleanup', True), ('bool am65_cpsw_nuss_rx_discard', not expect_fail),
                       ('int am65_cpsw_nuss_rx_packets', True), ('int am65_cpsw_xsk_rx_push', True),
                       ('int am65_cpsw_xsk_rx_packets', True)):
    parts.append(cut(c, rf'static {name}\([^;]*?\)\n\{{', r'\}', required))

with tempfile.TemporaryDirectory(prefix='cpsw-rx-cut-') as tmp:
    out = Path(tmp)
    (out/'linux').mkdir()
    for name in ('bitops.h', 'printk.h', 'bug.h'):  # what ti-cppi5.h includes; the model has it
        (out/'linux'/name).write_text('')
    (out/'ti-cppi5.h').write_text((kernel/'include/linux/dma/ti-cppi5.h').read_text())
    (out/'extracted.h').write_text('\n\n'.join(parts) + '\n')
    subprocess.run(['cc', '-std=gnu11', '-O1', '-Wall', '-Werror', '-Wno-unused-function', '-Wno-unused-variable',
                    '-Wno-unused-but-set-variable', '-I', str(out), '-o', str(out/'test'),
                    str(Path(__file__).with_suffix('.c'))], check=True)
    sys.exit(subprocess.run([str(out/'test')] + ['--expect-fail'] * expect_fail).returncode)
