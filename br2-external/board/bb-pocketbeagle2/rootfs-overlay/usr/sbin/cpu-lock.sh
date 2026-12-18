#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
#
# cpu-lock.sh - the A53s at one fixed 1.4 GHz, all the time: no power steering.
#
# The bridge's real-time work (the USB audio service every 125 us, the AAF
# talkers, the gPTP servo) runs on the A53s. A frequency change moves every
# service time with it, so both boards (PocketBeagle 2, SK-AM62B-P1) run at
# the AM625's top OPP, 1.4 GHz, from the first init step to power-off
# (docs/integrator/cpu-frequency.md):
#
#   - kernel: the performance governor and no other, no cpuidle (the cores
#     idle in WFI only), cpufreq and thermal statistics
#     (res/kl-pb2-am62.config, config_require_cpu_lock);
#   - device tree: opp-1400000000, which needs speed grade T and VDD_CORE
#     fixed at 0.85 V, the lower OPPs and both zones' CPU cooling maps
#     (res/tdm8-pb2/check-cpu-dtb.sh);
#   - this script, the first step of rcS: scaling_min_freq =
#     scaling_max_freq = 1400000 on the CPUs' one policy, verified. Nothing else
#     in the root file system writes cpufreq (validation/pb2-tsn/test-cpu-lock.py).
#
# The lower OPPs stay in the table for one user only: the thermal passive trip
# (95 C, step_wise) may still lower the clock as a last resort. A pinned
# scaling_min_freq does not stop it (cpufreq_verify_within_limits clamps the
# minimum to the cooling device's maximum). Any such throttle is a FAIL here.
#
# Every verdict needs its evidence: a missing CPU, zone, trip, cooling device,
# binding, counter or data-path device is a FAIL, never a pass by omission.
#
# usage: cpu-lock.sh pin     the boot step: pin, verify, keep the boot's counters
#        cpu-lock.sh rpm     runtime PM on for the data path's devices, read
#                            back (the boot runs it after the modules load:
#                            McASP is a module)
#        cpu-lock.sh check   the board check: the lock now and since boot
#        cpu-lock.sh watch --count N [--interval S]
#                            a soak's sampler: N samples S seconds apart (start
#                            it before the load, size N past the load's end),
#                            then the coverage, the maximum temperature and the
#                            check; an interrupted or incomplete run is a FAIL
# Exit 0 = PASS, 1 = FAIL (each FAIL line says what), 2 = usage.
# Desk tests only: CPULOCK_SYS (/sys), CPULOCK_RUN (/run/cpu-lock),
# CPULOCK_KMSG (/dev/kmsg), CPULOCK_DT (/proc/device-tree) stand in for the
# board's.
set -u

KHZ=1400000
NCPU=4
# the AM625's zones (k3-am62-thermal.dtsi), their trips, the CPU cooler
ZONES='main0-thermal main1-thermal'
PASSIVE_MC=95000
# The critical trip is not the tree's 105 C on every part: the boot loader
# (U-Boot, arch/arm/mach-k3/am62x/am625_fdt.c, ft_system_setup) rewrites every
# critical trip to the silicon's temperature grade, read from the eFuse
# (k3_get_max_temp): commercial 95 C, industrial 105 C, automotive 125 C.
# Linux cannot read that grade, so any of the three passes, the same in both
# zones; any other value is a FAIL.
CRITICAL_GRADES='95000:commercial 105000:industrial 125000:automotive'
COOLER=cpufreq-cpu0
# a WARN, not a FAIL: 10 C below the passive trip
WARN_MC=85000
SYS=${CPULOCK_SYS:-/sys}
RUN=${CPULOCK_RUN:-/run/cpu-lock}
KMSG=${CPULOCK_KMSG:-/dev/kmsg}
DT=${CPULOCK_DT:-/proc/device-tree}
CPU=$SYS/devices/system/cpu
POL=$CPU/cpufreq/policy0
THERM=$SYS/class/thermal
# The data path's devices, by device tree compatible: CPSW3G (its CPTS has no
# device of its own: the CPSW forbids runtime suspend when it creates the
# CPTS), McASP, the USB controllers (glue and DWC3 core), BCDMA and PKTDMA.
# Every enabled node of these must be a bound device held at power/control on.
RPM_COMPAT='ti,am642-cpsw-nuss ti,am33xx-mcasp-audio ti,am62-usb snps,dwc3 ti,am64-dmss-bcdma ti,am64-dmss-pktdma'
# k3-udma has no runtime PM at all: its devices read "unsupported"; every other
# driver here uses runtime PM and must read "active"
RPM_NONE='ti,am64-dmss-bcdma ti,am64-dmss-pktdma'

