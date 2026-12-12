#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# Dynamic maps and the presentation time offset on a running 4x4 + CRF media
# path, between two bridges on a veth pair (tests/maps.py says what is graded).
# Bridge A (veth0) sends the 32-channel counting ramp of a simulated USB host
# as four AAF streams of 8, 8, 8 and 8 channels; bridge B (veth1), each
# STREAM_INPUT k bound to A's STREAM_OUTPUT k, records them to a WAV file.
# Once B's inputs are locked, maps.py edits A's output maps and B's input
# maps with every stream running, grades the recording, then sets one of A's
# outputs to another presentation time offset and reads it on the wire.
#
# Runs in a private user and network namespace (unshare -rn); no SCHED_FIFO.
#
# usage: run-netns-maps.sh <build dir>

set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
KIT=$(cd "$HERE/../../validation/pb2-tsn" && pwd)

if [ "${1:-}" != --inside ]; then
	B=$(realpath "${1:?usage: run-netns-maps.sh <build dir>}")
	exec unshare -rn sh "$0" --inside "$B"
fi
B=$2
TMP=$(mktemp -d)
DPA=/milan-dp-ma-$$; MDA=/milan-media-ma-$$
DPB=/milan-dp-mb-$$; MDB=/milan-media-mb-$$
PIDS=""
cleanup() {
	kill $PIDS 2>/dev/null || true
	wait 2>/dev/null || true
	rm -f "/dev/shm$DPA" "/dev/shm$MDA" "/dev/shm$DPB" "/dev/shm$MDB"
	rm -rf "$TMP"
}
trap cleanup EXIT

ip link set lo up
ip link add veth0 address 02:00:00:00:00:01 type veth peer name veth1 address 02:00:00:00:00:02
ip link set veth0 up
ip link set veth1 up
sleep 0.2

E="$HERE/../config/entity.conf"
grep -q '^talker_stream_sources=0x5$' "$E" || { echo "maps: the config is not the 4x4 + CRF model"; exit 1; }
# -n: a direct link, no MSRP bridge, so a settled sink does not wait for SRP
"$B/milan-ctrld" -i veth0 -e "$E" -g none -n -d "$DPA" -m "$MDA" -N "$TMP/a.bin" > "$TMP/ctrld-a.log" 2>&1 &
PIDS="$!"
"$B/milan-ctrld" -i veth1 -e "$E" -g none -n -d "$DPB" -m "$MDB" -N "$TMP/b.bin" > "$TMP/ctrld-b.log" 2>&1 &
PIDS="$PIDS $!"
# as run-netns-4x4.sh: a 50 ms PTO and loose bounds absorb the host's stalls
"$B/milan-mediad" -i veth0 -r talker,crfout -c 32 -t 8,8,8,8 -S 80 -P 0 -M 2400 -o 50000000 \
	-d "$DPA" -m "$MDA" > "$TMP/mediad-a.log" 2>&1 &
PIDS="$PIDS $!"
# -e 4 x PTO: the test's 50 ms PTO is far above Milan's 2 ms maximum, beyond the default window (2.126 ms)
"$B/milan-mediad" -i veth1 -r listener,crf -c 32 -l 8,8,8,8 -S -50 -W "$TMP/b.wav" -P 0 -o 50000000 -e 200000000 -Q 20000000 \
	-T 100000000 -d "$DPB" -m "$MDB" > "$TMP/mediad-b.log" 2>&1 &
MEDIAD_B=$!
PIDS="$PIDS $MEDIAD_B"

# a key of a bridge's milan-dp view, empty while its blocks are not there yet
field() { "$B/milan-dp" "$1" "$2" 2>/dev/null | sed -n "s/^$3=//p"; }
b_locked() { for k in "" 1 2 3; do printf %s "$(field "$DPB" "$MDB" "listener${k}_locked")"; done; }
i=0
while [ "$i" -lt 15 ] && [ "$(field "$DPA" "$MDA" talker3_active)" != 1 ]; do
	sleep 1; i=$((i + 1))
done
for k in 0 1 2 3; do
	python3 -I "$HERE/bind.py" veth0 020000fffe000002 020000fffe000001 "$k" "$k" > /dev/null
done
i=0
while [ "$i" -lt 30 ] && [ "$(b_locked)" != 1111 ]; do
	sleep 1; i=$((i + 1))
done
echo "[INFO] B's inputs locked: $(b_locked) after ${i} s"

if ! python3 -I "$HERE/maps.py" --a-mac 02:00:00:00:00:01 --b-mac 02:00:00:00:00:02 --milan-dp "$B/milan-dp" \
	--dp-a "$DPA" --media-a "$MDA" --dp-b "$DPB" --media-b "$MDB" --wav "$TMP/b.wav" --mediad-b "$MEDIAD_B" \
	--ramp-dir "$KIT"; then
	for f in "$TMP"/*.log; do echo "--- $f"; tail -40 "$f"; done
	exit 1
fi
