#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""A TPS65219 interrupt latched at power-on, with no consumer yet, is acked at registration.

Usage: test-pmic-irq-ack.py <patched linux tree>

Both boards' device trees give the PMIC a level interrupt (nINT). Its regmap-irq
chip masks in software only, and the IRQ thread acks a pending source only once a
consumer has requested it. A source latched before Linux kept nINT asserted: the
thread returned IRQ_NONE until the spurious IRQ detector disabled the line, 28.7 s
into a power-on boot of the SK-AM62B-P1 (ethcap-patches/0040). The chip, read from
the tree, is run through regmap-irq's rule at registration.
"""
from pathlib import Path
import re
import sys

bsp = Path(__file__).resolve().parents[2]
kernel = Path(sys.argv[1])


def block(text, start, end='\n}'):
    i = text.index(start)
    return text[i:text.index(end, i)]


# The chip as the tree registers it: its fields and their values.
mfd = (kernel / 'drivers/mfd/tps65219.c').read_text()
chip = dict(re.findall(r'^\s*\.(\w+)\s*=\s*([^,]+),', block(mfd, 'static const struct regmap_irq_chip tps65219_irq_chip = {', '\n};'), re.M))
assert chip['ack_base'] == 'TPS65219_REG_INT_LDO_3_4', chip
assert 'mask_base' not in chip and 'use_ack' not in chip, 'the premise changed: the chip masks in hardware'

# regmap-irq acks the masked sources it finds pending before it requests the line,
# and only for a chip with init_ack_masked.
core = block((kernel / 'drivers/base/regmap/regmap-irq.c').read_text(), 'int regmap_add_irq_chip_fwnode(')
ack = core.index('if (!chip->init_ack_masked)')
assert ack < core.index('request_threaded_irq(') and 'Ack masked but set interrupts' in core[ack:ack + 200]

# Both boards: the PMIC's interrupt is a level one (the SK's tree adds the PMIC, the
# PocketBeagle 2's is mainline's).
for dts in (bsp / 'res/tdm8-sk/k3-am625-sk-usb.dts', kernel / 'arch/arm64/boot/dts/ti/k3-am62-pocketbeagle2.dts'):
    node = block(dts.read_text(), 'pmic@30 {', '\n\t};')
    assert 'ti,tps65219' in node and 'IRQ_TYPE_LEVEL_HIGH' in node, dts


def nint_after_registration(chip):
    """One source latched before Linux, no consumer: is nINT still asserted?"""
    pending = 1
    if 'mask_base' in chip:
        return False                    # masked in the PMIC: nINT never asserted for it
    if chip.get('init_ack_masked') == 'true' and ('ack_base' in chip or 'use_ack' in chip):
        pending = 0                     # acked at registration, before the line is requested
    # the thread acks only requested sources: with none requested, nothing changes
    return bool(pending)


assert not nint_after_registration(chip), 'a source latched at power-on keeps nINT asserted: an IRQ storm'
assert nint_after_registration({k: v for k, v in chip.items() if k != 'init_ack_masked'})
print('PASS TPS65219: a source latched before Linux is acked at registration, before its level IRQ is requested')
