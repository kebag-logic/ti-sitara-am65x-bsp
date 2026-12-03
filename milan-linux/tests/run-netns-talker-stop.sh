#!/bin/sh
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
# The talker stops at once when its destination is taken (Milan v1.2 4.3.3.1;
# the talker shutdown check): milan-ctrld acquires a MAAP range and milan-mediad
# streams to it; then the far end of a veth pair announces that range from a
# MAC that wins IEEE 1722-2016 B.3.6.4's compare_MAC, ROUNDS times, and
# maap-yield.py checks that no stream frame went to the lost range more than
# LIMIT_MS after the announce. milan-ctrld clears the destinations in the
# datapath block before it withdraws them from SRP, so the bound is the
# talker's: it re-reads the block within a slot of an update.
#
# Runs in a private user and network namespace (unshare -rn): no root, no real
# interface, no real-time priority (the host's scheduler, not the board's).
#
# usage: run-netns-talker-stop.sh <build dir> [rounds [limit_ms]]

set -e
HERE=$(cd "$(dirname "$0")" && pwd)

if [ "$1" != --inside ]; then
	B=$(realpath "${1:?usage: run-netns-talker-stop.sh <build dir> [rounds [limit_ms]]}")
	exec unshare -rn sh "$0" --inside "$B" "${2:-8}" "${3:-3}"
fi
B=$2; ROUNDS=$3; LIMIT_MS=$4
TMP=$(mktemp -d)
DP=/milan-dp-talker-stop-$$
MED=/milan-media-talker-stop-$$
cleanup() {
	kill "$CTRLD" "$MEDIAD" 2>/dev/null || true
	wait 2>/dev/null || true
	rm -f "/dev/shm$DP" "/dev/shm$MED"
	rm -rf "$TMP"
}
trap cleanup EXIT

ip link set lo up
ip link add veth0 address 02:00:00:00:00:01 type veth peer name veth1 address 02:00:00:00:00:02
ip link set veth0 up
ip link set veth1 up
sleep 0.2

# -n: no SRP peer on the pair, so the talker streams without a registered Listener
"$B/milan-ctrld" -i veth0 -e "$HERE/../config/entity.conf" -g none -n -d "$DP" -N "$TMP/journal.bin" > "$TMP/ctrld.log" 2>&1 &
CTRLD=$!
"$B/milan-mediad" -i veth0 -S 0 -P 0 -M 480 -d "$DP" -m "$MED" > "$TMP/mediad.log" 2>&1 &
MEDIAD=$!

field() { "$B/milan-dp" "$DP" "$MED" 2>/dev/null | sed -n "s/^$1=//p"; }
i=0
while [ "$i" -lt 20 ] && [ "$(field maap_valid)" != 1 ]; do sleep 1; i=$((i + 1)); done
if [ "$(field maap_valid)" != 1 ]; then
	echo "[FAIL] talker stop: milan-ctrld acquired no MAAP range in 20 s"
	cat "$TMP/ctrld.log"
	exit 1
fi

if python3 -I "$HERE/maap-yield.py" veth1 "$(field maap_base)" "$(field maap_count)" "$ROUNDS" "$LIMIT_MS"; then
	echo "[PASS] talker stop: no frame to a lost MAAP range more than $LIMIT_MS ms after it was taken, in $ROUNDS rounds"
else
	echo "[FAIL] talker stop: frames to a lost MAAP range more than $LIMIT_MS ms after it was taken"
	tail -n 20 "$TMP/ctrld.log" "$TMP/mediad.log"
	exit 1
fi
