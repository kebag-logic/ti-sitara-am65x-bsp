#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# es-5.1's power-offs on the board's medium under load. On the board under load
# a pwrite into the journal file can take longer than the flash part's page
# program (MILAN_NVM_PROGRAM_TIMEOUT_MS, 50 ms): /data is ext4 on the microSD,
# other writers keep syncing it, and the writer thread waits for CPU 0 behind
# the real-time threads and the logins there. Bridge B's milan-ctrld runs
# preloaded with tests/slowsync.c, every pwrite and every sync WRITE_US and
# SYNC_US slower (60 ms each by default), and a controller makes es-5.1's
# changes: an output's presentation time offset, an output and an input map,
# the entity_name, then CLUSTERS AUDIO_CLUSTER names one after another, as
# plan step 8.18 names every descriptor (tests/nvm_settings.py --clusters).
#   1. WAIT_S after the responses (es-5.1's 8.20), B is killed with SIGKILL,
#      no SIGTERM. Restarted at the host's speed, B serves every change as set
#      (Milan v1.2 5.3.7.6, 5.3.9.1, 5.3.10.1, 5.3.13): the store's save must
#      not depend on the medium's write time. The page cache survives a
#      SIGKILL; the sync order a real power cut needs is checked by
#      tests/test_nvm_file_order.c
#   2. the same changes, then a SIGTERM WAIT_S later (es-5.1's power-off):
#      B exits within TERM_MS, milan-bridge.sh's grace before SIGKILL; its
#      departure summary ("exit timing", "saved state media", "saved state
#      now") is the three lines before "departed", where a receipt of the
#      exit's last four lines reads it, and says nothing is left to save
#      (dirty 0 pending 0); restarted, B serves the changes, and boots on the
#      slot and sequence the summary named
#   3. a SIGTERM half a second after the changes, inside the store's 1 s
#      debounce: B saves them before it exits, within TERM_MS, and serves
#      them after the restart
#   4. the same, with B's USB link worker (a best-effort thread) not run for
#      STALL_MS from just before the SIGTERM, as CPU 0 under load may leave
#      it: B still exits within BOUND_MS, every wait of its exit bounded by
#      its deadline, with its departure summary last, and serves the changes;
#      the worker left running holds no pointer into the main thread's stack,
#      which exit() reuses once main returns (tests/exitcheck.c)
#   5. a card that stops taking syncs after the changes were saved, then
#      another change: B logs the failure as it happens, its SIGUSR1 dump
#      says the card is failing, and its SIGTERM exit still ends within
#      BOUND_MS with its departure summary last, saying the save was not
#      drained and the card is failing
#   6. a SIGTERM with the USB link worker not run for STALL_MS right after it
#      marked its end (thread_end.h), before its thread exits: B still exits
#      within BOUND_MS, its departure summary last
#   6b. the same with the journal writer (milan-nvm-file), not run for
#      STALL_MS right after its final unlock, past writer_done: the drain does
#      not wait for its thread's exit (nvm_file_drain), so B still exits within
#      BOUND_MS, the save drained, its departure summary last
#
# usage: run-netns-nvm-board.sh <build dir> [write_us] [sync_us] [clusters]

set -e
HERE=$(cd "$(dirname "$0")" && pwd)

if [ "$1" != --inside ]; then
	B=$(realpath "${1:?usage: run-netns-nvm-board.sh <build dir> [write_us] [sync_us] [clusters]}")
	exec unshare -rn sh "$0" --inside "$B" "${2:-60000}" "${3:-60000}" "${4:-48}"
fi
B=$2; WRITE_US=$3; SYNC_US=$4; CLUSTERS=$5; WAIT_S=10; TERM_MS=3000
# the exit's bound (src/milan_ctrld.c EXIT_DEADLINE_MS, 2300 ms, and the summary
# after it), and how long the stalled worker of check 4 is not run
BOUND_MS=2500; STALL_MS=4000
# a preload the loader cannot find is skipped with a warning: the stall would not happen
for so in slowsync.so exitcheck.so; do
	[ -f "$B/$so" ] || { echo "nvm-board: no $B/$so (make $B/$so)"; exit 1; }
