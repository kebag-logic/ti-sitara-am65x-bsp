#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Check the compiled blob that will ship, not the DTS or a decompilation log.
set -eu
# PHY-ADDR: the AVB PHY's MDIO address, 0 on the PocketBeagle 2 Ethernet Cap
# (the default), 1 for RGMII2 on the SK-AM62B-P1 (build-tdm8-uac2-sk.sh).
dtb=${1:?usage: check-ethcap-dtb.sh BUILT-DTB [PHY-ADDR]}
phy=/bus@f0000/ethernet@8000000/mdio@f00/ethernet-phy@${2:-0}
fail() { echo "ethcap DTB policy: $dtb: $*" >&2; exit 1; }
command -v fdtget >/dev/null || fail 'fdtget required (device-tree-compiler / host-dtc)'
compat=$(fdtget -t s "$dtb" "$phy" compatible) || fail 'DP83867 node missing or unreadable'
case " $compat " in
*' ethernet-phy-id2000.a231 '*) ;;
*) fail 'expected DP83867 PHY ID 2000:a231' ;;
esac
for prop in eee-broken-100tx eee-broken-1000t; do
	# Boolean properties have zero length; successful lookup is the test.
	fdtget "$dtb" "$phy" "$prop" >/dev/null || fail "$phy lacks $prop"
done
# INT/PWDN_N: on the SK it shares EXTINTn with the PMIC and must be an
# interrupt output after every reset (ti,int-pwdn-output), not left a
# power-down input. The cap
# wires it to a GPIO with a pull-up of its own: no change there.
# The PHY stays polled there: it keeps every PHY interrupt source masked.
if [ "${2:-0}" = 1 ]; then
	fdtget "$dtb" "$phy" ti,int-pwdn-output >/dev/null 2>&1 || fail "$phy lacks ti,int-pwdn-output"
	for prop in interrupts interrupts-extended; do
		! fdtget "$dtb" "$phy" "$prop" >/dev/null 2>&1 || fail "$phy has $prop: it must stay polled"
	done
	# SW5's PB edges need their consumer (tps65219-pwrbutton), which acks them
	fdtget "$dtb" /bus@f0000/i2c@20000000/pmic@30 ti,power-button >/dev/null 2>&1 ||
		fail "the PMIC lacks ti,power-button: SW5's interrupts would have no consumer"
elif fdtget "$dtb" "$phy" ti,int-pwdn-output >/dev/null 2>&1; then
	fail "$phy has ti,int-pwdn-output, which is for the SK only"
fi
# Strict TX DMA priority from probe (docs/traffic-priority.md): four channels.
cpsw=/bus@f0000/ethernet@8000000
for prop in ti,tx-dma-strict-priority ti,host-port-fixed-priority; do
	fdtget "$dtb" "$cpsw" "$prop" >/dev/null || fail "$cpsw lacks $prop"
done
[ "$(fdtget -t u "$dtb" "$cpsw" ti,tx-dma-channels 2>/dev/null)" = 4 ] ||
	fail "$cpsw: ti,tx-dma-channels is not 4"
# Every DMA channel on a bus priority level of its own, the RX channel at 1.
fdtget "$dtb" "$cpsw" ti,dma-bus-priority-levels >/dev/null || fail "$cpsw lacks ti,dma-bus-priority-levels"
[ "$(fdtget -t u "$dtb" "$cpsw" ti,rx-dma-bus-priority 2>/dev/null)" = 1 ] ||
	fail "$cpsw: ti,rx-dma-bus-priority is not 1"
# No other packet DMA TX channel in the CPSW's bins: the security accelerator
# disabled, so that no module load can probe it.
[ "$(fdtget -t s "$dtb" /bus@f0000/crypto@40900000 status 2>/dev/null)" = disabled ] ||
	fail "/bus@f0000/crypto@40900000 is not disabled"
echo "ethcap DTB policy: PASS $dtb" >&2
