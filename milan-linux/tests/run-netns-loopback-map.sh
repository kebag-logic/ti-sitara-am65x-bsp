#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# "Loopback 01" and "Loopback 02" mapped onto a talker stream (docs/usb-loopback-map.md),
# on one bridge that receives its own streams (the self-loop of run-netns-loop.sh):
#
#   1. a controller reads STREAM_PORT_OUTPUT 3's clusters: the stream's 8, then
#      on the SK-AM62B-P1 "Jack In", then "Loopback 01" and "Loopback 02", the
#      port's last two (the PocketBeagle 2: offsets 8 and 9; the SK: 9 and 10,
#      with its microphone (sk-mic, -j sim:0) or without (sk): a codec that is
#      missing leaves Jack In's cluster silent and moves no loopback cluster;
#      pb2-mic: the PocketBeagle 2's model with a microphone given all the same,
#      -j sim:0, which has no cluster of its own there and must never take the
#      loopback's offset 8)
#   2. it removes stream 3 channels 0 and 1's mappings and maps the two loopback
#      clusters there (ADD_AUDIO_MAPPINGS, Milan v1.2 5.4.2.27), read back with
#      GET_AUDIO_MAP and in the datapath block
#   3. the simulated USB host plays the counting ramp; the recording's
#      channels 25 and 26 (stream 3 channels 0 and 1, received back) must be the
#      host's channels 1 and 2 bit for bit, the loopback's latency (the 50 ms
#      PTO, 2400 frames) later than a channel sent straight, the same frames
#      the loopback returns on channels 33 and 34 (loopback_map.py)
#   4. the host stops playing for 3 s (AUDIO_SIM_HOST_PAUSE): the frames in
#      flight go out, then silence, no stale frame; and after it plays again,
#      step 3's relations hold again
#
# Runs in a private user and network namespace (unshare -rn); no SCHED_FIFO.
#
# usage: run-netns-loopback-map.sh <build dir> [pb2|pb2-mic|sk|sk-mic] [seconds]
#   pb2 (default), pb2-mic: a build of config/; sk, sk-mic: a build of config/sk-am62b

set -e
HERE=$(cd "$(dirname "$0")" && pwd)

if [ "$1" != --inside ]; then
	B=$(realpath "${1:?usage: run-netns-loopback-map.sh <build dir> [pb2|pb2-mic|sk|sk-mic] [seconds]}")
	exec timeout --kill-after=10s 240s unshare -rn sh "$0" --inside "$B" "${2:-pb2}" "${3:-6}"
fi
B=$2; MODEL=$3; SECS=$4
case "$MODEL" in
pb2) E="$HERE/../config/entity.conf"; LOOP_AT=8; JACK= ;;
pb2-mic) E="$HERE/../config/entity.conf"; LOOP_AT=8; JACK="-j sim:0" ;;
sk) E="$HERE/../config/sk-am62b/entity.conf"; LOOP_AT=9; JACK= ;;
sk-mic) E="$HERE/../config/sk-am62b/entity.conf"; LOOP_AT=9; JACK="-j sim:0" ;;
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

"$B/milan-ctrld" -i veth0 -e "$E" -g none -n -d "$DPB" -m "$MDB" -N "$TMP/j.bin" > "$TMP/ctrld.log" 2>&1 &
PIDS="$!"
# as run-netns-usb-loopback.sh: the test's 50 ms PTO, its windows and queue
AUDIO_SIM_HOST_PAUSE="$TMP/pause" "$B/milan-mediad" -i veth0 -X -c 32 -u 2 -t 8,8,8,8 -l 8,8,8,8 -S 80 \
	$JACK -W "$TMP/host.wav" -P 0 -M 2400 -o 50000000 -e 200000000 -Q 20000000 -T 100000000 -d "$DPB" -m "$MDB" \
	> "$TMP/mediad.log" 2>&1 &
MEDIAD=$!
PIDS="$PIDS $MEDIAD"
set +e
i=0
while [ "$i" -lt 30 ] && [ "$(fb playout_locked)" != 1 ]; do sleep 1; i=$((i + 1)); done
check "playout locked" "$([ "$(fb playout_locked)" = 1 ]; echo $?)" "after ${i} s"
grep -q "USB loopback: host channels 1..2, 2400 frames late, are the last 2 clusters of STREAM_PORT_OUTPUT 3" \
	"$TMP/mediad.log"
