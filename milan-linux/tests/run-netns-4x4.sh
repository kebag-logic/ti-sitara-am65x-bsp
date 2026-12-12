#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# The 4x4 + CRF media path end to end on the host, between two bridges, at the
# board's 32 USB channels each way. Bridge A (veth0) talks: a simulated USB
# host 80 ppm fast plays the 32-channel counting ramp, which A sends as four
# AAF streams of 8, 8, 8 and 8 channels (STREAM_OUTPUT 0..3) and the CRF
# stream (STREAM_OUTPUT 4). A controller binds each of bridge B's
# STREAM_INPUTs 0..4 to the STREAM_OUTPUT of the same index. B plays the four
# AAF streams into one 32-channel playout to its own simulated host, 50 ppm
# slow, which records it.
#
# The recording must be the 32-channel ramp bit for bit: every sample carries
# its channel's index (ramplib.py), so a channel in the wrong stream, at the
# wrong offset, or a stream a frame off another, fails it. B's counters must
# show each AAF input at 8000 PDUs/s and the CRF input at 500/s, with no
# sequence error, late PDU, interruption or jump in the window. The counters
# GET_COUNTERS serves count each AVTPDU at those rates too: FRAMES_RX on B's
# inputs, FRAMES_TX on A's outputs.
#
# Runs in a private user and network namespace (unshare -rn); no SCHED_FIFO.
#
# usage: run-netns-4x4.sh <build dir> [seconds]

set -e
HERE=$(cd "$(dirname "$0")" && pwd)
KIT=$(cd "$HERE/../../validation/pb2-tsn" && pwd)

if [ "$1" != --inside ]; then
	B=$(realpath "${1:?usage: run-netns-4x4.sh <build dir> [seconds]}")
	exec unshare -rn sh "$0" --inside "$B" "${2:-10}"
fi
B=$2; SECS=$3
TMP=$(mktemp -d)
DPA=/milan-dp-4a-$$; MDA=/milan-media-4a-$$
DPB=/milan-dp-4b-$$; MDB=/milan-media-4b-$$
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
grep -q '^talker_stream_sources=0x5$' "$E" || { echo "4x4: the config is not the 4x4 + CRF model"; exit 1; }
# -n: a direct link, no MSRP bridge, so a settled sink does not wait for SRP
"$B/milan-ctrld" -i veth0 -e "$E" -g none -n -d "$DPA" -N "$TMP/a.bin" > "$TMP/ctrld-a.log" 2>&1 &
PIDS="$!"
"$B/milan-ctrld" -i veth1 -e "$E" -g none -n -d "$DPB" -N "$TMP/b.bin" > "$TMP/ctrld-b.log" 2>&1 &
PIDS="$PIDS $!"
# the host's stalls are absorbed by a 50 ms PTO and drop level and a 100 ms
# interruption threshold, as in run-netns-listener.sh
"$B/milan-mediad" -i veth0 -r talker,crfout -c 32 -t 8,8,8,8 -S 80 -P 0 -M 2400 -o 50000000 \
	-d "$DPA" -m "$MDA" > "$TMP/mediad-a.log" 2>&1 &
PIDS="$PIDS $!"
# -e 4 x PTO: the test's 50 ms PTO is far above Milan's 2 ms maximum, beyond the default window (2.126 ms)
"$B/milan-mediad" -i veth1 -r listener,crf -c 32 -l 8,8,8,8 -S -50 -W "$TMP/b.wav" -P 0 -o 50000000 -e 200000000 -Q 20000000 \
	-T 100000000 -d "$DPB" -m "$MDB" > "$TMP/mediad-b.log" 2>&1 &
MEDIAD_B=$!
PIDS="$PIDS $MEDIAD_B"

fail=0
# The status is compared as text: under set -e a "$(test; echo $?)" whose test
# fails exits before its echo and gives "", which is a FAIL too.
check() { if [ "$2" = 0 ]; then echo "[PASS] $1: $3"; else echo "[FAIL] $1: $3"; fail=1; fi; }
fa() { "$B/milan-dp" "$DPA" "$MDA" 2>/dev/null | sed -n "s/^$1=//p"; }
fb() { "$B/milan-dp" "$DPB" "$MDB" 2>/dev/null | sed -n "s/^$1=//p"; }
# stream k's key: talker_x / listener_x for 0, talker<k>_x / listener<k>_x after
key() { if [ "$2" -eq 0 ]; then echo "$1_$3"; else echo "$1$2_$3"; fi; }