done
TMP=$(mktemp -d)
DPB=/milan-dp-ns-$$; MDB=/milan-media-ns-$$
E="$HERE/../config/entity.conf"
CB=
cleanup() {
	[ -z "$CB" ] || kill -9 "$CB" 2>/dev/null || true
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

# start B on journal $TMP/b$J.bin, on the board's medium with "slow" and the
# further slowsync variables given after it, its log $TMP/b$J.<n>.log, and wait
# for its own datapath block
start_b() {
	if [ "$1" = slow ]; then
		shift
		set -- env LD_PRELOAD="$B/slowsync.so $B/exitcheck.so" SLOWWRITE_US="$WRITE_US" SLOWSYNC_US="$SYNC_US" \
			STALL_THREAD=milan-usb-link STALL_US=$((STALL_MS * 1000)) STALL_FILE="$TMP/stall" \
			UNLOCK_STALL_US=$((STALL_MS * 1000)) UNLOCK_STALL_FILE="$TMP/tail" FAILSYNC_FILE="$TMP/dead" "$@"
	else
		set --
	fi
	N=$((N + 1)); LOG=$TMP/b$J.$N.log
	"$@" "$B/milan-ctrld" -i veth1 -e "$E" -g none -n -d "$DPB" -m "$MDB" -N "$TMP/b$J.bin" > "$LOG" 2>&1 &
	CB=$!
	i=0
	while [ "$i" -lt 50 ] && [ "$("$B/milan-dp" "$DPB" 2>/dev/null | sed -n 's/^writer_pid=//p')" != "$CB" ]; do
		sleep 0.05; i=$((i + 1))
	done
}
stop_b() { kill -9 "$CB" 2>/dev/null || true; wait "$CB" 2>/dev/null || true; CB=; }
N=0
fail=0
check() { if [ "$2" = 0 ]; then echo "[PASS] $1: $3"; else echo "[FAIL] $1: $3"; fail=1; fi; }
settings() { python3 -I "$HERE/nvm_settings.py" "$@" --clusters "$CLUSTERS" --iface veth0 --mac 02:00:00:00:00:02 \
	--media "$MDB" --dp-bin "$B/milan-dp" --dp "$DPB"; }
# a child that exited stays a zombie until waited for, and kill -0 still finds it
alive() { s=$(sed -n 's/^State:[[:space:]]*\(.\).*/\1/p' "/proc/$1/status" 2>/dev/null); [ -n "$s" ] && [ "$s" != Z ]; }
store_now() { grep '^saved state now' "$LOG" | tail -1 | sed 's/.*| phase/phase/'; }
slot_seq() { sed -n 's/^saved state '"$1"' ([^)]*): \(slot [A-Za-z]* seq [0-9]*\).*/\1/p' "$2" | tail -1; }

# SIGTERM to B; TOOK is how long until it was gone (ms), or "more than TERM_MS"
# and B killed, as milan-bridge.sh kills one that outlives its grace. LATE is 1
# for a B that outlived TERM_MS, or the bound given
term_b() {
	limit=${1:-$TERM_MS}
	t0=$(date +%s%N)
	kill -TERM "$CB"
	TOOK=0
	while [ "$TOOK" -le "$TERM_MS" ] && alive "$CB"; do
		sleep 0.01
		TOOK=$(( ($(date +%s%N) - t0) / 1000000 ))
	done
	LATE=0
	if alive "$CB"; then
		LATE=1; TOOK="more than $TERM_MS"
	elif [ "$TOOK" -gt "$limit" ]; then
		LATE=1
	fi
	stop_b
}
# the departure summary is the three lines before "departed" (the receipt's last four)
summary_last() {
	[ "$(tail -n 4 "$1" | sed 's/^\(exit timing\|saved state media\|saved state now\).*/\1/' | tr '\n' '|')" = \
	  "exit timing|saved state media|saved state now|departed|" ]
}

# 1. a SIGKILL WAIT_S after es-5.1's changes, on the board's medium
J=cut
start_b slow
sleep 2
name="board medium, SIGKILL"
settings set --name "$name" > "$TMP/set.log" 2>&1 || echo "  set: $(tail -2 "$TMP/set.log")"
sleep "$WAIT_S"
kill -USR1 "$CB"; sleep 0.3
at_cut="$(grep '^saved state media' "$LOG" | tail -1); $(store_now)"
stop_b
start_b
sleep 1
check "es-5.1's changes ($CLUSTERS AUDIO_CLUSTER names among them) survive a SIGKILL ${WAIT_S} s after the responses, on a medium whose writes take ${WRITE_US} us and syncs ${SYNC_US} us (Milan v1.2 5.3.7.6, 5.3.9.1, 5.3.10.1, 5.3.13)" \
	"$(settings check --name "$name" > "$TMP/check.log" 2>&1; echo $?)" "the store at the cut: $at_cut; $(tail -1 "$TMP/check.log")"
stop_b

# 2. es-5.1's power-off: a SIGTERM WAIT_S after the changes
J=term
start_b slow
sleep 2
name="board medium, SIGTERM"
settings set --name "$name" > "$TMP/set.log" 2>&1 || echo "  set: $(tail -2 "$TMP/set.log")"
sleep "$WAIT_S"
term_b
exit_log=$LOG
last4=$(tail -n 4 "$exit_log" | sed 's/^\(exit timing\|saved state media\|saved state now\).*/\1/' | tr '\n' '|')
check "SIGTERM ${WAIT_S} s after the changes, on the board's medium: milan-ctrld exits within ${TERM_MS} ms" \
	"$LATE" "exited after $TOOK ms"
check "its departure summary is the three lines before \"departed\", and nothing is left to save" \
	"$([ "$last4" = "exit timing|saved state media|saved state now|departed|" ] &&
	   store_now | grep -q 'dirty 0 pending 0' && echo 0 || echo 1)" \
	"last lines: $last4 $(grep '^exit timing' "$exit_log" | tail -1); $(store_now)"