check "milan-mediad feeds the loopback's clusters" "$?" "$(grep -c 'USB loopback' "$TMP/mediad.log") lines"
if [ -n "$JACK" ]; then
	grep -q "jack in on sim:0: the cluster of STREAM_PORT_OUTPUT 3 past its 8 channels" "$TMP/mediad.log"
	check "the microphone's tap before the loopback's" "$?" "Jack In fed (-j sim:0)"
fi

# 1 and 2: the controller, on the far end of the pair
python3 -I - "$HERE" "$LOOP_AT" <<'PY'
import struct, sys
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import aecp, peer
at = int(sys.argv[2])
mac = bytes.fromhex("020000000001")
wire = peer.Wire("veth1", mac)
wire.control_only()
ctl = aecp.Controller(wire, mac, peer.mac_int(mac[:3] + b"\xff\xfe" + mac[3:]), (peer.CONTROLLER,))
out = aecp.D_STREAM_PORT_OUTPUT
fail = 0
def check(ok, what, detail):
    global fail
    print(f"[{'PASS' if ok else 'FAIL'}] {what}: {detail}")
    fail |= not ok
r = ctl.read(out, 3)
port = r["payload"][4:] if r is not None and r["status"] == aecp.SUCCESS else b""
n, base = (aecp.u16(port, 12), aecp.u16(port, 14)) if len(port) >= 16 else (0, 0)
names = []
for k in range(n):
    r = ctl.read(aecp.D_AUDIO_CLUSTER, base + k)
    names.append(aecp.cstr(r["payload"][8:72]) if r is not None and r["status"] == aecp.SUCCESS else None)
check(n == at + 2 and names[at:] == ["Loopback 01", "Loopback 02"],
      f"1 STREAM_PORT_OUTPUT 3: {at + 2} clusters, 'Loopback 01' and 'Loopback 02' its last two", str(names[8:]))
st = aecp.map_edit(ctl, aecp.REMOVE_AUDIO_MAPPINGS, out, 3, [(3, 0, 0, 0), (3, 1, 1, 0)])
st2 = aecp.map_edit(ctl, aecp.ADD_AUDIO_MAPPINGS, out, 3, [(3, 0, at, 0), (3, 1, at + 1, 0)])
rows = aecp.audio_map(ctl, out, 3) or []
check(st == aecp.SUCCESS and st2 == aecp.SUCCESS and {(3, 0, at, 0), (3, 1, at + 1, 0)} <= set(rows)
      and not {(3, 0, 0, 0), (3, 1, 1, 0)} & set(rows),
      "2 the loopback clusters mapped onto stream 3 channels 0 and 1, read back", f"{st} {st2} {rows}")
sys.exit(fail)
PY
[ $? = 0 ] || fail=1
sleep 1
map=$(fb output_map3)
check "2 the datapath block: the edited map and the port's clusters" \
	"$(echo " $map " | grep -q " 3.0>$LOOP_AT.0 " && echo " $map " | grep -q " 3.1>$((LOOP_AT + 1)).0 " &&
	   [ "$(fb output_clusters3)" = $((LOOP_AT + 2)) ]; echo $?)" "$map, clusters $(fb output_clusters3)"

# 3 and 4: the ramp mapped, the host stopped and started again
sleep $((SECS + 2))
touch "$TMP/pause"
sleep 3
rm -f "$TMP/pause"
sleep $((SECS + 3))
kill "$MEDIAD"
wait "$MEDIAD" 2>/dev/null
python3 -I "$HERE/loopback_map.py" "$TMP/host.wav" 32 24 23 2400 2400 "$SECS" || fail=1

if [ "$fail" -ne 0 ]; then
	for f in "$TMP"/*.log; do echo "--- $f"; cat "$f"; done
	echo "loopback-map ($MODEL): FAIL"
	exit 1
fi
echo "loopback-map ($MODEL): PASS"
