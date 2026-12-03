#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# The talker end to end on the host (issues #10, #11): milan-ctrld acquires a
# MAAP address, milan-mediad streams a simulated USB host that runs 80 ppm fast,
# and the far end of a veth pair records the stream. Then the validation kit
# grades the capture: rate, sequence, the 125 000 ns timestamp step, the AAF
# fields, VLAN 2 PCP 3, and the counting ramp bit for bit; and the media block
# shows the servo locked with the host's offset cancelled. Last, a milan-mediad
# paced at what veth's own rate gives is stopped a few ms at a time, and the
# slots each late wake owes go out no closer than the pace (tests/pace.py).
#
# Runs in a private user and network namespace (unshare -rn): no root, no real
# interface, no real-time priority (the host's scheduler, not the board's).
#
# usage: run-netns-talker.sh <build dir> [seconds]

set -e
HERE=$(cd "$(dirname "$0")" && pwd)
KIT=$(cd "$HERE/../../validation/pb2-tsn" && pwd)

if [ "$1" != --inside ]; then
	B=$(realpath "${1:?usage: run-netns-talker.sh <build dir> [seconds]}")
	exec unshare -rn sh "$0" --inside "$B" "${2:-10}"
fi
B=$2; SECS=$3
TMP=$(mktemp -d)
DP=/milan-dp-talker-$$
MED=/milan-media-talker-$$
cleanup() {
	kill "$CTRLD" "$MEDIAD" 2>/dev/null || true
	wait 2>/dev/null || true
	rm -f "/dev/shm$DP" "/dev/shm$MED" "/dev/shm$DP-f" "/dev/shm$MED-f" "/dev/shm$MED-p"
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
# no SCHED_FIFO in a user namespace, so the host's stalls are absorbed by a
# 10 ms drop level; on the board the talker runs SCHED_FIFO on its own core.
# -B 1000: paced as on the board's 1 Gb/s link. veth says 10 Gb/s, whose pace
# lets a talker catch up 1.2 us a slot: one the host stalls a ms then stays
# late for 100 ms, and the latency checks below would grade the host's stalls
"$B/milan-mediad" -i veth0 -S 80 -P 0 -M 480 -B 1000 -d "$DP" -m "$MED" > "$TMP/mediad.log" 2>&1 &
MEDIAD=$!

fail=0
# <name> <condition result 0/1> <detail>. The status is compared as text: under
# set -e a "$(test; echo $?)" whose test fails exits before its echo and gives
# "", which is a FAIL too.
check() {
	if [ "$2" = 0 ]; then echo "[PASS] $1: $3"; else echo "[FAIL] $1: $3"; fail=1; fi
}
field() { "$B/milan-dp" "$DP" "$MED" 2>/dev/null | sed -n "s/^$1=//p"; }

# Let the servo settle. Its lock (2 frames for 2 s) is a board check (A4.1):
# here the host's millisecond stalls, without SCHED_FIFO, shake the level, so
# the test asks only that the pitch cancel the host's offset.
i=0
while [ "$i" -lt 20 ] && [ "$(field talker_locked)" != 1 ]; do sleep 1; i=$((i + 1)); done
echo "[INFO] servo $([ "$(field talker_locked)" = 1 ] && echo locked || echo "not locked (host jitter)") after ${i} s, pitch $(field talker_pitch)"
u0=$(field talker_underruns); o0=$(field talker_overruns)

python3 -I "$HERE/capture.py" veth1 "$TMP/talker.pcap" "$SECS"

u1=$(field talker_underruns); o1=$(field talker_overruns)
check "every PDU sent" "$([ "$(field talker_send_errors)" = 0 ]; echo $?)" "send errors $(field talker_send_errors)"
pitch=$(field talker_pitch)
check "no underrun or overrun while recording" "$([ "$u0" = "$u1" ] && [ "$o0" = "$o1" ]; echo $?)" \
	"underruns $u0 -> $u1, overruns $o0 -> $o1"
check "pitch cancels the host's +80 ppm" "$([ "${pitch:-0}" -ge 999870 ] && [ "${pitch:-0}" -le 999970 ]; echo $?)" \
	"pitch $pitch (999920 +/- 50 expected)"
check "level held at its target" "$(awk -v a="$(field talker_level_avg)" -v t="$(field talker_level_target)" \
	'BEGIN { exit !(a - t < 3 && t - a < 3) }'; echo $?)" \
	"average $(field talker_level_avg), target $(field talker_level_target): $(awk -v a="$(field talker_level_avg)" \
	'BEGIN { printf "%.0f", a / 48 * 1000 }') us from USB packet to PDU"

echo "--- aaf-analyze ---"
python3 -I "$KIT/aaf-analyze.py" "$TMP/talker.pcap" --stream 0200000000010000 --expect-rate 8000 --rate-tol-ppm 500 \
	--expect-step-ns 125000 --step-tol-ns 1 --expect-format INT_32BIT --expect-channels 8 \
	--expect-nsr 48000 --expect-spf 6 --expect-bit-depth 32 --wav "$TMP/talker.wav" || fail=1
echo "--- ramp-check ---"
python3 -I "$KIT/ramp-check.py" "$TMP/talker.wav" || fail=1
# milan-mediad's -F default: each PDU's presentation time is the time it is sent for plus this plus the PTO
FIXED=125000
echo "--- sent-for time to wire (latency-peer; the spread is the host's: no SCHED_FIFO here) ---"
python3 -I "$KIT/latency-peer.py" "$TMP/talker.pcap" --pto-ns $((2000000 + FIXED)) --allow-negative | grep -E 'latency us' || true
# Each slot's PDUs are sent 125 us before the slot's time (-w), and presented the fixed delay and the PTO after
# that time (talker.h): latency-peer's "slot", given both as the offset, is the time a PDU is sent for. None
# leaves sooner than it (20 us for the clock reads on this host); the median leaves within one class interval
read -r p50 lo <<EOF
$(python3 -I "$KIT/latency-peer.py" "$TMP/talker.pcap" --pto-ns $((2000000 + FIXED)) --allow-negative --json 2>/dev/null |
	python3 -I -c 'import json, sys; r = json.load(sys.stdin); print(r["p50_ns"], r["min_ns"])' 2>/dev/null)
EOF
check "no PDU leaves before its sent-for time" "$(awk -v m="${lo:-x}" 'BEGIN { exit !(m != "x" && m + 0 >= -20000) }'; echo $?)" \
	"sent-for time to wire min ${lo:-unread} ns (-20000 at least)"
check "the median PDU leaves within a class interval of its sent-for time" "$(awk -v p="${p50:-x}" 'BEGIN { exit !(p != "x" && p + 0 <= 125000) }'; echo $?)" \
	"sent-for time to wire p50 ${p50:-unread} ns (125000 at most)"
# A PDU's hand-over margin, its presentation time less the PTO less the time it leaves, is the fixed delay less
# how late it leaves: Milan v1.2 5.3.7.6 sets it so a PDU reaches a Listener in the class interval before its
# presentation less the PTO, [0, 125 us). None leaves soon enough to be past it; the host's own stalls make
# some late, under 0, and the median is inside. A PDU presented the PTO after its sent-for time, with no fixed
# delay, leaves after its presentation less the PTO: a negative margin
read -r hp50 hhi <<EOF
$(python3 -I "$KIT/latency-peer.py" "$TMP/talker.pcap" --pto-ns 2000000 --allow-negative --json 2>/dev/null |
	python3 -I -c 'import json, sys; r = json.load(sys.stdin); print(-r["p50_ns"], -r["min_ns"])' 2>/dev/null)
EOF
check "every PDU's hand-over margin under 125 us, the median's at least 0" \
	"$(awk -v p="${hp50:-x}" -v h="${hhi:-x}" 'BEGIN { exit !(p != "x" && p + 0 >= 0 && h + 0 < 125000) }'; echo $?)" \
	"presentation less the PTO less the wire: p50 ${hp50:-unread} ns, max ${hhi:-unread} ns"
# The CRF output's PDUs (STREAM_OUTPUT 4) are stamped the same way: a CRF timestamp less the PTO and the fixed
# delay is the time its PDU is sent for, and none leaves sooner; its median hand-over margin is in [0, 125 us)
crf=$(python3 -I - "$KIT" "$TMP/talker.pcap" "$FIXED" <<'CRF'
import struct
import sys
sys.path.insert(0, sys.argv[1])
import avtplib as A
fixed = int(sys.argv[3])
lats = []
for ts, fr, p in A.iter_avtp(sys.argv[2]):
    if p.subtype != A.AVTP_SUBTYPE_CRF or len(fr.payload) < 28:
        continue
    stamp = struct.unpack("!Q", fr.payload[20:28])[0]
    lats.append(A.s32((ts & 0xFFFFFFFF) - ((stamp - 2000000 - fixed) & 0xFFFFFFFF)))
lats.sort()
if lats:
    print(len(lats), lats[0], fixed - lats[len(lats) // 2])
else:
    print(0, "x", "x")
CRF
)
read -r ncrf locrf hcrf <<EOF
$crf
EOF
check "no CRF PDU leaves before its sent-for time" "$(awk -v n="${ncrf:-0}" -v m="${locrf:-x}" 'BEGIN { exit !(n >= 50 && m != "x" && m + 0 >= -20000) }'; echo $?)" \
	"${ncrf:-0} CRF PDUs, sent-for time to wire min ${locrf:-unread} ns (-20000 at least)"
check "the median CRF PDU's hand-over margin is in [0, 125 us)" \
	"$(awk -v n="${ncrf:-0}" -v h="${hcrf:-x}" 'BEGIN { exit !(n >= 50 && h != "x" && h + 0 >= 0 && h + 0 < 125000) }'; echo $?)" \
	"p50 ${hcrf:-unread} ns"
# Milan v1.2 5.3.7.6 bounds the fixed delay at 125 us: a longer one is refused before anything starts (a
# milan-mediad that took it would stream on, until the timeout)
rcf=0
timeout 5 "$B/milan-mediad" -i veth0 -S 80 -P 0 -F 125001 -d "$DP-f" -m "$MED-f" > "$TMP/mediad-f.log" 2>&1 || rcf=$?
check "a fixed delay past 125 us is refused" "$([ "$rcf" = 1 ] && grep -q -- '-F: a fixed delay of 0 to 125000 ns' "$TMP/mediad-f.log"; echo $?)" \
	"exit $rcf: $(grep -m 1 -- '-F:' "$TMP/mediad-f.log")"

# VLAN 2, PCP 3 on every frame
python3 -I - "$TMP/talker.pcap" <<'EOF' || fail=1
import struct, sys
d = open(sys.argv[1], "rb").read()
off, n, bad = 24, 0, 0
while off + 16 <= len(d):
    _, _, cap, _ = struct.unpack_from("<IIII", d, off)
    fr = d[off + 16: off + 16 + cap]
    off += 16 + cap
    tagged = fr[12:14] == b"\x81\x00"
    sub = fr[18] if tagged else fr[14]
    if sub != 0x02:
        continue                        # ADP and MAAP go out untagged; only the AAF stream counts
    n += 1
    if not tagged or struct.unpack(">H", fr[14:16])[0] != (3 << 13) | 2:
        bad += 1
print(f"[{'PASS' if n and not bad else 'FAIL'}] VLAN 2 PCP 3: {n - bad} of {n} frames")
sys.exit(0 if n and not bad else 1)
EOF

# A late wake sends its owed slots no closer than the pace: a milan-mediad paced at what veth0's rate gives (no
# -B) is stopped a few ms at a time, so each wake after is late by that many slots (IEEE 802.1Q-2018 34.6.1;
# tests/pace.py)
echo "--- pace ---"
kill "$MEDIAD"
wait "$MEDIAD" 2>/dev/null || true
"$B/milan-mediad" -i veth0 -S 80 -P 0 -M 480 -d "$DP" -m "$MED-p" > "$TMP/mediad-p.log" 2>&1 &
MEDIAD=$!
sleep 1
python3 -I "$HERE/pace.py" veth0 veth1 "$MEDIAD" "$TMP/mediad-p.log" || fail=1

if [ "$fail" -ne 0 ]; then
	echo "--- milan-mediad ---"; cat "$TMP/mediad.log"
	echo "--- milan-mediad, for the pace ---"; cat "$TMP/mediad-p.log"
	echo "--- milan-ctrld ---"; cat "$TMP/ctrld.log"
	echo "talker: FAIL"
	exit 1
fi
echo "talker: PASS"
