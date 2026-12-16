#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The TPS65219 names the interrupts latched before Linux, before its IRQ chip acks them.

Usage: test-pmic-latched-log.py <patched linux tree>

ethcap-patches/0040 acks at registration whatever the PMIC latched before Linux, so
a power-on event would leave no record. 0043 reads INT_SOURCE and the chip's status
registers first and logs them when INT_SOURCE is not 0: the board check of a
power-on with the supply removed and the USB cable left connected reads that line.
"""
from pathlib import Path
import re
import sys

kernel = Path(sys.argv[1])
mfd = (kernel / 'drivers/mfd/tps65219.c').read_text()
i = mfd.index('static int tps65219_probe(struct i2c_client *client)\n{')
probe = mfd[i:mfd.index('\n}\n', i)]
assert 'tps65219_log_latched(tps, pmic->irq_chip);' in probe, 'probe does not log what the PMIC latched'
assert probe.index('tps65219_log_latched(') < probe.index('devm_regmap_add_irq_chip('), \
    'the log must come before the IRQ chip acks the latched sources'
i = mfd.index('static void tps65219_log_latched(')
log = mfd[i:mfd.index('\n}\n', i)]
assert re.search(r'regmap_read\(tps->regmap, chip->main_status, &source\) \|\| !source\)\s*return;', log)
assert 'chip->status_base + i' in log and 'interrupts latched before Linux, acked' in log
print('PASS TPS65219: INT_SOURCE and the status registers are logged before registration acks them')
