#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# The SK-AM62B-P1's microphone, "Jack In", on a running media path, between two
# bridges of the SK model on a veth pair (tests/jack_in.py says what is graded):
# bridge A (veth0) sends the 32-channel counting ramp of a simulated USB host as
# four AAF streams of 8 channels, with a simulated codec whose crystal runs
# JPPM off gPTP capturing a ramp on the microphone (milan-mediad -j sim:JPPM);
# bridge B (veth1), each STREAM_INPUT k bound to A's STREAM_OUTPUT k, records
# its USB channels. jack_in.py maps Jack In into stream 3 channel 0 of A, grades
# B's recording of it, and unmaps it.
#
# With JAPPEAR=MS the codec appears MS ms after A's milan-mediad
# (-j sim:JPPM@MS), as the board's registers after the AVB stack has started:
# A's four outputs must stream while it is absent, and its capture is attached
# once it appears, before the mapping.
#
# Runs in a private user and network namespace (unshare -rn); no SCHED_FIFO.
#
# usage: run-netns-jack-in.sh <build dir of the SK model (make CFG=config/sk-am62b)>
#        (JPPM=-150 for a slow crystal; JAPPEAR=MS a late codec; KEEP=DIR keeps the logs and B's recording there)

set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
JPPM=${JPPM:-150}
JAPPEAR=${JAPPEAR:-0}
JSPEC="sim:$JPPM"
[ "$JAPPEAR" = 0 ] || JSPEC="sim:$JPPM@$JAPPEAR"

if [ "${1:-}" != --inside ]; then
	B=$(realpath "${1:?usage: run-netns-jack-in.sh <build dir>}")
	exec timeout --kill-after=10s 180s unshare -rn sh "$0" --inside "$B"
fi
B=$2
TMP=$(mktemp -d)
DPA=/milan-dp-jia-$$; MDA=/milan-media-jia-$$
DPB=/milan-dp-jib-$$; MDB=/milan-media-jib-$$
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
grep -q '^entity_model_id=0x024B4C534B000104$' "$E" || { echo "jack-in: $E is not the SK model"; exit 1; }
fail=0

"$B/milan-ctrld" -i veth0 -e "$E" -g none -n -d "$DPA" -m "$MDA" -N "$TMP/a.bin" > "$TMP/ctrld-a.log" 2>&1 &
PIDS="$!"
"$B/milan-ctrld" -i veth1 -e "$E" -g none -n -d "$DPB" -m "$MDB" -N "$TMP/b.bin" > "$TMP/ctrld-b.log" 2>&1 &
PIDS="$PIDS $!"

# as run-netns-jack.sh: a 50 ms PTO and loose bounds absorb the host's stalls
"$B/milan-mediad" -i veth0 -r talker,crfout -c 32 -t 8,8,8,8 -S 80 -P 0 -M 2400 -o 50000000 \
	-j "$JSPEC" -d "$DPA" -m "$MDA" > "$TMP/mediad-a.log" 2>&1 &
PIDS="$PIDS $!"
"$B/milan-mediad" -i veth1 -r listener,crf -c 32 -l 8,8,8,8 -S -50 -W "$TMP/b.wav" -P 0 -o 50000000 -e 200000000 \
	-Q 20000000 -T 100000000 -d "$DPB" -m "$MDB" > "$TMP/mediad-b.log" 2>&1 &
MEDIAD_B=$!
PIDS="$PIDS $MEDIAD_B"

field() { "$B/milan-dp" "$1" "$2" 2>/dev/null | sed -n "s/^$3=//p"; }
b_locked() { for k in "" 1 2 3; do printf %s "$(field "$DPB" "$MDB" "listener${k}_locked")"; done; }
i=0
while [ "$i" -lt 150 ] && [ "$(field "$DPA" "$MDA" talker3_active)" != 1 ]; do
	sleep 0.1; i=$((i + 1))
done
if [ "$JAPPEAR" != 0 ]; then
	# the outputs stream before the codec is there, and its capture is attached once it is
	attached() { grep -c "jack in on $JSPEC: the codec's capture attached" "$TMP/mediad-a.log" || true; }
	ok=1
	[ "$(field "$DPA" "$MDA" talker3_active)" = 1 ] && [ "$(attached)" = 0 ] &&
		grep -q "no codec yet" "$TMP/mediad-a.log" && ok=0
	echo "[$([ "$ok" = 0 ] && echo PASS || echo FAIL)] the codec after milan-mediad: A's outputs stream while it is" \
		"absent: talker3_active $(field "$DPA" "$MDA" talker3_active) after $((i * 100)) ms, capture attached" \
		"lines $(attached)"
	[ "$ok" = 0 ] || fail=1
	i=0
	while [ "$i" -lt 300 ] && [ "$(attached)" = 0 ]; do
		sleep 0.1; i=$((i + 1))
	done
	echo "[$([ "$(attached)" = 1 ] && echo PASS || echo FAIL)] the codec's capture attached once it appeared:" \
		"$(grep "the codec's capture attached" "$TMP/mediad-a.log" | head -1)"
	[ "$(attached)" = 1 ] || fail=1
fi
for k in 0 1 2 3; do
	python3 -I "$HERE/bind.py" veth0 020000fffe000002 020000fffe000001 "$k" "$k" > /dev/null
done
i=0
while [ "$i" -lt 30 ] && [ "$(b_locked)" != 1111 ]; do
	sleep 1; i=$((i + 1))
done
echo "[INFO] B's inputs locked: $(b_locked) after ${i} s; microphone crystal ${JPPM} ppm"
grep -q "jack in on $JSPEC: the cluster of STREAM_PORT_OUTPUT 3 past its 8 channels" "$TMP/mediad-a.log" ||
	{ echo "[FAIL] A's milan-mediad does not run the microphone"; fail=1; }

if ! python3 -I "$HERE/jack_in.py" --a-mac 02:00:00:00:00:01 --wav "$TMP/b.wav" --log-a "$TMP/mediad-a.log" \
	--mediad-b "$MEDIAD_B" --ppm "$JPPM"; then
	fail=1
fi
if [ "$fail" != 0 ]; then
	for f in "$TMP"/*.log; do echo "--- $f"; tail -30 "$f"; done
fi
exit $fail
