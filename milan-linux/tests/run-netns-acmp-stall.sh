#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# ACMP answered while the medium stalls, and the binding saved after its
# answer within its window (src/binding_log.h). A controller on veth0 drives
# bridge B's milan-ctrld on veth1, B preloaded with tests/slowsync.c so that
# each synced write takes STALL_US more, the pause before the write
# (SLOWSYNC_BEFORE=1): a write the pause holds has not reached the file.
#   1. every ACMP response leaves within 50 ms of its command, the stall
#      notwithstanding: BIND_RX, a rebind, UNBIND_RX, bursts over four sinks,
#      GET_RX_STATE, GET_TX_STATE (tests/acmp-stall.py latency). IEEE
#      1722.1-2021 Table 8.1 gives a controller 500 ms for DISCONNECT_RX
#      (UNBIND_RX) and 4500 ms for CONNECT_RX (BIND_RX)
#   2. the stall did hold the binding's saves: B logs a save of at least
#      STALL_US, once its writer has made the first
#   3. what B answered last is what B restores, killed (SIGKILL) once the
#      saves are done
#   4. KILLS rounds: B answers a BIND_RX, a rebind or an UNBIND_RX of sink 0,
#      whichever changes its binding, and is killed at a random point of the
#      round's share of 0 to past the save's window (STALL_US + 100 ms) by a
#      third, then restarted. Every boot: the store judged
#      a slot or none with no read fault, every slot of the binding log whole
#      (tests/acmp-stall.py log-check), and sink 0 bound as before the
#      command or as answered; past the window's end, as answered
#
# usage: run-netns-acmp-stall.sh <build dir> [kills] [stall_us]

set -e
HERE=$(cd "$(dirname "$0")" && pwd)

if [ "$1" != --inside ]; then
	B=$(realpath "${1:?usage: run-netns-acmp-stall.sh <build dir> [kills] [stall_us]}")
	exec unshare -rn sh "$0" --inside "$B" "${2:-10}" "${3:-1000000}"
fi
B=$2; KILLS=$3; STALL_US=$4
# a preload the loader cannot find is skipped with a warning: the stall would not happen
[ -f "$B/slowsync.so" ] || { echo "acmp-stall: no $B/slowsync.so (make $B/slowsync.so)"; exit 1; }
TMP=$(mktemp -d)
DPB=/milan-dp-st-$$; MDB=/milan-media-st-$$
E="$HERE/../config/entity.conf"
MODEL=$(sed -n 's/^entity_model_id=0x//p' "$E")
BEID=020000fffe000002
T1=020000fffe0000a1; T2=020000fffe0000a2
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

ctl() { python3 -I "$HERE/acmp-stall.py" "$@"; }
# start B, stalled unless STALL=0, and wait for its own datapath block, then for its entity to answer
start_b() {
	if [ "${STALL:-1}" = 1 ]; then
		env LD_PRELOAD="$B/slowsync.so" SLOWSYNC_US="$STALL_US" SLOWSYNC_BEFORE=1 \
			"$B/milan-ctrld" -i veth1 -e "$E" -g none -n -d "$DPB" -m "$MDB" -N "$TMP/b.bin" >> "$TMP/b.log" 2>&1 &
	else
		"$B/milan-ctrld" -i veth1 -e "$E" -g none -n -d "$DPB" -m "$MDB" -N "$TMP/b.bin" >> "$TMP/b.log" 2>&1 &
	fi
	CB=$!
	i=0
	while [ "$i" -lt 100 ] && [ "$("$B/milan-dp" "$DPB" 2>/dev/null | sed -n 's/^writer_pid=//p')" != "$CB" ]; do
		sleep 0.05; i=$((i + 1))
	done
	i=0
	while [ "$i" -lt 50 ] && ! ctl rx-state veth0 $BEID 0 > /dev/null 2>&1; do sleep 0.1; i=$((i + 1)); done
}
fail=0
check() { if [ "$2" = 0 ]; then echo "[PASS] $1: $3"; else echo "[FAIL] $1: $3"; fail=1; fi; }
last_boot() { grep '^saved state at boot' "$TMP/b.log" | tail -1; }
sink0() { ctl rx-state veth0 $BEID 0 | sed 's/^sink 0 //'; }

# B's journal and binding log made on a medium of the host's speed, then B stalled
STALL=0 start_b
sleep 1
kill "$CB"; wait "$CB" 2>/dev/null || true
start_b

