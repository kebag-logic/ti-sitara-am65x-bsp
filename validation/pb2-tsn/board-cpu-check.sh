#!/bin/sh
# board-cpu-check.sh - the fixed 1.4 GHz's board check (no power steering), run ON the bridge
# after a boot of an image that carries the lock (4.0.4), as the bundle's other board checks are (BusyBox sh, root).
# It only reads.
#
#   1. the boot's steps: /run/cpu-lock/verdict (the pin) and rpm-verdict (runtime PM, after the modules) are PASS,
#      and the kernel log has "cpu-lock: PASS" and no "cpu-lock: FAIL"
#   2. now and since boot: cpu-lock.sh check (governor performance, cur = min = max = 1400000 kHz on every CPU,
#      performance the only governor, WFI only, the cpufreq transition counters and the time below 1.4 GHz as the boot
#      left them, every cooling device at state 0 and never moved, thermal zones on with a passive trip, temperature
#      and margin, every enabled data-path device bound with its runtime PM held on)
#   3. the image carries the lock: the booted device tree has opp-1400000000; cpu-lock.sh and S01cpu-lock installed
#      and executable, rcS runs S01cpu-lock
#
# usage: sh board-cpu-check.sh       (the bench: ssh bridge 'sh -s' < board-cpu-check.sh)
# Exit 0 = every check passed; 1 = one failed (each line says which). Any throttle, ever, is a FAIL.
# Desk test only: CPUCHECK_DT (the device tree root), CPUCHECK_ROOT (a root for /usr/sbin, /etc/init.d and /run),
# CPUCHECK_DMESG (a command printing the kernel log) stand in for the board's.
set -u
fail=0
pass() { echo "PASS $*"; }
bad() { echo "FAIL $*"; fail=1; }
DT=${CPUCHECK_DT:-/proc/device-tree}
R=${CPUCHECK_ROOT:-}
DMESG=${CPUCHECK_DMESG:-dmesg}

# 1. the boot's pin
for f in verdict rpm-verdict; do
	v=$(head -n 1 "$R/run/cpu-lock/$f" 2>/dev/null)
	[ "$v" = PASS ] && pass "1. the boot's $f: PASS" || bad "1. the boot's $f: ${v:-none ($R/run/cpu-lock/$f)}"
done
log=$($DMESG 2>/dev/null | grep 'cpu-lock: ')
echo "$log" | grep -q 'cpu-lock: PASS' && pass "1. kernel log: cpu-lock: PASS" ||
	bad "1. kernel log: no 'cpu-lock: PASS'"
if echo "$log" | grep -q 'cpu-lock: FAIL'; then
	bad "1. kernel log: $(echo "$log" | grep 'cpu-lock: FAIL' | head -n 3 | tr '\n' ' ')"
fi

# 2. now and since boot
if [ -x "$R/usr/sbin/cpu-lock.sh" ]; then
	out=$("$R/usr/sbin/cpu-lock.sh" check 2>&1) || fail=1
	echo "$out" | sed 's/^/2. /'
else
	bad "2. $R/usr/sbin/cpu-lock.sh missing or not executable"
fi

# 3. the image carries the lock
[ -d "$DT/opp-table/opp-1400000000" ] && pass "3. device tree: opp-1400000000" ||
	bad "3. device tree: no opp-table/opp-1400000000 (a stock or old tree booted?)"
[ -x "$R/etc/init.d/S01cpu-lock" ] && pass "3. S01cpu-lock installed" || bad "3. S01cpu-lock missing or not executable"
for a in start rpm; do
	grep -q "S01cpu-lock $a" "$R/etc/init.d/rcS" 2>/dev/null && pass "3. rcS runs S01cpu-lock $a" ||
		bad "3. rcS does not run S01cpu-lock $a"
done

[ "$fail" = 0 ] && echo "board-cpu-check: PASS" || echo "board-cpu-check: FAIL"
exit "$fail"
