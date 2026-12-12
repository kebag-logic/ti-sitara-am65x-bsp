#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# The USB loopback (milan-mediad -u 2, loopback.h) on the host: a simulated USB
# host 80 ppm fast plays the 32-channel counting ramp and records 34 channels.
# Its channels 1 and 2 must come back on recorded channels 33 and 34 bit for
# bit, at one fixed offset (constant latency), with the 32 network channels
# unchanged:
#
#   streams  the self-loop of run-netns-loop.sh: the bridge receives its own
#            four AAF streams, so recorded channels 1..32 are the ramp, bit for
#            bit (ramp-check.py), beside the loopback;
#   idle     SRP runs and no peer registers a Listener, so no output streams
#            and no input is bound: channels 1..32 are silent, and the loopback
#            still carries the host's channels 1 and 2.
#
# Runs in a private user and network namespace (unshare -rn); no SCHED_FIFO.
#
# usage: run-netns-usb-loopback.sh <build dir> [seconds]

set -e
HERE=$(cd "$(dirname "$0")" && pwd)
KIT=$(cd "$HERE/../../validation/pb2-tsn" && pwd)

if [ "$1" != --inside ]; then
	B=$(realpath "${1:?usage: run-netns-usb-loopback.sh <build dir> [seconds]}")
	exec unshare -rn sh "$0" --inside "$B" "${2:-8}"
fi
B=$2; SECS=$3
TMP=$(mktemp -d)
DPB=/milan-dp-usbloop-$$; MDB=/milan-media-usbloop-$$
PIDS=
cleanup() {
	kill $PIDS 2>/dev/null || true
	wait 2>/dev/null || true
	rm -f "/dev/shm$DPB" "/dev/shm$MDB"
	rm -rf "$TMP"
}
trap cleanup EXIT

ip link set lo up
ip link add veth0 address 02:00:00:00:00:01 type veth peer name veth1 address 02:00:00:00:00:02
ip link set veth0 up
ip link set veth1 up
tc qdisc add dev veth1 ingress
tc filter add dev veth1 parent ffff: protocol 802.1Q matchall action mirred egress redirect dev veth1
sleep 0.2

E="$HERE/../config/entity.conf"
grep -q '^talker_stream_sources=0x5$' "$E" || { echo "usb-loopback: the config is not the 4x4 + CRF model"; exit 1; }

fail=0
check() { if [ "$2" = 0 ]; then echo "[PASS] $1: $3"; else echo "[FAIL] $1: $3"; fail=1; fi; }
fb() { "$B/milan-dp" "$DPB" "$MDB" 2>/dev/null | sed -n "s/^$1=//p"; }

# run PHASE CTRLD_ARGS: both daemons, SECS + 2 s of recording once settled, then
# the recording's checks
run() {
	phase=$1; shift
	rm -f "/dev/shm$DPB" "/dev/shm$MDB"
	"$B/milan-ctrld" -i veth0 -e "$E" -g none "$@" -d "$DPB" -N "$TMP/$phase.bin" > "$TMP/$phase-ctrld.log" 2>&1 &
	CTRLD=$!
	# as run-netns-loop.sh: the test's 50 ms PTO, its windows and queue
	"$B/milan-mediad" -i veth0 -X -c 32 -u 2 -t 8,8,8,8 -l 8,8,8,8 -S 80 -W "$TMP/$phase.wav" -P 0 -M 2400 \
		-o 50000000 -e 200000000 -Q 20000000 -T 100000000 -d "$DPB" -m "$MDB" > "$TMP/$phase-mediad.log" 2>&1 &
	MEDIAD=$!
	PIDS="$CTRLD $MEDIAD"
	i=0
	while [ "$i" -lt 30 ] && [ "$(fb playout_locked)" != 1 ]; do
		sleep 1; i=$((i + 1))
	done
	check "$phase: playout locked" "$([ "$(fb playout_locked)" = 1 ]; echo $?)" "after ${i} s, capture pitch $(fb talker_pitch), playback pitch $(fb playout_pitch)"
	sleep $((SECS + 2))
	tx=$(fb talker_frames_tx)
	locked=$(fb listener_locked)
	kill "$MEDIAD"
	wait "$MEDIAD" 2>/dev/null || true
	kill "$CTRLD"
	wait "$CTRLD" 2>/dev/null || true
	PIDS=
	grep -q "^.*USB loopback: host channels 1..2 back on its capture channels 33..34" "$TMP/$phase-mediad.log"
	check "$phase: milan-mediad runs the loopback" "$?" "$(grep -c 'usb loopback active' "$TMP/$phase-mediad.log") reports active"
}

set +e
run streams -n
check "streams: the outputs stream and input 0 locks" "$([ "${tx:-0}" -gt 0 ] && [ "$locked" = 1 ]; echo $?)" "talker 0 PDUs $tx, listener 0 locked $locked"
python3 -I "$HERE/usb_loopback.py" "$TMP/streams.wav" 32 2 "$SECS" --net-wav "$TMP/net.wav" || fail=1
echo "--- ramp-check of channels 1..32 of the last $SECS s ---"
python3 -I "$KIT/ramp-check.py" "$TMP/net.wav" --min-seconds "$((SECS - 1))" || fail=1

run idle
check "idle: no output streams, no input bound" "$([ "${tx:-0}" = 0 ] && [ "$locked" != 1 ]; echo $?)" "talker 0 PDUs ${tx:-0}, listener 0 locked ${locked:-0}"
python3 -I "$HERE/usb_loopback.py" "$TMP/idle.wav" 32 2 "$SECS" --net silent || fail=1

if [ "$fail" -ne 0 ]; then
	for f in "$TMP"/*.log; do echo "--- $f"; cat "$f"; done
	echo "usb-loopback: FAIL"
	exit 1
fi
echo "usb-loopback: PASS"