# 1. every response within 50 ms
check "every ACMP response within 50 ms, each synced write stalled $((STALL_US / 1000)) ms (IEEE 1722.1-2021 Table 8.1: DISCONNECT_RX 500 ms)" \
	"$(ctl latency veth0 $BEID $T1 $T2 3 50 > "$TMP/latency.log" 2>&1; echo $?)" "$(cat "$TMP/latency.log")"

# 2. the stall held the binding's saves, once the writer made the first
i=0
while [ "$i" -lt 200 ] && [ "$(grep -c ': binding saved in' "$TMP/b.log")" -lt 1 ]; do sleep 0.1; i=$((i + 1)); done
worst=$(sed -n 's/.*: binding saved in \([0-9]*\) us.*/\1/p' "$TMP/b.log" | sort -n | tail -1)
check "the binding's saves took the stall" "$([ -n "$worst" ] && [ "$worst" -ge "$STALL_US" ]; echo $?)" \
	"longest save ${worst:-none} us"

# 3. the saves done, a kill: B restores what it answered last (sink 0 to T2/1, sink 3 to T1/2, the rest unbound)
sleep $((STALL_US * 6 / 1000000 + 1))
kill -9 "$CB"; wait "$CB" 2>/dev/null || true
STALL=0 start_b
state=$(ctl rx-state veth0 $BEID 0 1 2 3 4 | tr '\n' ' ')
check "the saves done, a kill: B restores what it answered last" \
	"$([ "$state" = "sink 0 bound $T2/1 sink 1 unbound sink 2 unbound sink 3 bound $T1/2 sink 4 unbound " ]; echo $?)" \
	"$state"
kill "$CB"; wait "$CB" 2>/dev/null || true

# 4. kills inside the window and past it
WIN_MS=$((STALL_US / 1000 + 100))
start_b
lost=0; kept=0; bad=0; r=0
before=$(sink0)
while [ "$r" -lt "$KILLS" ]; do
	# the next of bind to T1/0, bind to T2/1, unbind that changes the binding
	i=$r
	while :; do
		case $((i % 3)) in
			0) cmd="bind 0 $T1 0"; want="bound $T1/0" ;;
			1) cmd="bind 0 $T2 1"; want="bound $T2/1" ;;
			*) cmd="unbind 0 0 0"; want="unbound" ;;
		esac
		[ "$want" = "$before" ] || break
		i=$((i + 1))
	done
	# round r's share of 0 to WIN_MS * 4/3, a random point of it: inside the window, at its edge, after it
	share=$((WIN_MS * 4 / 3 / KILLS))
	at=$((r * share + $(od -An -N2 -tu2 /dev/urandom) % share))
	out=$(ctl answer veth0 $BEID $cmd $((0x7500 + r)) "$CB" "$at" 2>&1 || true)
	wait "$CB" 2>/dev/null || true
	log=$(ctl log-check "$TMP/b.bin.bindings" "$MODEL" 5 2>&1; echo "rc=$?")
	start_b
	now=$(sink0)
	boot=$(last_boot)
	ok=yes
	case "$out" in *"status 0 "*) ;; *) ok=no ;; esac
	case "$log" in *rc=0) ;; *) ok=no ;; esac
	echo "$boot" | grep -qE 'read faults 0 ' && echo "$boot" | grep -qE 'bindings (restored|blank)' || ok=no
	if [ "$now" = "$want" ] && [ "$want" != "$before" ]; then kept=$((kept + 1))
	elif [ "$now" = "$before" ] && [ "$want" != "$before" ]; then lost=$((lost + 1))
	elif [ "$now" != "$want" ]; then ok=no
	fi
	# past the window's end the answer must stand
	[ "$at" -lt "$WIN_MS" ] || [ "$now" = "$want" ] || ok=no
	if [ "$ok" != yes ]; then
		bad=$((bad + 1))
		echo "  round $r: $cmd killed at $at ms: $out | $log | before '$before' now '$now' | $boot"
	fi
	echo "  round $r: $cmd, kill $at ms after the answer (window $WIN_MS ms): before '$before', restored '$now'"
	before=$now
	r=$((r + 1))
done
check "$KILLS kills at random from 0 to $((WIN_MS * 4 / 3)) ms after the answer: store and binding log whole, the binding as before or as answered, as answered past $WIN_MS ms" \
	"$bad" "$kept kept, $lost lost inside the window"

kill "$CB"; wait "$CB" 2>/dev/null || true
if [ "$fail" -ne 0 ]; then
	echo "--- B ---"; tail -60 "$TMP/b.log"
	echo "acmp-stall: FAIL"
	exit 1
fi
echo "acmp-stall: PASS"
