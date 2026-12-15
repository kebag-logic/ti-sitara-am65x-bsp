#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# The CPU's fixed 1.4 GHz in a compiled device tree, the blob that ships
# (docs/integrator/cpu-frequency.md). A PocketBeagle 2 or SK-AM62B-P1 tree is
# refused unless:
#   - the four A53s share one OPP table (operating-points-v2-ti-cpu) and have
#     no cpu-supply: cpufreq never moves a voltage;
#   - the table has opp-1400000000 (1.4 GHz, supported-hw <0x01 0x0004>,
#     speed grade T), not disabled, not turbo, and no OPP above it; no OPP
#     carries a voltage;
#   - no idle state is described beyond WFI (no cpu-idle-states);
#   - VDD_CORE is fixed at 0.85 V: on the PocketBeagle 2 its TPS65219 BUCK1,
#     named VDD_CORE, min = max = 850000 and always on; on the SK, whose tree
#     does not describe VDD_CORE (the PMIC sets it, Linux has no handle on
#     it), any regulator named VDD_CORE must be fixed at 0.85 V the same way.
# The board is told by the root compatible. A mainline stock tree is the
# PocketBeagle 2's fallback boot entry and is not checked (it has no 1.4 GHz).
set -eu
dtb=${1:?usage: check-cpu-dtb.sh BUILT-DTB}
fail() { echo "cpu DTB policy: $dtb: $*" >&2; exit 1; }
command -v fdtget >/dev/null || fail 'fdtget required (device-tree-compiler / host-dtc)'
compat=$(fdtget -t s "$dtb" / compatible) || fail 'no root compatible'
case " $compat " in
*' beagle,am62-pocketbeagle2 '*) board=pb2 ;;
*' ti,am625-sk '*) board=sk ;;
*) fail "not a PocketBeagle 2 or SK-AM62B-P1 tree ($compat)" ;;
esac
table=/opp-table
opp=$table/opp-1400000000
fdtget -t s "$dtb" $table compatible 2>/dev/null | grep -qx operating-points-v2-ti-cpu ||
	fail "$table is not operating-points-v2-ti-cpu"
fdtget "$dtb" $table opp-shared >/dev/null 2>&1 || fail "$table lacks opp-shared"
ph=$(fdtget -t u "$dtb" $table phandle) || fail "$table has no phandle"
for c in 0 1 2 3; do
	cpu=/cpus/cpu@$c
	[ "$(fdtget -t u "$dtb" $cpu operating-points-v2 2>/dev/null)" = "$ph" ] ||
		fail "$cpu does not use $table"
	! fdtget "$dtb" $cpu cpu-supply >/dev/null 2>&1 || fail "$cpu has a cpu-supply: cpufreq could move VDD_CORE"
	! fdtget "$dtb" $cpu cpu-idle-states >/dev/null 2>&1 || fail "$cpu has cpu-idle-states: an idle state beyond WFI"
done
[ "$(fdtget -t u "$dtb" $opp opp-hz 2>/dev/null)" = '0 1400000000' ] ||
	fail "no $opp at 1400000000 Hz: the board would run below 1.4 GHz"
[ "$(fdtget -t u "$dtb" $opp opp-supported-hw 2>/dev/null)" = '1 4' ] ||
	fail "$opp: opp-supported-hw is not <0x01 0x0004> (speed grade T)"
[ "$(fdtget -t s "$dtb" $opp status 2>/dev/null || echo okay)" = okay ] || fail "$opp is disabled"
! fdtget "$dtb" $opp turbo-mode >/dev/null 2>&1 || fail "$opp is turbo-mode: not used without boost"
for o in $(fdtget -l "$dtb" $table); do
	hz=$(fdtget -t u "$dtb" $table/$o opp-hz) || fail "$table/$o has no opp-hz"
	[ "${hz%% *}" = 0 ] && [ "${hz#* }" -le 1400000000 ] || fail "$table/$o is above 1.4 GHz"
	! fdtget "$dtb" $table/$o opp-microvolt >/dev/null 2>&1 || fail "$table/$o carries a voltage"
done
# Every node named VDD_CORE by its regulator-name, depth first.
vdd_core() {
	local n c
	[ "$(fdtget -t s "$dtb" "$1" regulator-name 2>/dev/null)" != VDD_CORE ] || echo "$1"
	for c in $(fdtget -l "$dtb" "$1" 2>/dev/null); do
		n=${1%/}/$c
		vdd_core "$n"
	done
}
found=0
for r in $(vdd_core /); do
	found=$((found + 1))
	[ "$(fdtget -t u "$dtb" "$r" regulator-min-microvolt 2>/dev/null)" = 850000 ] &&
		[ "$(fdtget -t u "$dtb" "$r" regulator-max-microvolt 2>/dev/null)" = 850000 ] ||
		fail "$r (VDD_CORE) is not fixed at 0.85 V (min = max = 850000)"
	fdtget "$dtb" "$r" regulator-always-on >/dev/null 2>&1 || fail "$r (VDD_CORE) is not always on"
done
[ "$board" = sk ] || [ "$found" = 1 ] || fail "$found regulators named VDD_CORE, not 1 (the TPS65219 BUCK1)"
if [ "$found" = 0 ]; then vdd='set by the PMIC, not in the tree'; else vdd='fixed at 0.85 V'; fi
echo "cpu DTB policy: PASS $dtb ($board: 1.4 GHz, VDD_CORE $vdd)" >&2
