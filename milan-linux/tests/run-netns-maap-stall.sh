#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# MAAP's PROBEs keep their interval when the boot before them meets a slow
# medium. milan-ctrld boots on veth1 with no journal yet, preloaded with
# tests/slowsync.c so that each synced write takes STALL_US more: making the
# journal and the binding log costs two syncs before MAAP starts. Each is
# stalled 500 ms by default, keeping the boot longer than a PROBE interval.
# tests/maap-stall.py captures on veth0: every gap between PROBEs must be
# MAAP_PROBE_INTERVAL_BASE plus at most its variation, 500 to 600 ms (IEEE
# 1722-2016 B.3.4, Table B.7), +/-20 ms for the host. Twice: once on a medium
# of the host's speed, once stalled.
#
# usage: run-netns-maap-stall.sh <build dir> [stall_us]

set -e
HERE=$(cd "$(dirname "$0")" && pwd)

if [ "$1" != --inside ]; then
	B=$(realpath "${1:?usage: run-netns-maap-stall.sh <build dir> [stall_us]}")
	exec unshare -rn sh "$0" --inside "$B" "${2:-500000}"
fi
B=$2; STALL_US=$3
# a preload the loader cannot find is skipped with a warning: the stall would not happen
[ -f "$B/slowsync.so" ] || { echo "maap-stall: no $B/slowsync.so (make $B/slowsync.so)"; exit 1; }
TMP=$(mktemp -d)
DP=/milan-dp-ms-$$; MD=/milan-media-ms-$$
E="$HERE/../config/entity.conf"
trap 'rm -f "/dev/shm$DP" "/dev/shm$MD"; rm -rf "$TMP"' EXIT

ip link set lo up
ip link add veth0 address 02:00:00:00:00:01 type veth peer name veth1 address 02:00:00:00:00:02
ip link set veth0 up
ip link set veth1 up
sleep 0.2

fail=0
check() { if [ "$2" = 0 ]; then echo "[PASS] $1: $3"; else echo "[FAIL] $1: $3"; fail=1; fi; }
run() { # <journal> <env...>
	j=$1; shift
	python3 -I "$HERE/maap-stall.py" veth0 4.5 "$TMP/ctrld.log" -- env "$@" "$B/milan-ctrld" -i veth1 -e "$E" -g none \
		-n -d "$DP" -m "$MD" -N "$j"
}
check "MAAP: PROBE gaps 500 to 600 ms, a new journal on a medium of the host's speed" \
	"$(run "$TMP/a.bin" > "$TMP/a.out" 2>&1; echo $?)" "$(cat "$TMP/a.out")"
check "MAAP: PROBE gaps 500 to 600 ms, a new journal on a medium that takes $((STALL_US / 1000)) ms more for each synced write" \
	"$(run "$TMP/b.bin" LD_PRELOAD="$B/slowsync.so" SLOWSYNC_US="$STALL_US" > "$TMP/b.out" 2>&1; echo $?)" "$(cat "$TMP/b.out")"
# the stall did hold the boot: two syncs at least before MAAP's first PROBE
first=$(sed -n 's/.*first PROBE \([0-9]*\) ms.*/\1/p' "$TMP/b.out")
check "the stalled boot took two stalls at least before the first PROBE" \
	"$([ -n "$first" ] && [ "$first" -ge $((STALL_US * 2 / 1000)) ]; echo $?)" "first PROBE ${first:-none} ms after the start"

if [ "$fail" -ne 0 ]; then
	echo "--- milan-ctrld ---"; tail -30 "$TMP/ctrld.log"
	echo "maap-stall: FAIL"
	exit 1
fi
echo "maap-stall: PASS"