i=0
while [ "$i" -lt 15 ] && [ "$(fa talker3_active)" != 1 ]; do sleep 1; i=$((i + 1)); done
check "A's four AAF talkers and its CRF talker streaming" \
	"$([ "$(fa talker_active)$(fa talker1_active)$(fa talker2_active)$(fa talker3_active)$(fa crftx_active)" = 11111 ]; echo $?)" \
	"after ${i} s"

for k in 0 1 2 3 4; do
	python3 -I "$HERE/bind.py" veth0 020000fffe000002 020000fffe000001 "$k" "$k" > /dev/null
done
for k in 0 1 2 3 4; do
	want=$(fa "source$k" | sed 's/stream_id:\([0-9a-f]*\).*/\1/')
	check "B's STREAM_INPUT $k settled on A's STREAM_OUTPUT $k" \
		"$(i=0; while [ $i -lt 25 ] && ! fb "sink$k" | grep -q "stream_id:$want.*listening:1"; do sleep 0.2; i=$((i+1)); done
		   fb "sink$k" | grep -q "stream_id:$want.*listening:1"; echo $?)" "$(fb "sink$k")"
done

i=0
while [ "$i" -lt 30 ] && [ "$(fb listener_locked)$(fb listener1_locked)$(fb listener2_locked)$(fb listener3_locked)$(fb playout_locked)" != 11111 ]; do
	sleep 1; i=$((i + 1))
done
echo "[INFO] B's inputs locked: $(fb listener_locked)$(fb listener1_locked)$(fb listener2_locked)$(fb listener3_locked) after ${i} s, playback pitch $(fb playout_pitch)"
# Stream lock describes CRF recovery; the USB feedback servo settles separately.
check "playback servo settled before measuring feedback" "$([ "$(fb playout_locked)" = 1 ]; echo $?)" "after ${i} s"
# one read of B's blocks per snapshot (and of A's, for its talkers' counters), timed: on a loaded host the
# 25 separate reads a snapshot once took stretched the window past SECS, and the rates read high (8100+/s)
snap() { "$B/milan-dp" "$DPB" "$MDB" 2>/dev/null > "$1"; "$B/milan-dp" "$DPA" "$MDA" 2>/dev/null > "$1.a"; date +%s.%N; }
# quadlet q of what GET_COUNTERS serves for a stream: milan-dp's "<stream>=valid:<v> binds:<n> <q0> ... <q11>"
served() { sed -n "s/^$2=//p" "$1" | awk -v q="$3" '{ print $(q + 3) }'; }
per_s() { awk -v a="$1" -v b="$2" -v s="$SECS_MEASURED" -v lo="$3" -v hi="$4" 'BEGIN { r = (b - a) / s; exit !(r > lo && r < hi) }'; echo $?; }
g() { sed -n "s/^$2=//p" "$1"; }
rows() { for k in 0 1 2 3; do for f in frames_rx seq_mismatch late_timestamp jumps stream_interrupted underruns; do
	printf '%s ' "$(g "$1" "$(key listener "$k" "$f")")"; done; done; }
