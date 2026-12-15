#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# The SK-AM62B-P1's jack codec failing for a while, in one milan-mediad that
# has both directions (-r talker,listener), as on the board, one daemon a case.
# The simulated codec's faults are its -j spec's (milan-mediad -h, sim:):
#   retry          the capture opens at the start; the playback cannot open
#                  while the directory of its recording does not exist (a PCM
#                  held by another process, or whose open fails for a few
#                  polls), which appears RETRY_AFTER s later
#   refused-start  the codec there at the start, its first capture refused by
#                  the converter (as one it could not allocate)
#   refused-late   the same, the codec appearing 1 s after the start
#   lost-handover  the first capture loses its device as it is handed over
#   lost-after     the first capture loses its device about 1 s after the
#                  talker took it up
# Required:
#   1. retry: the capture is the jack's from the start (no "no codec yet" line)
#   2. retry: the playback is not given up: no "does not open; running without"
#      line, and it is attached once it opens, within RETRY_AFTER + 2 s of the
#      start (no input listens here, so the playout writes nothing:
#      run-netns-jack-late.sh grades what it plays)
#   3. retry: the capture's frames reach the talker: the tap's frame count
#      ("jack in ... | frames N") grows once the talker has the tap
#   4, 6. refused-*: tried again and attached, never "running without"
#   5, 7. refused-*: then its frames reach the talker
#   8. lost-handover: attached once, at the next try (not at the start)
#   9. lost-handover: then its frames reach the talker
#   10. lost-after: let go and attached again: two attaches, one loss logged
#   11. lost-after: then its frames reach the talker again (the count, kept
#       across captures, grows after the loss)
#
# Runs in a private user and network namespace (unshare -rn); no SCHED_FIFO.
#
# usage: run-netns-jack-retry.sh <build dir of the SK model (make CFG=config/sk-am62b)>
#        (RETRY_AFTER=S, 3 by default; KEEP=DIR keeps the logs there)

set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
RETRY_AFTER=${RETRY_AFTER:-3}

if [ "${1:-}" != --inside ]; then
	B=$(realpath "${1:?usage: run-netns-jack-retry.sh <build dir>}")
	exec timeout --kill-after=10s 150s unshare -rn sh "$0" --inside "$B"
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
CTRLD=$!
PIDS="$CTRLD"

# <name> <-j spec>: one milan-mediad, its log $TMP/mediad-<name>.log, its PID in $MEDIAD
start_case() {
	"$B/milan-mediad" -i veth0 -r talker,listener -c 32 -t 8,8,8,8 -l 8,8,8,8 -S 0 -P 0 -M 2400 -o 50000000 \
		-e 200000000 -Q 20000000 -T 100000000 -j "$2" -d "$DP" -m "$MD" > "$TMP/mediad-$1.log" 2>&1 &
	MEDIAD=$!
	PIDS="$CTRLD $MEDIAD"
}
# SIGTERM: it logs the tap's counts once more as it stops
stop_case() {
	kill "$MEDIAD" 2>/dev/null || true
	wait "$MEDIAD" 2>/dev/null || true
	PIDS="$CTRLD"
}
# <name> <spec> <seconds>
run_case() {
	start_case "$1" "$2"
	sleep "$3"
	stop_case
}
log_of() { echo "$TMP/mediad-$1.log"; }
# <name> <fixed string>: how far the tap's frame count grew over its lines
# ("jack in ... | frames N") after the first line with the string; 0 for fewer
# than two such lines
gained_after() {
	awk -v pat="$2" '!seen && index($0, pat) { seen = 1; next }
		seen && /^jack in (running|priming)/ {
			for (i = 1; i < NF; i++) if ($i == "frames") { n = $(i + 1) + 0; if (!k++) first = n; last = n }
		}
		END { print (k > 1 ? last - first : 0) }' "$(log_of "$1")"
}
attaches() { grep -c "the codec's capture attached" "$(log_of "$1")" || true; }

# retry: the playback's PCM opens RETRY_AFTER s late
start_case retry "sim:0:$TMP/later/jack.wav"
LOG=$(log_of retry)
sleep "$RETRY_AFTER"
mkdir "$TMP/later"
i=0
while [ "$i" -lt $(( (RETRY_AFTER + 2) * 10 )) ] && ! grep -q "the codec's playback attached" "$LOG"; do
	sleep 0.1; i=$((i + 1))
done
sleep 1
stop_case
check "1 the capture the jack's from the start" \
	"$(! grep -q "no codec yet" "$LOG" && ! grep -q "capture.*does not open" "$LOG"; echo $?)" \
	"$(grep -c "no codec yet" "$LOG" || true) 'no codec yet' lines"
check "2 the playback not given up, attached once it opens" \
	"$(grep -q "the codec's playback attached" "$LOG" && ! grep -q "does not open; running without" "$LOG"; echo $?)" \
	"$(grep -E "playback attached|does not open|still does not open" "$LOG" | head -2 | tr '\n' ' ')"
n=$(gained_after retry "the cluster of STREAM_PORT_OUTPUT")
check "3 retry: the capture's frames reach the talker" "$([ "$n" -gt 0 ]; echo $?)" "$n frames"

k=4
for c in "refused-start sim:0!r 4" "refused-late sim:0@1000!r 5"; do
	set -- $c
	run_case "$1" "$2" "$3"
	LOG=$(log_of "$1")
	check "$k $1: a capture the converter refused is tried again" \
		"$(grep -q "the codec's capture attached" "$LOG" && ! grep -q "running without" "$LOG"; echo $?)" \
		"$(grep -E "capture attached|running without|capture opened but" "$LOG" | cut -d';' -f1 | head -2 | tr '\n' '|')"
	n=$(gained_after "$1" "the codec's capture attached")
	check "$((k + 1)) $1: then its frames reach the talker" "$([ "$n" -gt 0 ]; echo $?)" "$n frames"
	k=$((k + 2))
done

run_case lost-handover "sim:0!g" 4
LOG=$(log_of lost-handover)
at=$(sed -n "s/.*the codec's capture attached, \([0-9.]*\) s after the start.*/\1/p" "$LOG" | head -1)
check "8 lost-handover: not attached, opened again and attached at the next try" \
	"$([ "$(attaches lost-handover)" = 1 ] && awk -v t="${at:-0}" 'BEGIN { exit !(t >= 0.9) }'; echo $?)" \
	"$(attaches lost-handover) attaches, at ${at:-none} s"
n=$(gained_after lost-handover "the codec's capture attached")
check "9 lost-handover: then its frames reach the talker" "$([ "$n" -gt 0 ]; echo $?)" "$n frames"

run_case lost-after "sim:0!G" 8
LOG=$(log_of lost-after)
lost=$(grep -c "the codec's capture lost its device" "$LOG" || true)
check "10 lost-after: let go once running, opened again and attached" \
	"$([ "$(attaches lost-after)" = 2 ] && [ "$lost" = 1 ]; echo $?)" \
	"$(attaches lost-after) attaches, $lost losses: $(grep -E "capture attached|lost its device" "$LOG" | cut -d';' -f1 | tr '\n' '|')"
n=$(gained_after lost-after "the codec's capture lost its device")
check "11 lost-after: then its frames reach the talker again" "$([ "$n" -gt 0 ]; echo $?)" "$n frames"

[ "$fail" = 0 ] && echo "jack-retry: PASS" || echo "jack-retry: FAIL"
exit "$fail"
