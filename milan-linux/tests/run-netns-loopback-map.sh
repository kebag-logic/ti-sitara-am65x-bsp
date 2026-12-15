#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# The stream-port loopback (docs/avb-loopback.md), on one bridge that receives
# its own streams (the self-loop of run-netns-loop.sh):
#
#   1. a controller reads every stream port's clusters: "Loopback In 01" and
#      "Loopback In 02" the last two of every STREAM_PORT_INPUT, "Loopback Out
#      01" and "Loopback Out 02" the last two of every STREAM_PORT_OUTPUT (on
#      the SK-AM62B-P1 after the jack's, with its microphone (sk-mic, -j sim:0)
#      or without (sk); pb2-mic: the PocketBeagle 2's model with a microphone
#      given all the same, which has no cluster there and must take none of the
#      loopback's); none of them mapped at the first start
#   2. it maps Loopback Out 01 and 02 onto channels 6 and 7 of every
#      STREAM_OUTPUT, from that stream's own port (ADD_AUDIO_MAPPINGS, Milan
#      v1.2 5.4.2.27): with nothing mapped onto Loopback In they are silent
#   3. it maps a channel of a STREAM_INPUT onto Loopback In 01 and one of
#      another onto Loopback In 02, from every STREAM_PORT_INPUT in turn: the
#      simulated USB host plays the counting ramp, and the recording's channels
#      7 and 8 of every stream must be the mapped channels bit for bit, each
#      the loopback's 96 frames and one more presentation time offset (the
#      test's 50 ms, 2400 frames) after a channel sent straight, the same for
#      every port and every time; a mapping from another port onto a Loopback
#      In that is fed is refused, BAD_ARGUMENTS, and changes nothing; last,
#      Loopback In 02 moved to another channel of the same stream: silence
#      between the two, never a frame of the first after it
#   4. the stream that feeds Loopback In 01 is dropped on the wire: silence on
#      Loopback Out 01, while 02 goes on; let through again, 01 is back at the
#      same delay
#   5. the mappings onto Loopback In removed: silence
#   6. milan-ctrld stopped and started on its journal: every port's map as it
#      was, the loopback's included, and still one source for a Loopback In
#
# With race in place of 1 to 6:
#
#   7. 20 times, Loopback In 01 fed, then its mapping removed and Loopback Out
#      01 mapped at once, as a fast controller sends them: after the SUCCESS,
#      no frame of the removed source on the wire (loopback_map.py race)
#
# The host's recording has 32 channels: the loopback is no USB channel.
#
# Runs in a private user and network namespace (unshare -rn); no SCHED_FIFO.
#
# usage: run-netns-loopback-map.sh <build dir> [pb2|pb2-mic|sk|sk-mic] [seconds] [race]
#   pb2 (default), pb2-mic: a build of config/; sk, sk-mic: a build of config/sk-am62b

set -e
HERE=$(cd "$(dirname "$0")" && pwd)

if [ "$1" != --inside ]; then
	B=$(realpath "${1:?usage: run-netns-loopback-map.sh <build dir> [pb2|pb2-mic|sk|sk-mic] [seconds] [race]}")
	exec timeout --kill-after=10s 300s unshare -rn sh "$0" --inside "$B" "${2:-pb2}" "${3:-2}" "${4:-}"
fi
B=$2; MODEL=$3; SECS=$4; MODE=$5
case "$MODEL" in
pb2) E="$HERE/../config/entity.conf"; IN=10,10,10,10; OUT=10,10,10,10; JACK= ;;
pb2-mic) E="$HERE/../config/entity.conf"; IN=10,10,10,10; OUT=10,10,10,10; JACK="-j sim:0" ;;
sk) E="$HERE/../config/sk-am62b/entity.conf"; IN=10,10,10,12; OUT=10,10,10,11; JACK= ;;
sk-mic) E="$HERE/../config/sk-am62b/entity.conf"; IN=10,10,10,12; OUT=10,10,10,11; JACK="-j sim:0" ;;
*) echo "loopback-map: model $MODEL: pb2, pb2-mic, sk or sk-mic"; exit 2 ;;
esac
TMP=$(mktemp -d)
DPB=/milan-dp-loopmap-$$; MDB=/milan-media-loopmap-$$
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
# the streams straight back to veth0; the controller's untagged AECP is not mirrored
tc qdisc add dev veth1 ingress
tc filter add dev veth1 parent ffff: protocol 802.1Q matchall action mirred egress redirect dev veth1
sleep 0.2