t0=$(snap "$TMP/dp0")
p=$(python3 -I "$HERE/playout-pitch.py" "$B/milan-dp" "$DPB" "$MDB" "$SECS")
t1=$(snap "$TMP/dp1")
s0=$(rows "$TMP/dp0"); c0=$(g "$TMP/dp0" crf_pdus)
s1=$(rows "$TMP/dp1"); c1=$(g "$TMP/dp1" crf_pdus)
SECS_MEASURED=$(awk -v a="$t0" -v b="$t1" 'BEGIN { printf "%.3f", b - a }')
for k in 0 1 2 3; do
	set -- $s0; shift $((k * 6)); r0=$1 q0=$2 l0=$3 x0=$4 n0=$5 u0=$6
	set -- $s1; shift $((k * 6)); r1=$1 q1=$2 l1=$3 x1=$4 n1=$5 u1=$6
	check "input $k: FRAMES_RX at 8000/s" "$(awk -v a="$r0" -v b="$r1" -v s="$SECS_MEASURED" 'BEGIN { r = (b - a) / s; exit !(r > 7900 && r < 8100) }'; echo $?)" \
		"$((r1 - r0)) PDUs in $SECS_MEASURED s"
	check "input $k: no SEQ_NUM_MISMATCH, LATE_TIMESTAMP, STREAM_INTERRUPTED, jump or lost frame" \
		"$([ "$q0$l0$n0$x0$u0" = "$q1$l1$n1$x1$u1" ]; echo $?)" \
		"seq $q0->$q1 late $l0->$l1 interrupted $n0->$n1 jumps $x0->$x1 lost $u0->$u1"
done
check "CRF input at 500 PDUs/s" "$(awk -v a="$c0" -v b="$c1" -v s="$SECS_MEASURED" 'BEGIN { r = (b - a) / s; exit !(r > 490 && r < 510) }'; echo $?)" \
	"$((c1 - c0)) PDUs in $SECS_MEASURED s, locked $(fb crf_locked), grid breaks $(fb crf_grid_breaks)"
# GET_COUNTERS' FRAMES_RX and FRAMES_TX count each Stream Data AVTPDU (IEEE 1722.1-2021 Tables 7-157 and
# 7-159; the owner's ruling, milan-fpga #726), not one per observation interval: 8000/s at class A
for k in 0 1 2 3 4; do
	if [ "$k" -lt 4 ]; then lo=7900 hi=8100; else lo=490 hi=510; fi
	v0=$(served "$TMP/dp0" "milan_stream_input$k" 11); v1=$(served "$TMP/dp1" "milan_stream_input$k" 11)
	check "B's STREAM_INPUT $k: GET_COUNTERS FRAMES_RX one per AVTPDU" "$(per_s "$v0" "$v1" $lo $hi)" \
		"$((v1 - v0)) in $SECS_MEASURED s"
	v0=$(served "$TMP/dp0.a" "milan_stream_output$k" 4); v1=$(served "$TMP/dp1.a" "milan_stream_output$k" 4)
	check "A's STREAM_OUTPUT $k: GET_COUNTERS FRAMES_TX one per AVTPDU" "$(per_s "$v0" "$v1" $lo $hi)" \
		"$((v1 - v0)) in $SECS_MEASURED s"
done
check "CRF input locked on the 2 ms grid" "$([ "$(fb crf_locked)" = 1 ]; echo $?)" "step error max $(fb crf_step_err_max_ns) ns"
check "playback pitch cancels the host's -50 ppm" "$([ "${p:-0}" -ge 1000000 ] && [ "${p:-0}" -le 1000100 ]; echo $?)" \
	"window mean pitch $p (1000050 +/- 50 expected)"

kill "$MEDIAD_B"
wait "$MEDIAD_B" 2>/dev/null || true
python3 -I - "$TMP/b.wav" "$TMP/tail.wav" "$((SECS - 1))" <<'PY'
import struct, sys
src, dst, secs = sys.argv[1], sys.argv[2], int(sys.argv[3])
d = open(src, "rb").read()
ch, rate, bits = struct.unpack_from("<HIxxxxxxH", d, 22)
frame = ch * bits // 8
data = d[44:]
keep = data[len(data) - min(len(data) // frame, secs * rate) * frame:]
hdr = d[:40] + struct.pack("<I", len(keep))
hdr = hdr[:4] + struct.pack("<I", 36 + len(keep)) + hdr[8:]
open(dst, "wb").write(hdr + keep)
PY
echo "--- ramp-check of the last $((SECS - 1)) s of B's 32-channel recording ---"
python3 -I "$KIT/ramp-check.py" "$TMP/tail.wav" --min-seconds "$((SECS - 2))" || fail=1

if [ "$fail" -ne 0 ]; then
	for f in "$TMP"/*.log; do echo "--- $f"; cat "$f"; done
	echo "4x4: FAIL"
	exit 1
fi
echo "4x4: PASS"