fail=0
rd() { [ -r "$1" ] && head -n 1 "$1" 2>/dev/null; }
bad() { echo "FAIL $*"; fail=1; }
ok() { echo "PASS $*"; }
warn() { echo "WARN $*"; }
num() { case "$1" in ''|*[!0-9]*) return 1 ;; esac; }
# The boot log: <3> err, <5> notice. Never blocks the boot.
kmsg() { [ -w "$KMSG" ] && echo "<$1>cpu-lock: $2" >> "$KMSG" 2>/dev/null; return 0; }
mhz() { echo "$(( $1 / 1000 )) MHz"; }
deg() { echo "$(( $1 / 1000 )).$(( ($1 < 0 ? -$1 : $1) % 1000 / 100 )) C"; }

# cpu0-3 online, all on policy0 (the one shared OPP table), governor
# performance, cur = min = max = 1.4 GHz.
check_cpus() {
	local i c n v hw pol
	set -- "$CPU"/cpufreq/policy*
	[ "$#" = 1 ] && [ -d "$POL" ] || bad "cpufreq policies '$*': not policy0 alone (one shared OPP table)"
	v=$(rd "$POL/related_cpus")
	[ "$(echo $v)" = "0 1 2 3" ] || bad "policy0: related_cpus '$v', not 0 1 2 3"
	pol=$(readlink -f "$POL")
	i=0
	while [ "$i" -lt "$NCPU" ]; do
		n=cpu$i
		c=$CPU/$n
		i=$((i + 1))
		[ -d "$c" ] || { bad "$n: missing"; continue; }
		v=$(rd "$c/online")
		# cpu0 has no online file: it cannot go offline
		[ "${v:-1}" = 1 ] && { [ -n "$v" ] || [ "$n" = cpu0 ]; } || { bad "$n: offline"; continue; }
		[ -n "$pol" ] && [ "$(readlink -f "$c/cpufreq")" = "$pol" ] || { bad "$n: not on policy0"; continue; }
		v=$(rd "$c/cpufreq/scaling_governor")
		[ "$v" = performance ] || bad "$n: governor '${v:-none}', not performance"
		for v in scaling_min_freq scaling_max_freq scaling_cur_freq; do
			[ "$(rd "$c/cpufreq/$v")" = $KHZ ] ||
				bad "$n: $v '$(rd "$c/cpufreq/$v")' kHz, not $KHZ"
		done
		# the clock's own rate, where the driver reads it back (root only)
		hw=$(rd "$c/cpufreq/cpuinfo_cur_freq")
		[ -z "$hw" ] || [ "$hw" = $KHZ ] || bad "$n: cpuinfo_cur_freq $hw kHz, not $KHZ"
	done
	[ ! -d "$CPU/cpu$NCPU" ] || bad "cpu$NCPU exists: not a quad A53 AM625"
}

# The kernel offers the performance governor and no other.
check_governors() {
	local g
	g=$(rd "$POL/scaling_available_governors")
	[ "$(echo $g)" = performance ] || bad "policy0: governors '$(echo $g)', not performance alone"
}

# No idle state beyond WFI: no cpuidle at all (CONFIG_CPU_IDLE off), or one
# with state0 only.
check_idle() {
	local s n=0
	for s in "$CPU"/cpu[0-9]*/cpuidle/state[1-9]*; do
		[ -d "$s" ] || continue
		bad "cpuidle: ${s#"$CPU"/} ($(rd "$s/name")) beyond WFI"
		n=1
	done
	[ "$n" = 1 ] || ok "idle: WFI only"
}

