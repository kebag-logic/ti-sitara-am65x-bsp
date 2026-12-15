#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# One direction of the SK-AM62B-P1's jack codec failing for a while after the
# other opened, in one milan-mediad that has both (-r talker,listener), as on
# the board. The simulated codec's capture opens at the start; its playback
# cannot open while the directory of its recording does not exist (a PCM held
# by another process, or whose open fails for a few polls). The directory
# appears RETRY_AFTER s later. Required:
#   1. the capture is the jack's from the start (no "no codec yet" line)
#   2. the playback is not given up: no "does not open; running without" line,
#      and it is attached once it opens ("the codec's playback attached"),
#      within RETRY_AFTER + 2 s of the start (no input listens here, so the
#      playout writes nothing: run-netns-jack-late.sh grades what it plays)
#
# Runs in a private user and network namespace (unshare -rn); no SCHED_FIFO.
#
# usage: run-netns-jack-retry.sh <build dir of the SK model (make CFG=config/sk-am62b)>
#        (RETRY_AFTER=S, 3 by default; KEEP=DIR keeps the log there)

set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
RETRY_AFTER=${RETRY_AFTER:-3}

if [ "${1:-}" != --inside ]; then
	B=$(realpath "${1:?usage: run-netns-jack-retry.sh <build dir>}")
	exec timeout --kill-after=10s 60s unshare -rn sh "$0" --inside "$B"
fi
B=$2
TMP=$(mktemp -d)
DP=/milan-dp-jr-$$; MD=/milan-media-jr-$$
PIDS=""
cleanup() {
	kill $PIDS 2>/dev/null || true
	wait 2>/dev/null || true
	[ -z "${KEEP:-}" ] || cp "$TMP"/*.log "$KEEP"/ 2>/dev/null || true
	rm -f "/dev/shm$DP" "/dev/shm$MD"
	rm -rf "$TMP"
}
trap cleanup EXIT

ip link set lo up
ip link add veth0 type veth peer name veth1
ip link set veth0 up
ip link set veth1 up
sleep 0.2

E="$HERE/../config/sk-am62b/entity.conf"
grep -q '^entity_model_id=0x024B4C534B000103$' "$E" || { echo "jack-retry: $E is not the SK model"; exit 1; }
fail=0
check() { if [ "$2" = 0 ]; then echo "[PASS] $1: $3"; else echo "[FAIL] $1: $3"; fail=1; fi; }

"$B/milan-ctrld" -i veth0 -e "$E" -g none -n -d "$DP" -m "$MD" -N "$TMP/a.bin" > "$TMP/ctrld.log" 2>&1 &
PIDS="$!"
LOG="$TMP/mediad.log"
"$B/milan-mediad" -i veth0 -r talker,listener -c 32 -t 8,8,8,8 -l 8,8,8,8 -S 0 -P 0 -M 2400 -o 50000000 \
	-e 200000000 -Q 20000000 -T 100000000 -j "sim:0:$TMP/later/jack.wav" -d "$DP" -m "$MD" > "$LOG" 2>&1 &
PIDS="$PIDS $!"
sleep "$RETRY_AFTER"
mkdir "$TMP/later"
i=0
while [ "$i" -lt $(( (RETRY_AFTER + 2) * 10 )) ] && ! grep -q "the codec's playback attached" "$LOG"; do
	sleep 0.1; i=$((i + 1))
done

check "1 the capture the jack's from the start" \
	"$(! grep -q "no codec yet" "$LOG" && ! grep -q "capture.*does not open" "$LOG"; echo $?)" \
	"$(grep -c "no codec yet" "$LOG" || true) 'no codec yet' lines"
check "2 the playback not given up, attached once it opens" \
	"$(grep -q "the codec's playback attached" "$LOG" && ! grep -q "does not open; running without" "$LOG"; echo $?)" \
	"$(grep -E "playback attached|does not open|still does not open" "$LOG" | head -2 | tr '\n' ' ')"
[ "$fail" = 0 ] && echo "jack-retry: PASS" || echo "jack-retry: FAIL"
exit "$fail"
