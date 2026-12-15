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
#   - the lower OPPs (200 MHz to 1.25 GHz) are present: the thermal
#     protection's steps, and nothing else's;
#   - both thermal zones (main0, main1) have a 95 C passive trip bound to
#     cpu@0-3 by a cooling map whose limits leave room to cool, and a 105 C
#     critical trip (the tree's value: the boot loader rewrites it by the
#     chip's temperature grade, 95/105/125 C; cpu-lock.sh checks the live one);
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
# The lower OPPs stay, for one user only: the thermal protection's cooling
# steps. Without them the passive trip has nothing to lower the clock to.
for mhz in 200 400 600 800 1000 1250; do
	o=$table/opp-${mhz}000000
	[ "$(fdtget -t u "$dtb" $o opp-hz 2>/dev/null)" = "0 ${mhz}000000" ] ||
		fail "no $o: the thermal protection needs the lower OPPs"
	[ "$(fdtget -t s "$dtb" $o status 2>/dev/null || echo okay)" = okay ] || fail "$o is disabled"
done
# The thermal protection (k3-am62-thermal.dtsi): both zones enabled, a passive
# trip at 95 C and a critical one at 105 C, the passive trip mapped to all four
# CPUs as the cooling device.
# The CPU cooler's states: one per OPP grade T silicon gets (opp-supported-hw
# <0x01 0x0004> bits) minus the top one; cpufreq_cooling's max_state.
nopp=0
for o in $(fdtget -l "$dtb" $table); do
	set -- $(fdtget -t u "$dtb" $table/$o opp-supported-hw 2>/dev/null) 0 0
	[ $(($1 & 1)) = 1 ] && [ $(($2 & 4)) = 4 ] || continue
	[ "$(fdtget -t s "$dtb" $table/$o status 2>/dev/null || echo okay)" = okay ] || continue
	nopp=$((nopp + 1))
done
maxst=$((nopp - 1))
[ "$maxst" -ge 1 ] || fail "$table: $nopp OPP(s) for speed grade T: no cooling step below 1.4 GHz"
cpus=
for c in 0 1 2 3; do
	p=$(fdtget -t u "$dtb" /cpus/cpu@$c phandle 2>/dev/null) || fail "/cpus/cpu@$c has no phandle: no cooling map can name it"
	cpus="$cpus $p"
done
for z in main0-thermal main1-thermal; do
	zn=/thermal-zones/$z
	fdtget -l "$dtb" $zn >/dev/null 2>&1 || fail "no $zn: no thermal protection"
	[ "$(fdtget -t s "$dtb" $zn status 2>/dev/null || echo okay)" = okay ] || fail "$zn is disabled"
	passive= crit=
	for t in $(fdtget -l "$dtb" $zn/trips 2>/dev/null); do
		case "$(fdtget -t s "$dtb" $zn/trips/$t type 2>/dev/null)" in
		passive) [ "$(fdtget -t u "$dtb" $zn/trips/$t temperature)" = 95000 ] ||
				fail "$zn/trips/$t: passive trip not at 95 C"
			passive=$(fdtget -t u "$dtb" $zn/trips/$t phandle 2>/dev/null) ||
				fail "$zn/trips/$t: no phandle, no cooling map can use it" ;;
		critical) [ "$(fdtget -t u "$dtb" $zn/trips/$t temperature)" = 105000 ] ||
				fail "$zn/trips/$t: critical trip not at 105 C"
			crit=$t ;;
		esac
	done
	[ -n "$passive" ] || fail "$zn: no passive trip"
	[ -n "$crit" ] || fail "$zn: no critical trip"
	# What Linux binds (v7.1 thermal_of.c thermal_of_cm_lookup): for a trip,
	# the cooling maps in tree order, and in each map whose trip is this one
	# the <device lower upper> entries in order; the FIRST entry naming the
	# cooler's CPU wins, later ones are never read. thermal_bind_cdev_to_trip
	# then resolves no limit (0xffffffff) to lower 0 and upper max_state, and
	# refuses lower > upper or upper > max_state. Each CPU's first entry on
	# the passive trip must bind and leave room to cool (upper >= 1): "0 0"
	# binds and forbids every cooling step. (The cooler is the policy CPU's,
	# cpu@0; all four are held to it, as any of them may lead the policy.)
	for m in $(fdtget -l "$dtb" $zn/cooling-maps 2>/dev/null); do
		[ "$(fdtget -t u "$dtb" $zn/cooling-maps/$m trip 2>/dev/null)" = "$passive" ] || continue
		n=$(fdtget -t u "$dtb" $zn/cooling-maps/$m cooling-device 2>/dev/null | wc -w)
		[ $((n % 3)) = 0 ] || fail "$zn/cooling-maps/$m: cooling-device has $n cells, not whole <device lower upper> triples"
	done
	c=0
	for p in $cpus; do
		first=
		for m in $(fdtget -l "$dtb" $zn/cooling-maps 2>/dev/null); do
			[ "$(fdtget -t u "$dtb" $zn/cooling-maps/$m trip 2>/dev/null)" = "$passive" ] || continue
			set -- $(fdtget -t u "$dtb" $zn/cooling-maps/$m cooling-device 2>/dev/null)
			while [ $# -ge 3 ]; do
				[ "$1" = "$p" ] && { first="$2 $3"; break; }
				shift 3
			done
			[ -z "$first" ] || break
		done
		[ -n "$first" ] || fail "$zn: cpu@$c: no cooling map binds the passive trip to it"
		lo=${first% *} up=${first#* }
		[ "$lo" != 4294967295 ] || lo=0
		[ "$up" != 4294967295 ] || up=$maxst
		[ "$up" -le "$maxst" ] ||
			fail "$zn: cpu@$c: the passive trip's first entry for it, <$first>, has upper $up above max_state $maxst: Linux refuses the binding"
		[ "$lo" -le "$up" ] && [ "$up" -ge 1 ] ||
			fail "$zn: cpu@$c: the passive trip's first entry for it, <$first>, gives no room to cool (Linux binds the first match)"
		c=$((c + 1))
	done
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
echo "cpu DTB policy: PASS $dtb ($board: 1.4 GHz, lower OPPs for the 95 C passive trip on both zones, VDD_CORE $vdd)" >&2
