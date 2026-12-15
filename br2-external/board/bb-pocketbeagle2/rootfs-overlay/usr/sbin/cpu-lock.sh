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
#     fixed at 0.85 V (res/tdm8-pb2/check-cpu-dtb.sh);
#   - this script, the first step of rcS: scaling_min_freq =
#     scaling_max_freq = 1400000 on every policy, verified. Nothing else in the
#     root file system writes cpufreq (validation/pb2-tsn/test-cpu-lock.py).
#
# The lower OPPs stay in the table for one user only: the thermal passive trip
# (95 C, step_wise) may still lower the clock as a last resort. A pinned
# scaling_min_freq does not stop it (cpufreq_verify_within_limits clamps the
# minimum to the cooling device's maximum). Any such throttle is a FAIL here.
#
# usage: cpu-lock.sh pin     the boot step: pin, verify, keep the boot's counters
#        cpu-lock.sh rpm     runtime PM on for the data path's devices (again
#                            after the modules load: McASP is a module)
#        cpu-lock.sh check   the board check: the lock now and since boot
#        cpu-lock.sh watch [--interval S] [--count N]
#                            a soak's sampler: one line per sample, then the
#                            maximum temperature and the check
# Exit 0 = PASS, 1 = FAIL (each FAIL line says what), 2 = usage.
# Desk tests only: CPULOCK_SYS (/sys), CPULOCK_RUN (/run/cpu-lock),
# CPULOCK_KMSG (/dev/kmsg) stand in for the board's.
set -u

KHZ=1400000
# a WARN, not a FAIL: 10 C below the passive trip
WARN_MC=85000
SYS=${CPULOCK_SYS:-/sys}
RUN=${CPULOCK_RUN:-/run/cpu-lock}
KMSG=${CPULOCK_KMSG:-/dev/kmsg}
CPU=$SYS/devices/system/cpu
THERM=$SYS/class/thermal
# The data path's devices, by device tree compatible: CPSW3G (its CPTS has
# no device of its own), McASP, the USB controllers (glue and DWC3 core),
# BCDMA and PKTDMA.
RPM_COMPAT='ti,am642-cpsw-nuss ti,j721e-cpts ti,am33xx-mcasp-audio ti,am62-usb snps,dwc3 ti,am64-dmss-bcdma ti,am64-dmss-pktdma'

fail=0
rd() { [ -r "$1" ] && head -n 1 "$1" 2>/dev/null; }
bad() { echo "FAIL $*"; fail=1; }
ok() { echo "PASS $*"; }
warn() { echo "WARN $*"; }
# The boot log: <3> err, <5> notice. Never blocks the boot.
kmsg() { [ -w "$KMSG" ] && echo "<$1>cpu-lock: $2" > "$KMSG" 2>/dev/null; return 0; }
mhz() { echo "$(( $1 / 1000 )) MHz"; }
deg() { echo "$(( $1 / 1000 )).$(( ($1 < 0 ? -$1 : $1) % 1000 / 100 )) C"; }

policies() { for p in "$CPU"/cpufreq/policy*; do [ -d "$p" ] && echo "$p"; done; }