start_b
sleep 1
check "the changes answered before that SIGTERM are served after it, from the slot the summary named" \
	"$(settings check --name "$name" > "$TMP/check.log" 2>&1 &&
	   [ -n "$(slot_seq now "$exit_log")" ] && [ "$(slot_seq now "$exit_log")" = "$(slot_seq 'at boot' "$LOG")" ]; echo $?)" \
	"exit $(slot_seq now "$exit_log"), boot $(slot_seq 'at boot' "$LOG"); $(tail -1 "$TMP/check.log")"
stop_b

# 3. a SIGTERM inside the store's debounce
J=owed
start_b slow
sleep 2
name="board medium, SIGTERM at once"
settings set --name "$name" > "$TMP/set.log" 2>&1 || echo "  set: $(tail -2 "$TMP/set.log")"
sleep 0.5
term_b
check "SIGTERM 0.5 s after the changes, a save owed, on the board's medium: milan-ctrld exits within ${TERM_MS} ms" \
	"$LATE" "exited after $TOOK ms; departure: $(grep '^exit timing' "$LOG" | tail -1); $(grep '^saved state media' "$LOG" | tail -1); $(store_now)"
start_b
sleep 1
check "the changes answered before that SIGTERM are served after it" \
	"$(settings check --name "$name" > "$TMP/check.log" 2>&1; echo $?)" "$(tail -1 "$TMP/check.log")"
stop_b

# 4. a SIGTERM inside the debounce, the USB link worker not run from just before it
J=stall
start_b slow
sleep 2
name="board medium, a worker stalled"
settings set --name "$name" > "$TMP/set.log" 2>&1 || echo "  set: $(tail -2 "$TMP/set.log")"
# the worker sleeps 250 ms a round: from its next round on it is not run for STALL_MS
: > "$TMP/stall"; sleep 0.5
term_b "$BOUND_MS"
rm -f "$TMP/stall"
exit_log=$LOG
check "SIGTERM 0.5 s after the changes, the USB link worker not run for ${STALL_MS} ms: milan-ctrld exits within ${BOUND_MS} ms, its departure summary last" \
	"$([ "$LATE" = 0 ] && summary_last "$exit_log" && echo 0 || echo 1)" \
	"exited after $TOOK ms; $(grep '^exit timing' "$exit_log" | tail -1); last: $(tail -n 1 "$exit_log")"
