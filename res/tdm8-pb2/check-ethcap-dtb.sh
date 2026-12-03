#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Check the compiled blob that will ship, not the DTS or a decompilation log.
set -eu
dtb=${1:?usage: check-ethcap-dtb.sh BUILT-DTB}
phy=/bus@f0000/ethernet@8000000/mdio@f00/ethernet-phy@0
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
echo "ethcap DTB policy: PASS $dtb" >&2