# Every online CPU: governor performance, cur = min = max = 1.4 GHz.
check_cpus() {
	local c n online gov v hw any=0
	for c in "$CPU"/cpu[0-9]*; do
		[ -d "$c" ] || continue
		n=${c##*/}
		online=$(rd "$c/online")
		[ "${online:-1}" = 1 ] || { bad "$n: offline"; continue; }
		any=1
		[ -d "$c/cpufreq" ] || { bad "$n: no cpufreq policy"; continue; }
		gov=$(rd "$c/cpufreq/scaling_governor")
		[ "$gov" = performance ] || bad "$n: governor '${gov:-none}', not performance"
		for v in scaling_min_freq scaling_max_freq scaling_cur_freq; do
			[ "$(rd "$c/cpufreq/$v")" = $KHZ ] ||
				bad "$n: $v $(rd "$c/cpufreq/$v") kHz, not $KHZ"
		done
		# the clock's own rate, where the driver reads it back
		hw=$(rd "$c/cpufreq/cpuinfo_cur_freq")
		[ -z "$hw" ] || [ "$hw" = $KHZ ] || bad "$n: cpuinfo_cur_freq $hw kHz, not $KHZ"
	done
	[ "$any" = 1 ] || bad "no CPU in $CPU"
}

# The kernel offers the performance governor and no other.
check_governors() {
	local p g
	for p in $(policies); do
		g=$(rd "$p/scaling_available_governors")
		g=$(echo $g)
		[ "$g" = performance ] || bad "${p##*/}: governors '$g', not performance alone"
	done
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

# The counters a frequency change or a throttle moves, as "key value" lines.
counters() {
	local p d f t
	for p in $(policies); do
		echo "${p##*/}.total_trans $(rd "$p/stats/total_trans")"
		# time spent below 1.4 GHz: must never grow
		[ -r "$p/stats/time_in_state" ] &&
			while read -r f t; do
				[ "$f" = $KHZ ] || echo "${p##*/}.time_at_$f $t"
			done < "$p/stats/time_in_state"
	done
	for d in "$THERM"/cooling_device*; do
		[ -d "$d" ] || continue
		echo "${d##*/}.total_trans $(rd "$d/stats/total_trans")"
	done
}

# Statistics present (CONFIG_CPU_FREQ_STAT, CONFIG_THERMAL_STATISTICS).
check_stats() {
	local p d
	for p in $(policies); do
		[ -r "$p/stats/total_trans" ] || bad "${p##*/}: no stats/total_trans (CONFIG_CPU_FREQ_STAT)"
	done
	for d in "$THERM"/cooling_device*; do
		[ -d "$d" ] || continue
		[ -r "$d/stats/total_trans" ] || bad "${d##*/}: no stats/total_trans (CONFIG_THERMAL_STATISTICS)"
	done
}

# Cooling devices at state 0; thermal zones on, their temperature and margin.
check_thermal() {
	local z d t type mode trip i n=0 st
	for z in "$THERM"/thermal_zone*; do
		[ -d "$z" ] || continue
		n=1
		type=$(rd "$z/type")
		mode=$(rd "$z/mode")
		[ "${mode:-enabled}" = enabled ] ||
			bad "${z##*/} ($type): mode '$mode': the thermal protection is off"
		t=$(rd "$z/temp")
		trip=
		i=0
		while [ -r "$z/trip_point_${i}_type" ]; do
			[ "$(rd "$z/trip_point_${i}_type")" != passive ] || trip=$(rd "$z/trip_point_${i}_temp")
			i=$((i + 1))
		done
		case "$t" in
		''|*[!0-9-]*) bad "${z##*/} ($type): temperature unreadable"; continue ;;
		esac
		if [ -n "$trip" ]; then
			echo "TEMP ${z##*/} ($type): $(deg "$t"), passive trip $(deg "$trip"), margin $(deg $((trip - t)))"
		else
			bad "${z##*/} ($type): no passive trip: the last-resort protection is missing"
		fi
		[ "$t" -lt "$WARN_MC" ] || warn "${z##*/} ($type): $(deg "$t"), within 10 C of the passive trip"
	done
	[ "$n" = 1 ] || bad "no thermal zone: the last-resort protection is missing (CONFIG_K3_THERMAL)"
	for d in "$THERM"/cooling_device*; do
		[ -d "$d" ] || continue
		st=$(rd "$d/cur_state")
		[ "$st" = 0 ] || bad "${d##*/} ($(rd "$d/type")): cur_state ${st:-unreadable}: throttling now"
	done
}

# The data path's devices: runtime PM forbidden (power/control = on).
rpm_devices() {
	local d c
	for d in "$SYS"/bus/platform/devices/*; do
		[ -r "$d/of_node/compatible" ] || continue
		for c in $(tr '\0' ' ' < "$d/of_node/compatible"); do
			case " $RPM_COMPAT " in
			*" $c "*) echo "$d"; break ;;
			esac
		done
	done
}

rpm_pin() {
	local d
	for d in $(rpm_devices); do
		[ "$(rd "$d/power/control")" = on ] && continue
		echo on > "$d/power/control" 2>/dev/null || bad "${d##*/}: cannot set power/control on"
	done
}

check_rpm() {
	local d s n=0
	for d in $(rpm_devices); do
		n=$((n + 1))
		[ "$(rd "$d/power/control")" = on ] || bad "${d##*/}: power/control '$(rd "$d/power/control")', not on: it may autosuspend"
		s=$(rd "$d/power/runtime_status")
		case "$s" in
		active|unsupported|'') ;;
		*) bad "${d##*/}: runtime_status $s" ;;
		esac
	done
	[ "$n" -gt 0 ] || bad "runtime PM: none of the data path's devices found"
}

pin() {
	local p n top
	mkdir -p "$RUN"
	rm -f "$RUN/verdict" "$RUN/boot"
	[ -n "$(policies)" ] || bad "no cpufreq policy: no cpufreq driver for the A53s"
	for p in $(policies); do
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
	check_thermal
	# a throttle before the pin is one too
	counters > "$RUN/boot.new"
	while read -r k v; do
		case "$k" in
		cooling_device*.total_trans) [ "$v" = 0 ] || bad "$k $v: throttled before the pin" ;;
		esac
	done < "$RUN/boot.new"
	mv "$RUN/boot.new" "$RUN/boot"
}

