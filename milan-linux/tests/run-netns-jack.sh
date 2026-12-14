#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# The SK-AM62B-P1's headphone jack on a running media path, between two bridges
# of the SK model on a veth pair (tests/jack.py says what is graded):
#   1. milan-ctrld's cluster names (-C, docs/usb-names.md): the SK model's 69,
#      "Jack Out L" and "Jack Out R" after the 32 inputs' and before the 32
#      outputs', "Jack In" after the outputs', then the USB loopback's
#      "Loopback 01" and "Loopback 02"
#   2. bridge A (veth0) sends the 32-channel counting ramp of a simulated USB
#      host as four AAF streams of 8 channels; bridge B (veth1), each
#      STREAM_INPUT k bound to A's STREAM_OUTPUT k, plays the jack's clusters of
#      its STREAM_PORT_INPUT 3 into a simulated codec whose crystal runs JPPM
#      off gPTP and whose path holds JLAT us past its buffer (milan-mediad
#      -j sim:JPPM+JLAT:WAV); jack.py maps two stream channels to the jack,
#      grades the codec's recording, and unmaps them
#
# Runs in a private user and network namespace (unshare -rn); no SCHED_FIFO.
#
# usage: run-netns-jack.sh <build dir of the SK model (make CFG=config/sk-am62b)>
#        (KEEP=DIR keeps the logs and the codec's recording there)

set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
JPPM=${JPPM:-150}                       # the simulated codec's crystal against gPTP
# the codec path's fixed latency past its PCM buffer: the SK-AM62B-P1's
# reports about 1.1 ms, more than the 1 ms presentation error that places a
# playout again
JLAT=${JLAT:-1100}

if [ "${1:-}" != --inside ]; then
	B=$(realpath "${1:?usage: run-netns-jack.sh <build dir>}")
	exec timeout --kill-after=10s 180s unshare -rn sh "$0" --inside "$B"
fi
B=$2
TMP=$(mktemp -d)
DPA=/milan-dp-ja-$$; MDA=/milan-media-ja-$$
DPB=/milan-dp-jb-$$; MDB=/milan-media-jb-$$
PIDS=""
cleanup() {
	kill $PIDS 2>/dev/null || true
	wait 2>/dev/null || true
	[ -z "${KEEP:-}" ] || cp "$TMP"/*.log "$TMP"/*.wav "$KEEP"/ 2>/dev/null || true
	rm -f "/dev/shm$DPA" "/dev/shm$MDA" "/dev/shm$DPB" "/dev/shm$MDB"
	rm -rf "$TMP"
}
trap cleanup EXIT

ip link set lo up
ip link add veth0 address 02:00:00:00:00:01 type veth peer name veth1 address 02:00:00:00:00:02
ip link set veth0 up
ip link set veth1 up
sleep 0.2

E="$HERE/../config/sk-am62b/entity.conf"
grep -q '^entity_model_id=0x024B4C534B000103$' "$E" || { echo "jack: $E is not the SK model"; exit 1; }
fail=0
check() { if [ "$2" = 0 ]; then echo "[PASS] $1: $3"; else echo "[FAIL] $1: $3"; fail=1; fi; }

# -n: a direct link, no MSRP bridge, so a settled sink does not wait for SRP
"$B/milan-ctrld" -i veth0 -e "$E" -g none -n -d "$DPA" -m "$MDA" -N "$TMP/a.bin" > "$TMP/ctrld-a.log" 2>&1 &
PIDS="$!"
"$B/milan-ctrld" -i veth1 -e "$E" -g none -n -d "$DPB" -m "$MDB" -N "$TMP/b.bin" -C "$TMP/cluster-names" \
	> "$TMP/ctrld-b.log" 2>&1 &
PIDS="$PIDS $!"

{
	n=1; while [ $n -le 32 ]; do printf 'AVB In %02u\n' $n; n=$((n + 1)); done
	printf 'Jack Out L\nJack Out R\n'
	n=1; while [ $n -le 32 ]; do printf 'AVB Out %02u\n' $n; n=$((n + 1)); done
	printf 'Jack In\nLoopback 01\nLoopback 02\n'
} > "$TMP/want"
i=0
while [ "$i" -lt 50 ] && ! cmp -s "$TMP/cluster-names" "$TMP/want"; do sleep 0.1; i=$((i + 1)); done
check "1 the SK model's 69 cluster names, the jack's after the inputs' and the outputs', the loopback's last" "$(cmp -s "$TMP/cluster-names" "$TMP/want"; echo $?)" \
	"$(wc -l < "$TMP/cluster-names" 2>/dev/null) lines; $(sed -n '32p;33p;34p;35p;67p;68p;69p' "$TMP/cluster-names" 2>/dev/null | tr '\n' '|')"

# as run-netns-maps.sh: a 50 ms PTO and loose bounds absorb the host's stalls
"$B/milan-mediad" -i veth0 -r talker,crfout -c 32 -t 8,8,8,8 -S 80 -P 0 -M 2400 -o 50000000 \
	-d "$DPA" -m "$MDA" > "$TMP/mediad-a.log" 2>&1 &
PIDS="$PIDS $!"
"$B/milan-mediad" -i veth1 -r listener,crf -c 32 -l 8,8,8,8 -S -50 -P 0 -o 50000000 -e 200000000 -Q 20000000 \
	-T 100000000 -j "sim:$JPPM+$JLAT:$TMP/jack.wav" -d "$DPB" -m "$MDB" > "$TMP/mediad-b.log" 2>&1 &
MEDIAD_B=$!
PIDS="$PIDS $MEDIAD_B"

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

if ! python3 -I "$HERE/jack.py" --b-mac 02:00:00:00:00:02 --wav "$TMP/jack.wav" --log "$TMP/mediad-b.log" \
	--mediad-b "$MEDIAD_B" --ppm "$JPPM" --latency-us "$JLAT"; then
	fail=1
fi
if [ "$fail" != 0 ]; then
	for f in "$TMP"/*.log; do echo "--- $f"; tail -30 "$f"; done
fi
exit $fail
