#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# The round trip USB -> Milan -> USB through a looping peer, on the host, at
# the board's 32 USB channels each way: what the board's tests do with a peer
# that plays its inputs back to the network. Bridge A (veth0): its simulated
# USB host, 80 ppm fast, plays the 32-channel counting ramp and records what
# A's inputs play. Bridge B (veth1), 50 ppm slow, loops (milan-mediad -K):
# its simulated host plays back what it records. A controller binds B's
# STREAM_INPUTs 0..4 to A's STREAM_OUTPUTs of the same index, and A's inputs
# to B's outputs. A's recording must be the ramp bit for bit, after the loop's
# latency: A's talkers, B's listeners and playout, B's talkers, A's listeners
# and playout, every channel at its place.
#
# By default both bridges run a 50 ms PTO and 20 ms playout queues, which
# absorb the host's stalls. With `milan`, both run as the boards do: Milan's
# 2 ms PTO, and 0.5 ms queues under it (the playout asks for samples that far
# ahead of their presentation, so a queue longer than the PTO finds nothing,
# and a listener takes no stream more than 4 PTOs early). Then the peer's loop
# has no slack but its simulated host's own record-to-playback delay (-k,
# LOOP_MS, 20 ms by default): it must never run dry, and must keep at least
# 10 ms of slack across the window (its log, read by SIGUSR1), half the default
# delay; the queue alone keeps about 0.5 ms, so a delay of 0 fails. The peer's
# playout, which feeds the loop, must have no underrun or jump in the window.
#
# Runs in a private user and network namespace (unshare -rn); no SCHED_FIFO.
#
# usage: [LOOP_MS=N] run-netns-roundtrip.sh <build dir> [seconds] [milan]

set -e
HERE=$(cd "$(dirname "$0")" && pwd)
KIT=$(cd "$HERE/../../validation/pb2-tsn" && pwd)

if [ "$1" != --inside ]; then
	B=$(realpath "${1:?usage: run-netns-roundtrip.sh <build dir> [seconds] [milan]}")
	exec unshare -rn sh "$0" --inside "$B" "${2:-10}" "${3:-}"
fi
B=$2; SECS=$3; MODE=$4
# both bridges' talker PTO and playout queue (ns), and the peer's loop delay (ms)
if [ "$MODE" = milan ]; then
	PTO=2000000; QUEUE=500000; LOOP_MS=${LOOP_MS:-20}; EARLY=0
else
	# -e 4 x PTO: 50 ms is far above Milan's 2 ms maximum, beyond the default window (2.126 ms)
	PTO=50000000; QUEUE=20000000; LOOP_MS=0; EARLY=200000000
fi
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
# the mode's PTO and queues (above); a 2400-frame drop level and a 100 ms
# interruption threshold absorb the host's stalls, as in run-netns-listener.sh
"$B/milan-mediad" -i veth0 -c 32 -t 8,8,8,8 -l 8,8,8,8 -S 80 -W "$TMP/a.wav" -P 0 -M 2400 -o "$PTO" \
	-e "$EARLY" -Q "$QUEUE" -T 100000000 -d "$DPA" -m "$MDA" > "$TMP/mediad-a.log" 2>&1 &
MEDIAD_A=$!
PIDS="$PIDS $MEDIAD_A"
"$B/milan-mediad" -i veth1 -K -k "$LOOP_MS" -c 32 -t 8,8,8,8 -l 8,8,8,8 -S -50 -P 0 -M 2400 -o "$PTO" -e "$EARLY" -Q "$QUEUE" \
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
	python3 -I "$HERE/bind.py" veth1 020000fffe000001 020000fffe000002 "$k" "$k" > /dev/null
done
for k in 0 1 2 3 4; do
	want=$(fb "source$k" | sed 's/stream_id:\([0-9a-f]*\).*/\1/')
	check "A's STREAM_INPUT $k settled on B's STREAM_OUTPUT $k" \
		"$(i=0; while [ $i -lt 25 ] && ! fa "sink$k" | grep -q "stream_id:$want.*listening:1"; do sleep 0.2; i=$((i+1)); done
		   fa "sink$k" | grep -q "stream_id:$want.*listening:1"; echo $?)" "$(fa "sink$k")"
done

i=0
while [ "$i" -lt 30 ] && [ "$(fa listener_locked)$(fa listener1_locked)$(fa listener2_locked)$(fa listener3_locked)" != 1111 ]; do
	sleep 1; i=$((i + 1))
