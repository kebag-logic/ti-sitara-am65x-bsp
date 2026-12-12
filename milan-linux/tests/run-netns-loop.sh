#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# The self-loop test (milan-mediad -X) on the host: one bridge receives its own
# four AAF streams and CRF stream, as a board does through its CPSW port's MAC
# loopback (milan-linux/README.md, the self-loop test). veth1 sends every
# VLAN-tagged frame veth0 sends, the streams, straight back (tc mirred). The
# untagged control frames are not mirrored, as the board's ALE drops a looped
# frame carrying its own MAC: MAAP would see its own probes as a conflict. A simulated USB host 80 ppm fast plays
# the 32-channel counting ramp, and the same bridge's playout records it. The
# recording must be the ramp bit for bit, every input at 8000 PDUs/s and the
# CRF input at 500/s, with no sequence error, late PDU, interruption or jump.
#
# Runs in a private user and network namespace (unshare -rn); no SCHED_FIFO.
#
# usage: run-netns-loop.sh <build dir> [seconds]

set -e
HERE=$(cd "$(dirname "$0")" && pwd)
KIT=$(cd "$HERE/../../validation/pb2-tsn" && pwd)

if [ "$1" != --inside ]; then
	B=$(realpath "${1:?usage: run-netns-loop.sh <build dir> [seconds]}")
	exec unshare -rn sh "$0" --inside "$B" "${2:-10}"
fi
B=$2; SECS=$3
TMP=$(mktemp -d)
DPB=/milan-dp-loop-$$; MDB=/milan-media-loop-$$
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
grep -q '^talker_stream_sources=0x5$' "$E" || { echo "loop: the config is not the 4x4 + CRF model"; exit 1; }
"$B/milan-ctrld" -i veth0 -e "$E" -g none -n -d "$DPB" -N "$TMP/b.bin" > "$TMP/ctrld.log" 2>&1 &
PIDS="$!"
# -e 4 x PTO: the test's 50 ms PTO is far above Milan's 2 ms maximum, beyond the default window (2.126 ms)
"$B/milan-mediad" -i veth0 -X -c 32 -t 8,8,8,8 -l 8,8,8,8 -S 80 -W "$TMP/b.wav" -P 0 -M 2400 -o 50000000 \
	-e 200000000 -Q 20000000 -T 100000000 -d "$DPB" -m "$MDB" > "$TMP/mediad.log" 2>&1 &
MEDIAD_B=$!
PIDS="$PIDS $MEDIAD_B"

fail=0
# The status is compared as text: under set -e a "$(test; echo $?)" whose test
# fails exits before its echo and gives "", which is a FAIL too.
check() { if [ "$2" = 0 ]; then echo "[PASS] $1: $3"; else echo "[FAIL] $1: $3"; fail=1; fi; }
fb() { "$B/milan-dp" "$DPB" "$MDB" 2>/dev/null | sed -n "s/^$1=//p"; }
key() { if [ "$2" -eq 0 ]; then echo "$1_$3"; else echo "$1$2_$3"; fi; }

i=0
while [ "$i" -lt 30 ] && [ "$(fb listener_locked)$(fb listener1_locked)$(fb listener2_locked)$(fb listener3_locked)$(fb playout_locked)" != 11111 ]; do
	sleep 1; i=$((i + 1))
done
echo "[INFO] inputs locked: $(fb listener_locked)$(fb listener1_locked)$(fb listener2_locked)$(fb listener3_locked) after ${i} s, capture pitch $(fb talker_pitch), playback pitch $(fb playout_pitch)"
# Stream lock describes CRF recovery; the USB feedback servo settles separately.
check "playback servo settled before measuring feedback" "$([ "$(fb playout_locked)" = 1 ]; echo $?)" "after ${i} s"
# one read of the blocks per snapshot, timed (as run-netns-4x4.sh: separate reads stretched the window)
snap() { "$B/milan-dp" "$DPB" "$MDB" 2>/dev/null > "$1"; date +%s.%N; }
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
check "CRF input locked on the 2 ms grid" "$([ "$(fb crf_locked)" = 1 ]; echo $?)" "step error max $(fb crf_step_err_max_ns) ns"
check "playback pitch cancels the host's +80 ppm" "$([ "${p:-0}" -ge 999870 ] && [ "${p:-0}" -le 999970 ]; echo $?)" \
	"window mean pitch $p (999920 +/- 50 expected)"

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
	echo "loop: FAIL"
	exit 1
fi
echo "loop: PASS"