grep -q '^talker_stream_sources=0x5$' "$E" || { echo "loopback-map: the config is not the 4x4 + CRF model"; exit 1; }

fail=0
check() { if [ "$2" = 0 ]; then echo "[PASS] $1: $3"; else echo "[FAIL] $1: $3"; fail=1; fi; }
fb() { "$B/milan-dp" "$DPB" "$MDB" 2>/dev/null | sed -n "s/^$1=//p"; }
ctrld() { "$B/milan-ctrld" -i veth0 -e "$E" -g none -n -d "$DPB" -m "$MDB" -N "$TMP/j.bin" >> "$TMP/ctrld.log" 2>&1 & }

ctrld
CTRLD=$!
PIDS="$CTRLD"
# as run-netns-loop.sh: the test's 50 ms PTO, its windows and queue
"$B/milan-mediad" -i veth0 -X -c 32 -t 8,8,8,8 -l 8,8,8,8 -S 80 \
	$JACK -W "$TMP/host.wav" -P 0 -M 2400 -o 50000000 -e 200000000 -Q 20000000 -T 100000000 -d "$DPB" -m "$MDB" \
	> "$TMP/mediad.log" 2>&1 &
MEDIAD=$!
PIDS="$PIDS $MEDIAD"
set +e
i=0
while [ "$i" -lt 30 ] && [ "$(fb listener_locked)$(fb listener1_locked)$(fb listener2_locked)$(fb listener3_locked)$(fb playout_locked)" != 11111 ]; do
	sleep 1; i=$((i + 1))
done
check "the four inputs and the playout locked" \
	"$([ "$(fb listener_locked)$(fb listener1_locked)$(fb listener2_locked)$(fb listener3_locked)$(fb playout_locked)" = 11111 ]; echo $?)" \
	"after ${i} s"
grep -q "loopback: the last 2 clusters of every STREAM_PORT_INPUT (Loopback In) to the last 2 of every STREAM_PORT_OUTPUT (Loopback Out), as mapped, 96 frames after" \
	"$TMP/mediad.log"
check "milan-mediad runs the loopback" "$?" "$(grep -c 'loopback:' "$TMP/mediad.log") lines"
if [ -n "$JACK" ]; then
	grep -q "jack in on sim:0: the cluster of STREAM_PORT_OUTPUT 3 past its 8 channels" "$TMP/mediad.log"
	check "the microphone's tap beside the loopback's" "$?" "Jack In fed (-j sim:0)"
fi

if [ "$MODE" = race ]; then
	python3 -I "$HERE/loopback_map.py" race 20 || fail=1
	if [ "$fail" -ne 0 ]; then
		for f in "$TMP"/*.log; do echo "--- $f"; tail -n 60 "$f"; done
		echo "loopback-map race ($MODEL): FAIL"
		exit 1
	fi
	echo "loopback-map race ($MODEL): PASS"
	exit 0
fi

# 1 to 5: the controller, on the far end of the pair, while the host plays and records
python3 -I "$HERE/loopback_map.py" drive "$B/milan-dp" "$DPB" "$MDB" "$TMP/plan.json" "$SECS" "$IN" "$OUT" || fail=1
kill "$MEDIAD"
wait "$MEDIAD" 2>/dev/null
# the loopback's 96 frames and the 50 ms presentation time offset
python3 -I "$HERE/loopback_map.py" grade "$TMP/host.wav" "$TMP/plan.json" $((96 + 2400)) || fail=1
late=$(sed -n 's/.*loopback | in 01 frames [0-9]* late \([0-9]*\) .* in 02 frames [0-9]* late \([0-9]*\) .*/\1 \2/p' \
	"$TMP/mediad.log" | tail -n 1)
check "no frame reached the loopback after its turn" "$([ "$late" = "0 0" ]; echo $?)" \
	"$(grep 'loopback |' "$TMP/mediad.log" | tail -n 1 | sed 's/.*loopback | //')"

# 6: the maps in the journal
python3 -I "$HERE/loopback_map.py" persist "$TMP/maps.json" || fail=1
kill "$CTRLD"
wait "$CTRLD" 2>/dev/null
ctrld
PIDS="$!"
sleep 1
python3 -I "$HERE/loopback_map.py" restored "$TMP/maps.json" || fail=1

if [ "$fail" -ne 0 ]; then
	for f in "$TMP"/*.log; do echo "--- $f"; tail -n 60 "$f"; done
	echo "loopback-map ($MODEL): FAIL"
	exit 1
fi
echo "loopback-map ($MODEL): PASS"