# policy0's statistics (CONFIG_CPU_FREQ_STAT): a numeric transition count, and
# a time_in_state of numeric "kHz time" rows, one per OPP, 1.4 GHz and at
# least one lower OPP (the thermal protection's) among them.
check_stats() {
	local t f v rows=0 lower=0 top=0 seen=' '
	t=$(rd "$POL/stats/total_trans")
	num "$t" || bad "policy0: stats/total_trans '$t' (CONFIG_CPU_FREQ_STAT)"
	if [ ! -r "$POL/stats/time_in_state" ]; then
		bad "policy0: no stats/time_in_state (CONFIG_CPU_FREQ_STAT)"
		return
	fi
	while read -r f v rest; do
		rows=$((rows + 1))
		num "$f" && num "$v" && [ -z "${rest:-}" ] || { bad "policy0: time_in_state row '$f $v ${rest:-}'"; continue; }
		case "$seen" in *" $f "*) bad "policy0: time_in_state lists $f twice" ;; esac
		seen="$seen$f "
		if [ "$f" = $KHZ ]; then top=1; else lower=$((lower + 1)); fi
	done < "$POL/stats/time_in_state"
	[ "$top" = 1 ] || bad "policy0: time_in_state has no $KHZ row"
	[ "$lower" -gt 0 ] || bad "policy0: no OPP below $(mhz $KHZ): nothing for the thermal protection"
}

# The cooling devices: the CPU's (cpufreq-cpu0) present once, with lower
# states; every device at state 0 and never moved (stats/total_trans 0:
# CONFIG_THERMAL_STATISTICS), at the pin, the check and every watch sample.
# Sets cooler to the CPU cooler's sysfs name.
check_cooling() {
	local d t n=0 st tr mx
	cooler=
	for d in "$THERM"/cooling_device*; do
		[ -d "$d" ] || continue
		t=$(rd "$d/type")
		st=$(rd "$d/cur_state")
		tr=$(rd "$d/stats/total_trans")
		[ "$st" = 0 ] || bad "${d##*/} ($t): cur_state '$st': throttling now"
		num "$tr" || { bad "${d##*/} ($t): stats/total_trans '$tr' (CONFIG_THERMAL_STATISTICS)"; continue; }
		[ "$tr" = 0 ] || bad "${d##*/} ($t): throttled since boot (stats/total_trans $tr)"
		[ "$t" = "$COOLER" ] || continue
		n=$((n + 1))
		cooler=${d##*/}
		mx=$(rd "$d/max_state")
		num "$mx" && [ "$mx" -gt 0 ] || bad "${d##*/} ($t): max_state '$mx': no lower state to cool with"
	done
	[ "$n" = 1 ] || bad "$n cooling devices of type $COOLER, not 1: the CPU cannot be cooled"
}

# The temperature grade a critical trip value stands for, or nothing.
crit_grade() {
	local g
	for g in $CRITICAL_GRADES; do
		[ "${g%%:*}" = "$1" ] && echo "${g#*:}" && return 0
	done
	return 1
}

# Both zones: enabled, step_wise, the 95 C passive trip and one critical trip
# at a temperature grade's value (the same in both), the CPU cooler bound to
# the passive trip; their temperature and margin. Needs check_cooling's cooler.
check_thermal() {
	local name z found t mode pol i ty tt pas crit critv k b first=
	for name in $ZONES; do
		found=
		for z in "$THERM"/thermal_zone*; do
			[ "$(rd "$z/type")" = "$name" ] || continue
			[ -z "$found" ] || bad "$name: two zones (${found##*/}, ${z##*/})"
			found=$z
		done
		[ -n "$found" ] || { bad "$name: no thermal zone: the last-resort protection is missing (CONFIG_K3_THERMAL)"; continue; }
		z=$found
		mode=$(rd "$z/mode")
		[ "$mode" = enabled ] || bad "${z##*/} ($name): mode '$mode': the thermal protection is off"
		pol=$(rd "$z/policy")
		[ "$pol" = step_wise ] || bad "${z##*/} ($name): policy '$pol', not step_wise"
		i=0 pas= crit=
		while [ -r "$z/trip_point_${i}_type" ]; do
			ty=$(rd "$z/trip_point_${i}_type")
			tt=$(rd "$z/trip_point_${i}_temp")
			case "$ty" in
			passive) [ -z "$pas" ] && [ "$tt" = $PASSIVE_MC ] && pas=$i || bad "${z##*/} ($name): passive trip $i at '$tt'" ;;
			critical)
				if [ -n "$crit" ]; then
					bad "${z##*/} ($name): a second critical trip ($i)"
				elif crit_grade "$tt" >/dev/null; then
					crit=$i critv=$tt
				else
					bad "${z##*/} ($name): critical trip $i at '$tt': not a temperature grade's (95, 105 or 125 C)"
				fi ;;
			esac
			i=$((i + 1))
		done
		[ -n "$pas" ] || bad "${z##*/} ($name): no passive trip at $(deg $PASSIVE_MC)"
		if [ -n "$crit" ]; then
			echo "TRIP ${z##*/} ($name): critical $(deg "$critv") ($(crit_grade "$critv") temperature grade)"
			[ -z "$first" ] || [ "$first" = "$critv" ] ||
				bad "${z##*/} ($name): critical trip $(deg "$critv"), the other zone's $(deg "$first"): one chip, one grade"
			first=$critv
			[ "$critv" -gt $PASSIVE_MC ] ||
				warn "${z##*/} ($name): critical trip $(deg "$critv") = the passive trip: this grade shuts down where the throttle starts"
		else
			bad "${z##*/} ($name): no critical trip"
		fi
		b=
		for k in "$z"/cdev[0-9]*; do
			case "${k##*/}" in *_*) continue ;; esac
			[ -L "$k" ] && [ -n "${cooler:-}" ] && [ "$(readlink -f "$k")" = "$(readlink -f "$THERM/$cooler")" ] || continue
			[ "$(rd "${k}_trip_point")" = "${pas:-x}" ] && b=1
		done
		[ -n "$b" ] || bad "${z##*/} ($name): ${cooler:-the CPU cooler} not bound to the passive trip"
		t=$(rd "$z/temp")
		case "$t" in ''|*[!0-9-]*) bad "${z##*/} ($name): temperature '$t' unreadable"; continue ;; esac
		echo "TEMP ${z##*/} ($name): $(deg "$t"), passive trip $(deg $PASSIVE_MC), margin $(deg $((PASSIVE_MC - t)))"
		[ "$t" -lt "$WARN_MC" ] || warn "${z##*/} ($name): $(deg "$t"), within 10 C of the passive trip"
	done
}

