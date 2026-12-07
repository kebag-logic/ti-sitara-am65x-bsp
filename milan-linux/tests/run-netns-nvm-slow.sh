#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# A controller's settings on a medium slower to sync than the flash part's page
# program (MILAN_NVM_PROGRAM_TIMEOUT_MS, 50 ms): bridge B's milan-ctrld,
# preloaded with tests/slowsync.c so that each synced write takes STALL_US
# more (60 ms by default; a loaded shared disk or a microSD card takes that).
#   1. ROUNDS times: a controller sets an output's presentation time offset,
#      edits an output map and an input map, and names the entity
#      (tests/nvm_settings.py; Milan v1.2 5.3.7.6, 5.3.9.1, 5.3.10.1 and the
#      entity_name); WAIT_S later, the 10 s es-5.1 gives before its power-off,
#      B is killed with SIGKILL, no SIGTERM: a power cut. Restarted at the
#      host's speed, B serves all four as set. The medium's sync time must
#      not fail the save the store makes behind the responses (src/nvm_file.h)
#   2. a SIGTERM half a second after a controller's settings, a save still
#      owed: B departs and exits within the 3 s a power-off gives it before
#      SIGKILL (the farm's), and the restarted B serves them as set
#
# usage: run-netns-nvm-slow.sh <build dir> [rounds] [stall_us]

set -e
HERE=$(cd "$(dirname "$0")" && pwd)

if [ "$1" != --inside ]; then
	B=$(realpath "${1:?usage: run-netns-nvm-slow.sh <build dir> [rounds] [stall_us]}")
	exec unshare -rn sh "$0" --inside "$B" "${2:-2}" "${3:-60000}"
fi
B=$2; ROUNDS=$3; STALL_US=$4; WAIT_S=10; TERM_MS=3000
# a preload the loader cannot find is skipped with a warning: the stall would not happen
[ -f "$B/slowsync.so" ] || { echo "nvm-slow: no $B/slowsync.so (make $B/slowsync.so)"; exit 1; }
TMP=$(mktemp -d)
DPB=/milan-dp-ns-$$; MDB=/milan-media-ns-$$
E="$HERE/../config/entity.conf"
cleanup() {
	kill -9 $CB 2>/dev/null || true
	wait 2>/dev/null || true
	rm -f "/dev/shm$DPB" "/dev/shm$MDB"
	rm -rf "$TMP"
}
trap cleanup EXIT

ip link set lo up
ip link add veth0 address 02:00:00:00:00:01 type veth peer name veth1 address 02:00:00:00:00:02
ip link set veth0 up
ip link set veth1 up
sleep 0.2

# start B, on the slow medium with "slow", and wait for its own datapath block
start_b() {
	if [ "$1" = slow ]; then set -- env LD_PRELOAD="$B/slowsync.so" SLOWSYNC_US="$STALL_US"; else set --; fi
	"$@" "$B/milan-ctrld" -i veth1 -e "$E" -g none -n -d "$DPB" -m "$MDB" -N "$TMP/b$J.bin" >> "$TMP/b.log" 2>&1 &
	CB=$!
	i=0
	while [ "$i" -lt 50 ] && [ "$("$B/milan-dp" "$DPB" 2>/dev/null | sed -n 's/^writer_pid=//p')" != "$CB" ]; do
		sleep 0.05; i=$((i + 1))
	done
}
fail=0
check() { if [ "$2" = 0 ]; then echo "[PASS] $1: $3"; else echo "[FAIL] $1: $3"; fail=1; fi; }
settings() { python3 -I "$HERE/nvm_settings.py" "$@" --iface veth0 --mac 02:00:00:00:00:02 --media "$MDB" \
	--dp-bin "$B/milan-dp" --dp "$DPB"; }
# a child that exited stays a zombie until waited for, and kill -0 still finds it
alive() { [ "$(sed -n 's/^State:[[:space:]]*\(.\).*/\1/p' "/proc/$1/status" 2>/dev/null)" ] &&
	[ "$(sed -n 's/^State:[[:space:]]*\(.\).*/\1/p' "/proc/$1/status" 2>/dev/null)" != Z ]; }
store_now() { grep '^saved state now' "$TMP/b.log" | tail -1 | sed 's/.*| phase/phase/'; }

# 1. a power cut WAIT_S after the responses, on the slow medium
lost=0; r=0; rounds=""
while [ "$r" -lt "$ROUNDS" ]; do
	J=$r            # each round's settings are changes: a journal of its own
	start_b slow
	sleep 2
	name="slow medium, round $r"
	settings set --name "$name" > "$TMP/set.log" 2>&1 || { echo "  round $r: set: $(cat "$TMP/set.log")"; lost=$((lost + 1)); }
	sleep "$WAIT_S"
	kill -USR1 "$CB"; sleep 0.3
	before=$(store_now)
	kill -9 "$CB"; wait "$CB" 2>/dev/null || true
	start_b
	sleep 1
	if ! settings check --name "$name" > "$TMP/check.log" 2>&1; then
		lost=$((lost + 1))
		echo "  round $r: lost; at the power cut: $before; $(cat "$TMP/check.log" | tail -3)"
	fi
	rounds="$rounds [$before]"
	kill -9 "$CB"; wait "$CB" 2>/dev/null || true
	r=$((r + 1))
done
check "a controller's settings survive a power cut ${WAIT_S} s after the responses, on a medium ${STALL_US} us slow to sync (Milan v1.2 5.3.7.6, 5.3.9.1, 5.3.10.1)" \
	"$lost" "$ROUNDS rounds, the store at each cut:$rounds"

# 2. SIGTERM with a save owed, on the slow medium: out within the power-off's 3 s
J=term
start_b slow
sleep 2
name="slow medium, SIGTERM"
settings set --name "$name" > "$TMP/set.log" 2>&1 || true
sleep 0.5
t0=$(date +%s%N)
kill -TERM "$CB"
took=0
while [ "$took" -le "$TERM_MS" ] && alive "$CB"; do
	sleep 0.01
	took=$(( ($(date +%s%N) - t0) / 1000000 ))
done
late=0
if alive "$CB"; then
	kill -9 "$CB"; late=1
	took="more than $TERM_MS"
fi
wait "$CB" 2>/dev/null || true
check "SIGTERM with a save owed, on a medium ${STALL_US} us slow to sync: milan-ctrld exits within ${TERM_MS} ms" \
	"$late" "exited after $took ms; departure: $(store_now)"
start_b
sleep 1
check "the settings answered before that SIGTERM are served after it" \
	"$(settings check --name "$name" > "$TMP/check.log" 2>&1; echo $?)" "$(tail -1 "$TMP/check.log")"

if [ "$fail" -ne 0 ]; then
	echo "--- B ---"; tail -40 "$TMP/b.log"
	echo "nvm-slow: FAIL"
	exit 1
fi
echo "nvm-slow: PASS"