done
echo "[INFO] A's inputs locked: $(fa listener_locked)$(fa listener1_locked)$(fa listener2_locked)$(fa listener3_locked) after ${i} s, B's: $(fb listener_locked)$(fb listener1_locked)$(fb listener2_locked)$(fb listener3_locked)"
# one read of the blocks per snapshot, timed (as run-netns-4x4.sh: separate reads stretched the window)
snap() { "$B/milan-dp" "$DPA" "$MDA" 2>/dev/null > "$1"; date +%s.%N; }
g() { sed -n "s/^$2=//p" "$1"; }
rows() { for k in 0 1 2 3; do for f in frames_rx seq_mismatch late_timestamp jumps stream_interrupted underruns; do
	printf '%s ' "$(g "$1" "$(key listener "$k" "$f")")"; done; done; }
# the peer's loop at both ends of the window: SIGUSR1 logs its "loop:" line, as
# every 10 s does, each line's minimum level being since the line before it; the
# window's lines are those after the first count, up to the second
loop_mark() { kill -USR1 "$MEDIAD_B"; sleep 0.3; grep -c "loop: " "$TMP/mediad-b.log" || true; }
loop_lines() { grep "loop: " "$TMP/mediad-b.log" | sed -n "$1,$2p"; }
# B's playout, which records into the loop
snap_b() { "$B/milan-dp" "$DPB" "$MDB" 2>/dev/null > "$1"; }
loop_n0=$(loop_mark)
snap_b "$TMP/dpb0"; t0=$(snap "$TMP/dp0"); sleep "$SECS"; t1=$(snap "$TMP/dp1"); snap_b "$TMP/dpb1"
loop_n1=$(loop_mark)
loop0=$(loop_lines "$loop_n0" "$loop_n0")
loop_window=$(loop_lines "$((loop_n0 + 1))" "$loop_n1")
loop1=$(echo "$loop_window" | tail -1)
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
	"$((c1 - c0)) PDUs in $SECS_MEASURED s, locked $(fa crf_locked), grid breaks $(fa crf_grid_breaks)"
if [ "$MODE" = milan ]; then
	silence() { echo "$1" | sed -n 's/.*| \([0-9]*\) frames of silence.*/\1/p'; }
	least=$(echo "$loop_window" | sed -n 's/.*at least \([0-9]*\) since.*/\1/p' | sort -n | head -1)
	check "the peer's loop never ran dry in the window" "$([ -n "$loop1" ] && [ "$(silence "$loop0")" = "$(silence "$loop1")" ]; echo $?)" \
		"$loop0 -> $loop1"
	check "the peer's loop kept at least 10 ms (480 frames) of slack all the window (its delay: ${LOOP_MS} ms)" \
		"$([ -n "$least" ] && [ "$least" -ge 480 ]; echo $?)" "at least ${least:-?} frames"
	# a stall of B's playout beyond its queue can leave the loop unfed for longer
	# than any delay: when this fails, a dry loop is the playout's, not the delay's
	bu0=$(g "$TMP/dpb0" playout_underruns); bu1=$(g "$TMP/dpb1" playout_underruns)
	bj0=$(g "$TMP/dpb0" playout_jumps); bj1=$(g "$TMP/dpb1" playout_jumps)
	check "the peer's playout had no underrun or jump in the window" "$([ "$bu0 $bj0" = "$bu1 $bj1" ]; echo $?)" \
		"underruns $bu0->$bu1 jumps $bj0->$bj1"
fi
check "CRF input locked on the 2 ms grid" "$([ "$(fa crf_locked)" = 1 ]; echo $?)" "step error max $(fa crf_step_err_max_ns) ns"

kill "$MEDIAD_A"
wait "$MEDIAD_A" 2>/dev/null || true
python3 -I - "$TMP/a.wav" "$TMP/tail.wav" "$((SECS - 1))" <<'PY'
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
echo "--- ramp-check of the last $((SECS - 1)) s of A's 32-channel recording, after the loop ---"
python3 -I "$KIT/ramp-check.py" "$TMP/tail.wav" --min-seconds "$((SECS - 2))" || fail=1

if [ "$fail" -ne 0 ]; then
	for f in "$TMP"/*.log; do echo "--- $f"; cat "$f"; done
	echo "roundtrip: FAIL"
	exit 1
fi
echo "roundtrip: PASS"