# Effective status of a device tree node under ROOT: it and every parent okay.
dt_enabled() {
	local n=$1 root=$2 s
	while :; do
		if [ -r "$n/status" ]; then
			s=$(tr -d '\0' < "$n/status")
			case "$s" in okay|ok) ;; *) return 1 ;; esac
		fi
		[ "${#n}" -gt "${#root}" ] || return 0
		n=${n%/*}
	done
}

# The data path's enabled device tree nodes, as "node compatible" lines (node
# as a resolved path: /proc/device-tree is a link).
rpm_nodes() {
	local f n c pat root
	root=$(readlink -f "$DT") && [ -d "$root" ] || return 0
	pat=$(for c in $RPM_COMPAT; do printf -- '-e %s ' "$c"; done)
	# shellcheck disable=SC2086
	find "$root" -name compatible -type f 2>/dev/null | while read -r f; do
		grep -qF $pat "$f" 2>/dev/null || continue
		n=${f%/compatible}
		for c in $(tr '\0' ' ' < "$f"); do
			case " $RPM_COMPAT " in
			*" $c "*) dt_enabled "$n" "$root" && echo "$n $c"; break ;;
			esac
		done
	done
}

# Every platform device with a device tree node, as "node device" lines.
rpm_map() {
	local d
	for d in "$SYS"/bus/platform/devices/*; do
		[ -e "$d/of_node" ] && echo "$(readlink -f "$d/of_node") $d"
	done
}

# The platform device of node $1 in map $2.
rpm_device() {
	local n d
	while read -r n d; do
		[ "$n" = "$1" ] && { echo "$d"; return 0; }
	done <<EOF
$2
EOF
	return 1
}

# Hold every present data-path device at power/control on (pm_runtime_forbid).
rpm_pin() {
	local n c d map
	map=$(rpm_map)
	rpm_nodes | while read -r n c; do
		d=$(rpm_device "$n" "$map") || continue
		[ "$(rd "$d/power/control")" = on ] && continue
		echo on > "$d/power/control" 2>/dev/null || echo "FAIL RPM ${d##*/} ($c): cannot set power/control on"
	done
}

