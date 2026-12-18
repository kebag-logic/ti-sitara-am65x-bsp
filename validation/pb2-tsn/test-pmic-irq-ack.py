#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""TPS65219 interrupts latched before Linux are cleared once, at probe, and never again.

Usage: test-pmic-irq-ack.py <patched linux tree> WORKDIR

Both boards' device trees give the PMIC a level interrupt (nINT). Its regmap-irq
chip masks in software only, and the IRQ thread acks a pending source only once a
consumer has requested it. A source latched before Linux kept nINT asserted: the
thread returned IRQ_NONE until the spurious IRQ detector disabled the line, 28.7 s
into a power-on boot of the SK-AM62B-P1.

ethcap-patches/0040 clears, once and before the IRQ chip registers, the flags that
are pending, and logs what it found. It does not use init_ack_masked: regmap-irq
then acks every masked source at each bus sync, that is at every request_irq, and a
button release latched between two of them is lost (KEY_POWER stays down).

The function, the TPS65219 IRQ table and chip are extracted unchanged from the tree
and compiled on the host against a model of the PMIC's registers, with faults
injected (tps65219-clear-harness.c). Fixtures are retained in WORKDIR.
"""
import os
from pathlib import Path
import re
import subprocess
import sys

sys.stdout.reconfigure(line_buffering=True)
bsp = Path(__file__).resolve().parents[2]
kernel = Path(sys.argv[1]).resolve()
work = Path(sys.argv[2]).resolve()
work.mkdir(parents=True, exist_ok=True)


def block(text, start, end='\n}\n'):
    i = text.index(start)
    return text[i:text.index(end, i) + len(end)]


mfd = (kernel / 'drivers/mfd/tps65219.c').read_text()
chip = block(mfd, 'static const struct regmap_irq_chip tps65219_irq_chip = {', '\n};\n')
fields = dict(re.findall(r'^\s*\.(\w+)\s*=\s*([^,]+),', chip, re.M))
assert fields['ack_base'] == 'TPS65219_REG_INT_LDO_3_4', fields
assert 'mask_base' not in fields and 'use_ack' not in fields, 'the premise changed: the chip masks in hardware'

# regmap-irq: with init_ack_masked, every bus sync writes the whole mask to the ack registers.
core = (kernel / 'drivers/base/regmap/regmap-irq.c').read_text()
sync = block(core, 'static void regmap_irq_sync_unlock(struct irq_data *data)')
gate = sync.index('if (!d->chip->init_ack_masked)')
assert 'd->mask_buf[i]' in sync[gate:gate + 400] and 'ack_base' in sync[gate:gate + 400], \
    'the premise changed: regmap-irq no longer acks masked sources at bus sync'
users = re.findall(r'\.init_ack_masked\s*=', mfd)
assert not users, 'init_ack_masked acks every masked source at each request_irq: a latched button release is lost'
print('PASS TPS6521x chips: no init_ack_masked, so no request_irq acks a masked source')

probe = block(mfd, 'static int tps65219_probe(struct i2c_client *client)\n{')
clear = re.search(r'if \(chip_id == TPS65219 && !tps65219_clear_pending\(tps, pmic->irq_chip\)\)\n'
                  r'\t\tirq_set_status_flags\(client->irq, IRQ_NOAUTOEN\);\n', probe)
assert clear and clear.start() > probe.index('devm_regmap_init_i2c(') \
    and clear.end() < probe.index('devm_regmap_add_irq_chip('), \
    'probe must clear the TPS65219 pending flags once, after the regmap and before the IRQ chip, ' \
    'and leave the parent IRQ disabled (IRQ_NOAUTOEN) when nINT is not known released'
assert len(re.findall(r'tps65219_clear_pending\(', mfd)) == 2, 'defined and called once'
print('PASS tps65219_probe: the TPS65219 pending flags are cleared once, before the IRQ chip registers; '
      'its parent IRQ is left disabled unless nINT is known released')

# Both boards: the PMIC's interrupt is a level one (the SK's tree adds the PMIC, the
# PocketBeagle 2's is mainline's).
for dts in (bsp / 'res/tdm8-sk/k3-am625-sk-usb.dts', kernel / 'arch/arm64/boot/dts/ti/k3-am62-pocketbeagle2.dts'):
    node = block(dts.read_text(), 'pmic@30 {', '\n\t};')
    assert 'ti,tps65219' in node and 'IRQ_TYPE_LEVEL_HIGH' in node, dts

# The function as the tree has it, against the register model.
header = (kernel / 'include/linux/mfd/tps65219.h').read_text()
header = re.sub(r'^#include .*\n', '', header, flags=re.M)
macro = block(mfd, '#define TPS65219_REGMAP_IRQ_REG(', '\n\n')
irqs = block(mfd, 'static const struct regmap_irq tps65219_irqs[] = {', '\n};\n')
chip = re.sub(r'^\t\.sub_reg_offsets = .*\n', '', chip, flags=re.M)
funcs = [block(mfd, head) for head in ('static int tps65219_read_retry(', 'static int tps65219_write_retry(',
                                        'static bool tps65219_clear_pending(')]
(work / 'tps65219-extracted.inc').write_text('\n'.join((header, macro, irqs, chip, *funcs)))
exe = work / 'tps65219-clear'
subprocess.run([os.environ.get('CC', 'cc'), '-std=gnu11', '-Wall', '-Werror', '-Wno-unused-function',
                '-I', str(work), '-o', str(exe), str(Path(__file__).with_name('tps65219-clear-harness.c'))],
               check=True)
subprocess.run([str(exe)], check=True)
print('PASS tps65219_clear_pending: latched flags cleared and logged; a failed transfer tried again; '
      'a failure or a flag left set reported, and nINT not taken as released')