check "the USB link worker left running at that exit holds no pointer into the main thread's stack" \
	"$(grep -q '^exitcheck:' "$exit_log" && echo 1 || echo 0)" \
	"$(grep '^exitcheck:' "$exit_log" || echo "no worker running at exit with its argument there")"
start_b
sleep 1
check "the changes answered before that SIGTERM are served after it" \
	"$(settings check --name "$name" > "$TMP/check.log" 2>&1; echo $?)" "$(tail -1 "$TMP/check.log")"
stop_b

# 5. a card that stops taking syncs once the changes are on it, then one more change
J=dead
start_b slow
sleep 2
settings set --name "board medium, before the card failed" > "$TMP/set.log" 2>&1 || echo "  set: $(tail -2 "$TMP/set.log")"
sleep 3
: > "$TMP/dead"
settings set --name "board medium, the card failing" > "$TMP/set.log" 2>&1 || echo "  set: $(tail -2 "$TMP/set.log")"
sleep 3
kill -USR1 "$CB"; sleep 0.3
told=$(grep -c '^saved state media: fdatasync failed' "$LOG" || true)
dumped=$(grep '^saved state media: writer running' "$LOG" | tail -1)
check "a card failing every sync: the failure is logged as it happens, and SIGUSR1's media line says the card is failing" \
	"$([ "$told" -ge 1 ] && echo "$dumped" | grep -q '| card: fdatasync failing for [0-9]* ms' && echo 0 || echo 1)" \
	"lines told: $told; $dumped"
term_b "$BOUND_MS"
rm -f "$TMP/dead"
exit_log=$LOG
media=$(grep '^saved state media' "$exit_log" | tail -1)
check "SIGTERM on that card: milan-ctrld exits within ${BOUND_MS} ms, its departure summary last, saying the save was not drained and the card is failing" \
	"$([ "$LATE" = 0 ] && summary_last "$exit_log" &&
	   echo "$media" | grep -q '^saved state media: NOT drained in [0-9]* ms .*| card: fdatasync failing' && echo 0 || echo 1)" \
	"exited after $TOOK ms; $(grep '^exit timing' "$exit_log" | tail -1); $media"
stop_b

# 6. a SIGTERM, the USB link worker not run from right after it marked its end
J=tail
start_b slow
sleep 2
: > "$TMP/tail"; sleep 0.5
term_b "$BOUND_MS"
rm -f "$TMP/tail"
exit_log=$LOG
check "SIGTERM, the USB link worker not run for ${STALL_MS} ms right after it marked its end: milan-ctrld exits within ${BOUND_MS} ms, its departure summary last" \
	"$([ "$LATE" = 0 ] && summary_last "$exit_log" && echo 0 || echo 1)" \
	"exited after $TOOK ms; $(grep '^exit timing' "$exit_log" | tail -1); last: $(tail -n 1 "$exit_log")"
stop_b

# 6b. a SIGTERM inside the debounce, the journal writer not run from right after its final unlock
J=drain
start_b slow END_STALL_THREAD=milan-nvm-file END_STALL_US=$((STALL_MS * 1000)) END_STALL_MARK="$TMP/drained"
sleep 2
settings set --name "board medium, the journal writer stalled at its end" > "$TMP/set.log" 2>&1 ||
	echo "  set: $(tail -2 "$TMP/set.log")"
sleep 0.5
term_b "$BOUND_MS"
exit_log=$LOG
media=$(grep '^saved state media' "$exit_log" | tail -1)
check "SIGTERM, the journal writer not run for ${STALL_MS} ms right after its final unlock: milan-ctrld exits within ${BOUND_MS} ms, the save drained, its departure summary last" \
	"$([ "$LATE" = 0 ] && [ -e "$TMP/drained" ] && summary_last "$exit_log" &&
	   echo "$media" | grep -q '^saved state media: drained' && echo 0 || echo 1)" \
	"exited after $TOOK ms; writer stalled at its end: $([ -e "$TMP/drained" ] && echo yes || echo no); $(grep '^exit timing' "$exit_log" | tail -1); $media"
stop_b

if [ "$fail" -ne 0 ]; then
	for f in "$TMP"/b*.log; do echo "--- $(basename "$f") ---"; tail -14 "$f"; done
	echo "nvm-board: FAIL"
	exit 1
fi
echo "nvm-board: PASS"