# Every enabled data-path node: a bound device, control on, status active
# (unsupported for the DMA engines' k3-udma, which has no runtime PM).
check_rpm() {
	local n c d s ctl out map
	out=$(rpm_nodes)
	[ -n "$out" ] || { bad "runtime PM: no data-path node enabled in $DT"; return; }
	map=$(rpm_map)
	while read -r n c; do
		d=$(rpm_device "$n" "$map") || { bad "RPM ${n##*/} ($c): enabled in the device tree, no device"; continue; }
		[ -e "$d/driver" ] || { bad "RPM ${d##*/} ($c): no driver bound"; continue; }
		ctl=$(rd "$d/power/control")
		s=$(rd "$d/power/runtime_status")
		[ "$ctl" = on ] || bad "RPM ${d##*/} ($c): power/control '$ctl', not on: it may autosuspend"
		case " $RPM_NONE " in
		*" $c "*) case "$s" in active|unsupported) ;; *) bad "RPM ${d##*/} ($c): runtime_status '$s'" ;; esac ;;
		*) [ "$s" = active ] || bad "RPM ${d##*/} ($c): runtime_status '$s', not active" ;;
		esac
		echo "RPM ${d##*/} ($c): control ${ctl:-?}, ${s:-no status}"
	done <<EOF
$out
EOF
}

# The counters a frequency change or a throttle moves, as "key value" lines:
# policy0's transitions and its time below 1.4 GHz (must never grow), and
# each cooling device's transitions (the set must not change either).
counters() {
	local d f t rest
	echo "policy0.total_trans $(rd "$POL/stats/total_trans")"
	[ -r "$POL/stats/time_in_state" ] &&
		while read -r f t rest; do
			[ "$f" = $KHZ ] || echo "policy0.time_at_$f $t"
		done < "$POL/stats/time_in_state"
	for d in "$THERM"/cooling_device*; do
		[ -d "$d" ] || continue
		echo "${d##*/}.total_trans $(rd "$d/stats/total_trans")"
	done
}

# A counter set: "key value" lines, numeric values, no duplicate key,
# policy0.total_trans, a time below 1.4 GHz and a cooling device among them.
valid_counters() {
	local what=$1 text=$2 k v rest bad0=$fail
	[ -n "$text" ] || { bad "$what: empty"; return 1; }
	while read -r k v rest; do
		num "$v" && [ -z "$rest" ] || bad "$what: malformed line '$k $v $rest'"
	done <<EOF
$text
EOF
	k=$(echo "$text" | cut -d' ' -f1 | sort | uniq -d)
	[ -z "$k" ] || bad "$what: duplicate $(echo $k)"
	for k in policy0.total_trans 'policy0.time_at_' 'cooling_device'; do
		echo "$text" | grep -q "^$k" || bad "$what: no $k counter"
	done
	[ "$fail" = "$bad0" ]
}

# Every counter as the boot left it, both key sets equal.
check_since_boot() {
	local base now k v n f0=$fail
	if [ ! -f "$RUN/boot" ] || [ ! -r "$RUN/boot" ]; then
		bad "no boot counters ($RUN/boot): the boot pin did not run"
		return
	fi
	base=$(cat "$RUN/boot")
	now=$(counters)
	valid_counters "boot counters ($RUN/boot)" "$base" || return
	valid_counters "current counters" "$now" || return
	k=$( { echo "$base" | cut -d' ' -f1 | sort; echo "$now" | cut -d' ' -f1 | sort; } | sort | uniq -u)
	[ -z "$k" ] || bad "counter set changed since boot: $(echo $k)"
	while read -r k v; do
		n=$(echo "$now" | sed -n "s/^$k //p")
		[ -z "$n" ] || [ "$n" = "$v" ] && continue
		case "$k" in
		*.time_at_*) bad "${k%%.*}: $(mhz "${k##*time_at_}") used since boot (time_in_state $v -> $n)" ;;
		cooling_device*) bad "${k%%.*}: throttled since boot (total_trans $v -> $n)" ;;
		*) bad "${k%%.*}: frequency changed since boot (total_trans $v -> $n)" ;;
		esac
	done <<EOF
