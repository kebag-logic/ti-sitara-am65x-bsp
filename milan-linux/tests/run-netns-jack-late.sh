#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# The SK-AM62B-P1's headphone jack across a restart, between two bridges of the
# SK model on a veth pair, as run-netns-jack.sh sets them up. On the board the
# codec's driver probes from udev after the AVB stack has started, so the codec
# registers seconds after milan-mediad: the streams must not wait for it.
#   1. a controller maps two stream channels to B's jack (tests/jack_late.py
#      set) a second after binding B; a second later B reboots: its
#      milan-ctrld and milan-mediad stopped with SIGTERM, as rcK stops them,
#      while the store's save of the map still waits behind the bindings'
#      (milan-ctrld saves it at its exit), then started again on the journal
#   2. B's milan-mediad starts with a simulated codec that appears JAPPEAR ms
#      after it (-j sim:JPPM+JLAT@JAPPEAR:WAV). JAPPEAR > 0, the codec after
#      milan-mediad: B's four inputs lock on A's restored streams while the
#      codec is still absent. JAPPEAR=0, the codec before: it is the jack's
#      from the start, and milan-mediad never waits for it
#   3. tests/jack_late.py grade: the map survived the restart, and the jack
#      plays it from the codec's first frames on, with its drift absorbed
#
# Runs in a private user and network namespace (unshare -rn); no SCHED_FIFO.
#
# usage: run-netns-jack-late.sh <build dir of the SK model (make CFG=config/sk-am62b)>
#        (JAPPEAR=MS, 20000 by default; KEEP=DIR keeps the logs and the codec's recording there)

set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
JPPM=${JPPM:-150}
JLAT=${JLAT:-1100}
# after the restart, B's inputs lock once the restored bindings have settled:
# A's next ENTITY_AVAILABLE and the probe, 10 s at most (run-netns-nvm.sh A6.1)
JAPPEAR=${JAPPEAR:-20000}

if [ "${1:-}" != --inside ]; then
	B=$(realpath "${1:?usage: run-netns-jack-late.sh <build dir>}")
	exec timeout --kill-after=10s 240s unshare -rn sh "$0" --inside "$B"
fi
B=$2
TMP=$(mktemp -d)
DPA=/milan-dp-jla-$$; MDA=/milan-media-jla-$$
DPB=/milan-dp-jlb-$$; MDB=/milan-media-jlb-$$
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
grep -q '^entity_model_id=0x024B4C534B000104$' "$E" || { echo "jack-late: $E is not the SK model"; exit 1; }
fail=0
check() { if [ "$2" = 0 ]; then echo "[PASS] $1: $3"; else echo "[FAIL] $1: $3"; fail=1; fi; }
field() { "$B/milan-dp" "$1" "$2" 2>/dev/null | sed -n "s/^$3=//p"; }
b_locked() { for k in "" 1 2 3; do printf %s "$(field "$DPB" "$MDB" "listener${k}_locked")"; done; }

# B's two daemons, as S95avb starts them; ctrld waited for: until its own
# datapath block is up, the block is the killed process's
start_ctrld_b() {
	"$B/milan-ctrld" -i veth1 -e "$E" -g none -n -d "$DPB" -m "$MDB" -N "$TMP/b.bin" >> "$TMP/ctrld-b.log" 2>&1 &
	CB=$!
	PIDS="$PIDS $CB"
	i=0
	while [ "$i" -lt 50 ] && [ "$("$B/milan-dp" "$DPB" 2>/dev/null | sed -n 's/^writer_pid=//p')" != "$CB" ]; do
		sleep 0.05; i=$((i + 1))
	done
}
start_mediad_b() { # <-j PCM> <log>
	"$B/milan-mediad" -i veth1 -r listener,crf -c 32 -l 8,8,8,8 -S -50 -P 0 -o 50000000 -e 200000000 -Q 20000000 \
		-T 100000000 -j "$1" -d "$DPB" -m "$MDB" > "$2" 2>&1 &
	MB=$!
	PIDS="$PIDS $MB"
}

# -n: a direct link, no MSRP bridge, so a settled sink does not wait for SRP
"$B/milan-ctrld" -i veth0 -e "$E" -g none -n -d "$DPA" -m "$MDA" -N "$TMP/a.bin" > "$TMP/ctrld-a.log" 2>&1 &
PIDS="$!"
start_ctrld_b
# as run-netns-maps.sh: a 50 ms PTO and loose bounds absorb the host's stalls
"$B/milan-mediad" -i veth0 -r talker,crfout -c 32 -t 8,8,8,8 -S 80 -P 0 -M 2400 -o 50000000 \
	-d "$DPA" -m "$MDA" > "$TMP/mediad-a.log" 2>&1 &
