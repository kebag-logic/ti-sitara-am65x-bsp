#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# milan-ctrld's saved state summary at boot ends with the wall clock's state,
# read with adjtimex (the board has no RTC: syslog stamps its lines in 1970
# until NTP sets the clock): "synchronised" or "not synchronised" as the kernel
# says, and "state unknown" when the read fails, which tests/adjtimex_fail.c
# makes it do (EPERM). Private user and network namespace (unshare -rn).
#
# usage: run-netns-wallclock.sh <milan-ctrld> <adjtimex_fail.so> <entity.conf>

set -e
if [ "$1" != --inside ]; then
	exec unshare -rn sh "$0" --inside "$(realpath "$1")" "$(realpath "$2")" "$(realpath "$3")"
fi
CTRLD=$2; SHIM=$3; CONF=$4
TMP=$(mktemp -d)
DP=/milan-dp-wall-$$; MD=/milan-media-wall-$$
pid=
trap '[ -z "$pid" ] || kill "$pid" 2>/dev/null; rm -f "/dev/shm$DP" "/dev/shm$MD"; rm -rf "$TMP"' EXIT

ip link set lo up
ip link add veth0 type veth peer name veth1
ip link set veth0 up
ip link set veth1 up

# boot <name> [preload]: milan-ctrld's summary at boot, in $line
boot() {
	env ${2:+LD_PRELOAD=$2} "$CTRLD" -i veth1 -e "$CONF" -g none -n -d "$DP" -m "$MD" -N "$TMP/$1.bin" \
		> "$TMP/$1.log" 2>&1 &
	pid=$!
	i=0
	until line=$(grep 'saved state at boot' "$TMP/$1.log") || [ "$i" -ge 50 ]; do
		i=$((i + 1))
		sleep 0.1
	done
	kill "$pid" 2>/dev/null || :
	wait "$pid" || :
	pid=
}

fail=0
boot plain
case $line in
*", wall clock synchronised" | *", wall clock not synchronised")
	echo "PASS adjtimex read: ${line##*, }" ;;
*)
	echo "FAIL adjtimex read: the summary ends: ${line##*|}"; fail=1 ;;
esac
boot refused "$SHIM"
case $line in
*", wall clock state unknown")
	echo "PASS adjtimex refused: ${line##*, }" ;;
*)
	echo "FAIL adjtimex refused: the summary ends: ${line##*|}"; fail=1 ;;
esac
exit "$fail"