$base
EOF
	[ "$fail" != "$f0" ] || ok "no frequency change and no throttle since boot"
}

pin() {
	local p n top
	mkdir -p "$RUN" 2>/dev/null && [ -d "$RUN" ] && [ -w "$RUN" ] || bad "cannot use $RUN: no verdict, no boot counters"
	rm -f "$RUN/verdict" "$RUN/boot" "$RUN/boot.new" 2>/dev/null
	set -- "$CPU"/cpufreq/policy*
	[ -d "$1" ] || bad "no cpufreq policy: no cpufreq driver for the A53s"
	for p; do
		[ -d "$p" ] || continue
		n=${p##*/}
		top=$(rd "$p/cpuinfo_max_freq")
		[ "$top" = $KHZ ] ||
			bad "$n: top OPP ${top:-unknown} kHz, not $KHZ (the device tree lacks opp-1400000000, or the silicon is not speed grade T)"
		# the maximum first: the minimum may not pass it
		echo $KHZ > "$p/scaling_max_freq" 2>/dev/null || bad "$n: cannot write scaling_max_freq"
		echo $KHZ > "$p/scaling_min_freq" 2>/dev/null || bad "$n: cannot write scaling_min_freq"
	done
	check_cpus
	check_governors
	check_idle
	check_stats
	rpm_pin
	check_cooling
	check_thermal
	# the counters as the boot leaves them: written, committed, read back
	n=$(counters)
	valid_counters "boot counters" "$n"
	{ printf '%s\n' "$n" > "$RUN/boot.new" && mv -f "$RUN/boot.new" "$RUN/boot"; } 2>/dev/null ||
		bad "cannot write the boot counters to $RUN/boot"
	[ -f "$RUN/boot" ] && [ "$(cat "$RUN/boot" 2>/dev/null)" = "$n" ] || bad "the boot counters in $RUN/boot do not read back"
	return "$fail"
}

# MODE VERDICT-FILE OUTPUT RC: print OUTPUT, publish the verdict; on a FAIL,
# each reason in the kernel log at error level, whatever the run directory
# allows. Exits with the verdict.
publish() {
	local mode=$1 file=$2 out=$3 rc=$4 l
	printf '%s\n' "$out"
	printf '%s\n' "$out" | grep -q '^FAIL ' && rc=1
	if [ "$rc" = 0 ]; then
		{ printf '%s\n' "$out" > "$RUN/$mode.log" && echo PASS > "$RUN/$file" &&
			[ "$(cat "$RUN/$file")" = PASS ]; } 2>/dev/null && return 0
		out="FAIL cannot publish the $mode verdict in $RUN"
		echo "$out"
	fi
	{ printf '%s\n' "$out" > "$RUN/$mode.log"; echo "FAIL: $mode" > "$RUN/$file"; } 2>/dev/null
	printf '%s\n' "$out" | grep '^FAIL ' | while read -r l; do kmsg 3 "$mode: $l"; done
	return 1
}

check() {
	local v
	for v in verdict rpm-verdict; do
		case "$(rd "$RUN/$v")" in
		PASS) ok "boot $v: PASS" ;;
		'') bad "boot: no $RUN/$v" ;;
		*) bad "boot: $RUN/$v: $(rd "$RUN/$v")" ;;
		esac
	done
	check_cpus
	check_governors
	check_idle
	check_stats
	check_rpm
	check_cooling
	check_thermal
	check_since_boot
	[ "$fail" = 0 ] && ok "CPU locked at $(mhz $KHZ) on every CPU" && echo "RESULT: PASS" && return 0
	echo "RESULT: FAIL"
	return 1
}