PIDS="$PIDS $!"
start_mediad_b "sim:$JPPM+$JLAT:$TMP/before.wav" "$TMP/mediad-b0.log"

i=0
while [ "$i" -lt 15 ] && [ "$(field "$DPA" "$MDA" talker3_active)" != 1 ]; do
	sleep 1; i=$((i + 1))
done
sleep 3        # MAAP on both, before the talker can answer a probe
for k in 0 1 2 3; do
	python3 -I "$HERE/bind.py" veth0 020000fffe000002 020000fffe000001 "$k" "$k" > /dev/null
done
i=0
while [ "$i" -lt 30 ] && [ "$(b_locked)" != 1111 ]; do
	sleep 1; i=$((i + 1))
done
check "B's inputs locked on A's streams before the restart" "$([ "$(b_locked)" = 1111 ]; echo $?)" \
	"$(b_locked) after ${i} s"

# 1. the jack's map, then a reboot of B before the store's debounce has run
python3 -I "$HERE/jack_late.py" set --b-mac 02:00:00:00:00:02 || fail=1
sleep 1
kill -TERM "$CB" "$MB"
i=0
while [ "$i" -lt 50 ] && { kill -0 "$CB" 2>/dev/null || kill -0 "$MB" 2>/dev/null; }; do
	sleep 0.1; i=$((i + 1))
done
check "1 B's daemons stopped by SIGTERM, as a reboot stops them" \
	"$(! kill -0 "$CB" 2>/dev/null && ! kill -0 "$MB" 2>/dev/null; echo $?)" "$((i * 100)) ms"
wait "$CB" "$MB" 2>/dev/null || true
rm -f "/dev/shm$DPB" "/dev/shm$MDB"

# 2. B starts again; the codec appears JAPPEAR ms after its milan-mediad
start_ctrld_b
t0=$(date +%s%N)
start_mediad_b "sim:$JPPM+$JLAT@$JAPPEAR:$TMP/jack.wav" "$TMP/mediad-b.log"
i=0
while [ "$i" -lt 300 ] && [ "$(b_locked)" != 1111 ]; do
	sleep 0.1; i=$((i + 1))
done
t1=$(date +%s%N)
locked=$(b_locked)
codec_there=$([ -e "$TMP/jack.wav" ] && echo yes || echo no)
attached=$(grep -c "the codec's playback attached" "$TMP/mediad-b.log" || true)
waited=$(grep -c "no codec yet" "$TMP/mediad-b.log" || true)
echo "[INFO] after the restart: B's inputs $locked $(( (t1 - t0) / 1000000 )) ms after milan-mediad's start;" \
	"codec recording: $codec_there; codec appears at $JAPPEAR ms"
if [ "$JAPPEAR" -gt 0 ]; then
	check "2 the codec after milan-mediad: B's four inputs locked while it is absent, the streams not waiting" \
		"$([ "$locked" = 1111 ] && [ "$codec_there" = no ] && [ "$attached" = 0 ] && [ "$waited" = 1 ]; echo $?)" \
		"inputs $locked at $(( (t1 - t0) / 1000000 )) ms, codec recording $codec_there, attached lines $attached," \
		"'no codec yet' lines $waited"
else
	check "2 the codec before milan-mediad: the jack's from the start, nothing waited for" \
		"$([ "$locked" = 1111 ] && [ "$codec_there" = yes ] && [ "$waited" = 0 ] && [ "$attached" = 0 ]; echo $?)" \
		"inputs $locked at $(( (t1 - t0) / 1000000 )) ms, codec recording $codec_there, 'no codec yet' lines" \
		"$waited, late-attach lines $attached"
fi

# 3. the restored map on the jack, from the codec's first frames
if ! python3 -I "$HERE/jack_late.py" grade --b-mac 02:00:00:00:00:02 --wav "$TMP/jack.wav" --log "$TMP/mediad-b.log" \
	--mediad-b "$MB" --ppm "$JPPM" --latency-us "$JLAT"; then
	fail=1
fi
if [ "$JAPPEAR" -gt 0 ]; then
	check "3 the codec's playback attached once it appeared" \
		"$(grep -q "jack on sim:.*: the codec's playback attached, [0-9.]* s after the start" "$TMP/mediad-b.log"; echo $?)" \
		"$(grep "the codec's playback attached" "$TMP/mediad-b.log" | head -1)"
fi
if [ "$fail" != 0 ]; then
	for f in "$TMP"/*.log; do echo "--- $f"; tail -30 "$f"; done
fi
echo "jack-late JAPPEAR=$JAPPEAR: $([ "$fail" = 0 ] && echo PASS || echo FAIL)"
exit $fail
