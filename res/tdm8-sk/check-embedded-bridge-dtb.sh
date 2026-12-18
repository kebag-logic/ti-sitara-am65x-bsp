#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Check the compiled embedded AVB bridge tree, not its source: both external
# ports enabled, each PHY under the link policy, switch mode selected, and the
# end-station tree's strict DMA layout (docs/design/embedded-bridge.md).
set -eu
dtb=${1:?usage: check-embedded-bridge-dtb.sh BUILT-DTB}
here=$(cd "$(dirname "$0")" && pwd)
cpsw=/bus@f0000/ethernet@8000000
fail() { echo "embedded bridge DTB policy: $dtb: $*" >&2; exit 1; }
command -v fdtget >/dev/null || fail 'fdtget required (device-tree-compiler / host-dtc)'
# A node without a status property is enabled.
enabled() {
	fdtget -p "$dtb" "$1" >/dev/null 2>&1 || return 1
	status=$(fdtget -t s "$dtb" "$1" status 2>/dev/null) || status=okay
	[ "$status" = okay ]
}
for parent in "$cpsw" "$cpsw/ethernet-ports" "$cpsw/mdio@f00"; do
	enabled "$parent" || fail "$parent is not enabled"
done
check_reg() {
	[ "$(fdtget -t u "$dtb" "$1" reg)" = "$2" ] || fail "$1 has the wrong reg"
}
for port in 1 2; do
	enabled "$cpsw/ethernet-ports/port@$port" || fail "CPSW port $port is not enabled"
	phy="$cpsw/mdio@f00/ethernet-phy@$((port - 1))"
	check_reg "$cpsw/ethernet-ports/port@$port" "$port"
	check_reg "$phy" "$((port - 1))"
	expected=$(fdtget -t x "$dtb" "$phy" phandle) || fail "$phy lacks a phandle"
	handle=$(fdtget -t x "$dtb" "$cpsw/ethernet-ports/port@$port" phy-handle) || fail "port $port lacks phy-handle"
	[ "$handle" = "$expected" ] || fail "port $port has the wrong PHY"
done
# The PHY ID, no EEE, the strict DMA layout and the disabled security
# accelerator: the end-station tree's policy, once for each port's PHY.
for phy in 0 1; do
	enabled "$cpsw/mdio@f00/ethernet-phy@$phy" || fail "the PHY at MDIO address $phy is not enabled"
	sh "$here/../tdm8-pb2/check-ethcap-dtb.sh" "$dtb" "$phy" 2>/dev/null ||
		fail "the PHY at MDIO address $phy fails the link policy (check-ethcap-dtb.sh $phy)"
	fdtget "$dtb" "$cpsw/mdio@f00/ethernet-phy@$phy" kebag-logic,boot-training >/dev/null 2>&1 ||
		fail "the PHY at MDIO address $phy lacks kebag-logic,boot-training"
done
# Boolean properties have zero length; successful lookup is the test.
fdtget "$dtb" "$cpsw" kebag-logic,switch-mode >/dev/null 2>&1 || fail "$cpsw lacks kebag-logic,switch-mode"
# Both ports' pins: two pin groups, RGMII1's and RGMII2's.
pins=/bus@f0000/pinctrl@f4000
first=$(fdtget -t x "$dtb" "$pins/main-rgmii1-default-pins" phandle) || fail "missing RGMII1 pins"
second=$(fdtget -t x "$dtb" "$pins/main-rgmii2-default-pins" phandle) || fail "missing RGMII2 pins"
groups=$(fdtget -t x "$dtb" "$cpsw" pinctrl-0) || fail "missing pinctrl-0"
[ "$first" != "$second" ] && { [ "$groups" = "$first $second" ] || [ "$groups" = "$second $first" ]; } ||
	fail "$cpsw: pinctrl-0 does not name both RGMII groups"
# One eFuse address, on port 2: the end station's identity.
fdtget "$dtb" "$cpsw/ethernet-ports/port@2" ti,syscon-efuse >/dev/null 2>&1 ||
	fail "CPSW port 2 lacks the eFuse address"
if fdtget "$dtb" "$cpsw/ethernet-ports/port@1" ti,syscon-efuse >/dev/null 2>&1; then
	fail "CPSW port 1 names the eFuse address too: two ports with one address"
fi
echo "embedded bridge DTB policy: PASS $dtb" >&2