# Every counter as the boot left it.
check_since_boot() {
	local k v now
	[ -r "$RUN/boot" ] || { bad "no boot counters ($RUN/boot): the boot pin did not run"; return; }
	counters > "$RUN/now"
	while read -r k v; do
		now=$(sed -n "s/^$k //p" "$RUN/now")
		[ "$now" = "$v" ] && continue
		case "$k" in
		*.time_at_*) bad "${k%%.*}: $(mhz "${k##*time_at_}") used since boot (time_in_state $v -> $now)" ;;
		cooling_device*) bad "${k%%.*}: throttled since boot (total_trans $v -> ${now:-gone})" ;;
		*) bad "${k%%.*}: frequency changed since boot (total_trans $v -> ${now:-gone})" ;;
		esac
	done < "$RUN/boot"
	rm -f "$RUN/now"
	[ "$fail" = 1 ] || ok "no frequency change and no throttle since boot"
}

check() {
	case "$(rd "$RUN/verdict")" in
	PASS) ok "boot pin: PASS" ;;
	'') bad "boot pin: no verdict ($RUN/verdict)" ;;
	*) bad "boot pin: $(rd "$RUN/verdict")" ;;
	esac
	check_cpus
	check_governors
	check_idle
	check_stats
	check_rpm
	check_thermal
	check_since_boot
	[ "$fail" = 0 ] && ok "CPU locked at $(mhz $KHZ) on every CPU" && echo "RESULT: PASS" && return 0
	echo "RESULT: FAIL"
	return 1
}

watch() {
	local interval=10 count=0 i=0 off=0 hot=0 peak= line c f d
	while [ $# -gt 0 ]; do
		case "$1" in
		--interval) interval=${2:?}; shift 2 ;;
		--count) count=${2:?}; shift 2 ;;
		*) echo "usage: $0 watch [--interval S] [--count N]" >&2; exit 2 ;;
		esac
	done
	trap 'count=$i' INT TERM
	while [ "$count" = 0 ] || [ "$i" -lt "$count" ]; do
		line="$(cut -d' ' -f1 /proc/uptime 2>/dev/null || echo -)"
		for c in "$CPU"/cpu[0-9]*; do
			f=$(rd "$c/cpufreq/scaling_cur_freq")
			[ -n "$f" ] || continue
			line="$line ${c##*/}=$f"
			[ "$f" = $KHZ ] || off=$((off + 1))
		done
		for d in "$THERM"/thermal_zone*; do
			[ -d "$d" ] || continue
			f=$(rd "$d/temp")
			line="$line $(rd "$d/type")=$f"
			case "$f" in ''|*[!0-9-]*) continue ;; esac
			[ -n "$peak" ] && [ "$peak" -ge "$f" ] || peak=$f
		done
		for d in "$THERM"/cooling_device*; do
			[ -d "$d" ] || continue
			f=$(rd "$d/cur_state")
			line="$line ${d##*/}=$f/$(rd "$d/stats/total_trans")"
			[ "$f" = 0 ] || hot=$((hot + 1))
		done
		echo "SAMPLE $line"
		i=$((i + 1))
		[ "$count" != 0 ] && [ "$i" -ge "$count" ] && break
		sleep "$interval"
	done
	trap - INT TERM
	echo "SUMMARY samples $i, max temperature ${peak:+$(deg "$peak")}, samples off $(mhz $KHZ) $off, samples throttling $hot"
	[ "$off" = 0 ] || bad "$off sample(s) with a CPU off $(mhz $KHZ)"
	[ "$hot" = 0 ] || bad "$hot sample(s) with a cooling device throttling"
	check
}

case "${1:-}" in
pin)
	mkdir -p "$RUN"
	pin > "$RUN/pin.log"
	cat "$RUN/pin.log"
	if [ "$fail" = 0 ]; then
		echo PASS > "$RUN/verdict"
		kmsg 5 "PASS: every CPU at $(mhz $KHZ), governor performance, min = max"
		exit 0
	fi
	echo "FAIL: the CPU is not locked at $(mhz $KHZ)" > "$RUN/verdict"
	# loud: each reason in the kernel log too, at error level
	grep '^FAIL ' "$RUN/pin.log" | while read -r l; do kmsg 3 "$l"; done
	kmsg 3 "FAIL: the CPU is not locked at $(mhz $KHZ) ($RUN/pin.log)"
	exit 1 ;;
rpm) rpm_pin; exit "$fail" ;;
check) check ;;
watch) shift; watch "$@" ;;
*) echo "usage: $0 {pin|rpm|check|watch [--interval S] [--count N]}" >&2; exit 2 ;;
esac