watch() {
	local interval=10 count= i=0 off=0 hot=0 part=0 peak= line c f d s t n stop=0 slept=0 t0 t1
	while [ $# -gt 0 ]; do
		[ $# -ge 2 ] || { count=x; break; }
		case "$1" in
		--interval) interval=$2 ;;
		--count) count=$2 ;;
		*) count=x; break ;;
		esac
		shift 2
	done
	num "$interval" && num "$count" && [ "$count" -gt 0 ] || {
		echo "usage: $0 watch --count N [--interval S]: N > 0 samples, S >= 0 seconds" >&2; exit 2; }
	trap 'stop=1' INT TERM
	t0=$(date +%s)
	while [ "$i" -lt "$count" ] && [ "$stop" = 0 ]; do
		line="$(date +%s) $(cut -d' ' -f1 /proc/uptime 2>/dev/null)"
		n=0 s=0
		c=0
		while [ "$c" -lt "$NCPU" ]; do
			f=$(rd "$CPU/cpu$c/cpufreq/scaling_cur_freq")
			line="$line cpu$c=${f:-?}"
			c=$((c + 1))
			num "$f" || { s=1; continue; }
			[ "$f" = $KHZ ] || n=1
		done
		[ "$n" = 0 ] || off=$((off + 1))
		for name in $ZONES; do
			t=
			for d in "$THERM"/thermal_zone*; do
				[ "$(rd "$d/type")" = "$name" ] && t=$(rd "$d/temp")
			done
			line="$line $name=${t:-?}"
			case "$t" in ''|*[!0-9-]*) s=1; continue ;; esac
			[ -n "$peak" ] && [ "$peak" -ge "$t" ] || peak=$t
		done
		n=0 c=0
		for d in "$THERM"/cooling_device*; do
			[ -d "$d" ] || continue
			c=$((c + 1))
			f=$(rd "$d/cur_state")
			t=$(rd "$d/stats/total_trans")
			line="$line ${d##*/}=${f:-?}/${t:-?}"
			num "$f" && num "$t" || { s=1; continue; }
			[ "$f" = 0 ] && [ "$t" = 0 ] || n=1
		done
		[ "$c" -gt 0 ] || s=1
		[ "$n" = 0 ] || hot=$((hot + 1))
		[ "$s" = 0 ] || part=$((part + 1))
		echo "SAMPLE $line"
		i=$((i + 1))
		[ "$i" -lt "$count" ] || break
		sleep "$interval" || { [ "$stop" = 1 ] || slept=1; break; }
	done
	trap - INT TERM
	t1=$(date +%s)
	echo "SUMMARY samples $i of $count, from $t0 to $t1 ($((t1 - t0)) s), max temperature ${peak:+$(deg "$peak")}, samples off $(mhz $KHZ) $off, samples throttling $hot, samples incomplete $part"
	[ "$i" = "$count" ] || bad "interrupted after $i of $count samples: the soak is not covered"
	[ "$slept" = 0 ] || bad "sleep failed between samples"
	[ "$part" = 0 ] || bad "$part sample(s) with a CPU, zone or cooling device unreadable"
	[ "$off" = 0 ] || bad "$off sample(s) with a CPU off $(mhz $KHZ)"
	[ "$hot" = 0 ] || bad "$hot sample(s) with a cooling device throttling or throttled"
	# The check in a fresh shell: once a trap has run, BusyBox 1.38 ash's
	# read builtin blocks for good. One RESULT line, for the whole run.
	out=$(sh "$0" check 2>&1) || fail=1
	printf '%s\n' "$out" | sed '/^RESULT: /d'
	[ "$fail" = 0 ] && echo "RESULT: PASS" && return 0
	echo "RESULT: FAIL"
	return 1
}

case "${1:-}" in
pin)
	out=$(pin 2>&1)
	rc=$?
	if publish pin verdict "$out" "$rc"; then
		kmsg 5 "PASS: every CPU at $(mhz $KHZ), governor performance, min = max"
		exit 0
	fi
	kmsg 3 "FAIL: the CPU is not locked at $(mhz $KHZ) ($RUN/pin.log)"
	exit 1 ;;
rpm)
	out=$( (rpm_pin; check_rpm) 2>&1)
	rc=$?
	publish rpm rpm-verdict "$out" "$rc" && exit 0
	kmsg 3 "FAIL: the data path's runtime PM is not held on ($RUN/rpm.log)"
	exit 1 ;;
check) check ;;
watch) shift; watch "$@" ;;
*) echo "usage: $0 {pin|rpm|check|watch --count N [--interval S]}" >&2; exit 2 ;;
esac
