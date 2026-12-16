#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The SK's DP83867 INT/PWDN_N pin is an interrupt output, never a power-down input.

Usage: test-sk-phy-int-output.py <patched linux tree> WORKDIR

On the SK-AM62B-P1 both PHYs' INT/PWDN_N pins share the SoC's EXTINTn with the
PMIC's nINT. After a reset the pin is the PHY's power-down input, so a PMIC holding
nINT low kept the AVB PHY powered down (BMCR 0x1940) on every boot. The SK's tree
sets ti,int-pwdn-output on that PHY (ethcap-patches/0041, 0042); the PocketBeagle 2
Ethernet Cap wires the pin to a GPIO of its own and must not set it.

The SK tree is compiled here with the patched tree's includes and given to the
build's own gate, check-ethcap-dtb.sh, as is and with the property removed. The
cap's shipped blob goes through it as is and with the property added. The driver is
read from the tree: the reset makes the pin an output and clears the latched power
down before anything else, and Wake-on-LAN cannot drive the line. Fixtures are
retained in WORKDIR.
"""
from pathlib import Path
import re
import shutil
import subprocess
import sys

bsp = Path(__file__).resolve().parents[2]
kernel = Path(sys.argv[1]).resolve()
work = Path(sys.argv[2]).resolve()
work.mkdir(parents=True, exist_ok=True)
check = bsp / 'res/tdm8-pb2/check-ethcap-dtb.sh'
mdio = '/bus@f0000/ethernet@8000000/mdio@f00'
prop = 'ti,int-pwdn-output'


def gate(dtb, addr):
    r = subprocess.run(['sh', str(check), str(dtb), addr], text=True, capture_output=True)
    return r.returncode, r.stderr.strip()


# The SK tree as the kernel build compiles it (scripts/Makefile.dtbs: cpp, then dtc).
pp = work / 'k3-am625-sk-usb.dts.pp'
subprocess.run(['cpp', '-nostdinc', '-I', str(kernel / 'scripts/dtc/include-prefixes'),
                '-I', str(kernel / 'arch/arm64/boot/dts/ti'), '-undef', '-D__DTS__',
                '-x', 'assembler-with-cpp', '-P', str(bsp / 'res/tdm8-sk/k3-am625-sk-usb.dts'),
                '-o', str(pp)], check=True)
sk = work / 'k3-am625-sk-usb.dtb'
subprocess.run(['dtc', '-q', '-I', 'dts', '-O', 'dtb', '-o', str(sk), str(pp)], check=True)

rc, err = gate(sk, '1')
assert rc == 0, f'the SK tree fails the build gate: {err}'
# the AVB PHY carries it; the PHY at address 0 stays disabled, so it is never probed
assert subprocess.run(['fdtget', str(sk), f'{mdio}/ethernet-phy@1', prop]).returncode == 0
assert subprocess.run(['fdtget', '-t', 's', str(sk), f'{mdio}/ethernet-phy@0', 'status'],
                      text=True, capture_output=True, check=True).stdout.strip() == 'disabled'
print('PASS SK tree: the AVB PHY at address 1 has', prop, '- the PHY at address 0 is disabled')

bare = work / 'sk-without.dtb'
shutil.copyfile(sk, bare)
subprocess.run(['fdtput', '-d', str(bare), f'{mdio}/ethernet-phy@1', prop], check=True)
rc, err = gate(bare, '1')
assert rc != 0 and f'lacks {prop}' in err, (rc, err)
print('PASS SK tree without', prop, 'fails the build gate:', err)

# The cap: unchanged, and refused if it ever carries the SK's property.
cap = bsp / 'res/tdm8-pb2/k3-am62-pocketbeagle2-ethcap.dtb'
rc, err = gate(cap, '0')
assert rc == 0, f'the cap tree fails the build gate: {err}'
wrong = work / 'cap-with.dtb'
shutil.copyfile(cap, wrong)
subprocess.run(['fdtput', str(wrong), f'{mdio}/ethernet-phy@0', prop], check=True)
rc, err = gate(wrong, '0')
assert rc != 0 and 'for the SK only' in err, (rc, err)
print('PASS cap tree: no', prop, '- with it, the build gate fails:', err)


def body(text, head):
    i = text.index(head)
    return text[i:text.index('\n}\n', i)]


drv = (kernel / 'drivers/net/phy/dp83867.c').read_text()
assert re.search(r'->int_output = of_property_read_bool\(of_node, "ti,int-pwdn-output"\);', drv), \
    'the driver does not read ti,int-pwdn-output'
reset = body(drv, 'static int dp83867_phy_reset(struct phy_device *phydev)\n{')
sw = reset.index('DP83867_SW_RESET')
oe = reset.index('phy_set_bits(phydev, DP83867_CFG3, DP83867_CFG3_INT_OE)')
pdown = reset.index('phy_clear_bits(phydev, MII_BMCR, BMCR_PDOWN)')
assert sw < oe < pdown < reset.index('DP83867_PHYCTRL') < reset.index('DP83867_SW_RESTART'), \
    'INT_OE and the power-down clear must follow the reset, before the rest of it'
assert 'if (dp->int_output)' in reset[sw:oe]
print('PASS dp83867: after SW_RESET, INT_OE is set and BMCR power-down cleared, first')

# dp83867_boot_train (ethcap 0038) starts training at probe through this reset;
# config_init keeps INT_OE (a read-modify-write of CFG3); MICR stays 0 when polled.
assert 'ret = dp83867_phy_reset(phydev);' in body(drv, 'static int dp83867_boot_train(')
init = body(drv, 'static int dp83867_config_init(')
assert re.search(r'val = phy_read\(phydev, DP83867_CFG3\);.*?phy_write\(phydev, DP83867_CFG3, val\);', init, re.S)
intr = body(drv, 'static int dp83867_config_intr(')
assert re.search(r'else \{\s*micr_status = 0x0;\s*err = phy_write\(phydev, MII_DP83867_MICR, micr_status\);', intr)
wol = body(drv, 'static int dp83867_set_wol(')
guard = wol.index('return -EOPNOTSUPP;')
assert 'int_output && !phy_interrupt_is_valid(phydev)' in wol[:guard] and guard < wol.index('MII_DP83867_MICR_WOL_INT_EN')
print('PASS dp83867: probe training resets through it, config_init keeps INT_OE, '
      'a polled PHY keeps MICR 0 and refuses Wake-on-LAN')

binding = (kernel / 'Documentation/devicetree/bindings/net/ti,dp83867.yaml').read_text()
assert re.search(r'^  ti,int-pwdn-output:\n    type: boolean$', binding, re.M), 'no binding for ti,int-pwdn-output'
print('PASS binding: ti,dp83867.yaml describes', prop)
