#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# The saved state on the host (issue #13): milan-fpga's KLJ2 store on a journal
# file. Bridge A talks on veth0; bridge B's milan-ctrld keeps its journal.
#   1. a controller binds B to A; B's milan-ctrld is killed with SIGKILL (a power
#      cut, nothing flushed) once the store has written; restarted, B settles
#      on A's stream again with no controller: a fast connect (A6.1)
#   2. unbound, killed, restarted: B stays unbound (A6.2)
#   3. bind and unbind in a loop, SIGKILL at a random point, restart, every
#      round: the store always boots on an accepted slot, never a torn one (A6.3)
#   4. a controller sets an output's presentation time offset, edits an
#      output map and an input map, and names the entity
#      (tests/nvm_settings.py); killed once the store has written, restarted,
#      B serves all four as set (Milan v1.2 5.3.7.6, 5.3.9.1, 5.3.10.1)
#   5. on a medium 5 ms slow for each synced write (tests/slowsync.c), a
#      power cut once the binding log's window has passed after B answers a
#      BIND_RX or an UNBIND_RX (tests/durable.py), six rounds: restarted, B
#      holds what it answered, since its writer saves the binding to the
#      binding log, synced, within that window behind the response (Milan
#      v1.2 5.5.3.5.3; src/binding_log.h: BINDING_LOG_BEHIND_MS, 100 ms, and
#      the write, 5 ms here; killed 150 ms after). The first boot takes the
#      unbinding from the log over the store's binding of before (its
#      debounced save, a second after the change, not yet made), and each
#      response came within the 200 ms command timeout (Table 5.26). A kill
#      inside the window: tests/run-netns-acmp-stall.sh
#   6. an update to this model from the one it replaces, of the same shape
#      under another entity_model_id (src/model_update.h): B's journal, set
#      by a controller, is stamped as the earlier model's (tests/klj3.py) and B
#      boots with none of its own. It carries the earlier journal over, which
#      stays as it was: the offset, both maps and the entity_name are kept.
#      Once more with the earlier default name: the model's own name stands,
#      saved again under the new ID
# A binding restored at boot is a not-bound to bound change (Milan v1.2
# 5.3.8.10): the sink's bind count moves past the one the killed process left,
# so the media plane zeroes its counters for it.
#
# usage: run-netns-nvm.sh <build dir> [rounds]

set -e
HERE=$(cd "$(dirname "$0")" && pwd)

if [ "$1" != --inside ]; then
	B=$(realpath "${1:?usage: run-netns-nvm.sh <build dir> [rounds]}")
	exec unshare -rn sh "$0" --inside "$B" "${2:-20}"
fi
B=$2; ROUNDS=$3
TMP=$(mktemp -d)
DPA=/milan-dp-na-$$; DPB=/milan-dp-nb-$$; MDB=/milan-media-nb-$$
E="$HERE/../config/entity.conf"
cleanup() {
	kill $A $CB 2>/dev/null || true
	wait 2>/dev/null || true
	rm -f "/dev/shm$DPA" "/dev/shm$DPB" "/dev/shm$MDB"
	rm -rf "$TMP"
}
trap cleanup EXIT

ip link set lo up
ip link add veth0 address 02:00:00:00:00:01 type veth peer name veth1 address 02:00:00:00:00:02
ip link set veth0 up
ip link set veth1 up
sleep 0.2

"$B/milan-ctrld" -i veth0 -e "$E" -g none -n -d "$DPA" -N "$TMP/a.bin" > "$TMP/a.log" 2>&1 &
A=$!
# start B, and wait for its own datapath block: until then the block is the
# killed process's, and must not be read for the new one's state
start_b() {
	env ${SLOW:+LD_PRELOAD="$SLOW"} ${SLOW:+SLOWSYNC_US=$SLOW_US} \
		"$B/milan-ctrld" -i veth1 -e "$E" -g none -n -d "$DPB" -m "$MDB" -N "${JB:-$TMP/b.bin}" >> "$TMP/b.log" 2>&1 &
	CB=$!
	i=0
	while [ "$i" -lt 50 ] && [ "$("$B/milan-dp" "$DPB" 2>/dev/null | sed -n 's/^writer_pid=//p')" != "$CB" ]; do
		sleep 0.05; i=$((i + 1))
	done
}
fail=0
# The status is compared as text: under set -e a "$(test; echo $?)" whose test
# fails exits before its echo and gives "", which is a FAIL too.
check() { if [ "$2" = 0 ]; then echo "[PASS] $1: $3"; else echo "[FAIL] $1: $3"; fail=1; fi; }
sink() { "$B/milan-dp" "$DPB" 2>/dev/null | sed -n 's/^sink0=//p'; }
listening() { sink | grep -q listening:1; }
binds() { sink | sed -n 's/.*binds:\([0-9]*\).*/\1/p'; }
wait_listening() { # <seconds>
	i=0; while [ "$i" -lt $(($1 * 10)) ] && ! listening; do sleep 0.1; i=$((i + 1)); done; listening
}
boots() { grep -c '^saved state at boot' "$TMP/b.log"; }
last_boot() { grep '^saved state at boot' "$TMP/b.log" | tail -1; }

start_b
sleep 3        # MAAP on both, before the talker can answer a probe

# 1. bind, let the store write (1 s debounce), power cut, fast connect
python3 -I "$HERE/bind.py" veth0 020000fffe000002 020000fffe000001 0 0 >/dev/null
check "bound" "$(wait_listening 3; echo $?)" "$(sink)"
sleep 3
n0=$(binds)
kill -9 "$CB"; wait "$CB" 2>/dev/null || true
t0=$(date +%s%N)
start_b
# settled once the talker's next ENTITY_AVAILABLE is seen, then the probe: its TMR_ADVERTISE
# (5 s) and TMR_DELAY (0 to 4 s, Milan v1.2 Table 5.50) after the restart at most, so the
# window is two periods, as for the bind after A6.3 below. (The window was 5 s while the
# loop's clock, the random port TMR_DELAY draws from, stood still during the boot's storage
# work: the draws came out the same each run. The clock is current now, src/softfab.h.) A
# wait that runs out is a FAIL, not an exit under set -e.
ok=$(wait_listening 10 && echo 0 || echo 1)
t1=$(date +%s%N)
check "A6.1 binding survives a power cut; fast connect without a controller" \
	"$([ "$ok" = 0 ] && last_boot | grep -q 'bindings restored'; echo $?)" \
	"settled $(( (t1 - t0) / 1000000 )) ms after the restart; $(last_boot)"
n1=$(binds)
check "A6.1 the restored binding is counted on from the killed process's bind count" \
	"$([ -n "$n0" ] && [ "$n1" = $((n0 + 1)) ] && sink | grep -q 'bound:1'; echo $?)" "binds $n0 -> $n1: $(sink)"

# 2. unbind, power cut: stays unbound
python3 -I - <<'PY'
import socket, struct
s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(3)); s.bind(("veth0", 3))
pdu = struct.pack(">BBHQQQQHH", 0xFC, 8, 44, 0, 0x0200C0FFEE000001, 0x020000FFFE000001, 0x020000FFFE000002, 0, 0) \
    + b"\0" * 6 + struct.pack(">HHHHH", 0, 0x7171, 0, 0, 0)
s.send(bytes.fromhex("91e0f0010000") + s.getsockname()[4] + struct.pack(">H", 0x22F0) + pdu)
PY
sleep 3
kill -9 "$CB"; wait "$CB" 2>/dev/null || true
start_b
sleep 5
check "A6.2 an unbind survives a power cut" "$(listening && echo 1 || echo 0)" "$(sink)"
check "A6.2 restarted unbound: not bound, the bind count kept" \
	"$(sink | grep -q 'bound:0' && [ "$(binds)" = "$n1" ]; echo $?)" "binds $n1 -> $(binds): $(sink)"

# 3. power cuts at random points of bind/unbind, every round restarted
bad=0
r=0
while [ "$r" -lt "$ROUNDS" ]; do
	if [ $((r % 2)) -eq 0 ]; then
		python3 -I "$HERE/bind.py" veth0 020000fffe000002 020000fffe000001 0 0 >/dev/null 2>&1 || true
	else
		python3 -I - <<'PY'
import socket, struct
s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(3)); s.bind(("veth0", 3))
pdu = struct.pack(">BBHQQQQHH", 0xFC, 8, 44, 0, 0x0200C0FFEE000001, 0x020000FFFE000001, 0x020000FFFE000002, 0, 0) \
    + b"\0" * 6 + struct.pack(">HHHHH", 0, 0x7272, 0, 0, 0)
s.send(bytes.fromhex("91e0f0010000") + s.getsockname()[4] + struct.pack(">H", 0x22F0) + pdu)
PY
	fi
	# 0.8 to 1.6 s: before, during and after the store's write
	sleep "1.$(( (r * 37) % 7 ))"
	kill -9 "$CB"; wait "$CB" 2>/dev/null || true
	start_b
	sleep 0.5
	if ! kill -0 "$CB" 2>/dev/null || ! last_boot | grep -qE 'slot (A|B) ' || last_boot | grep -q 'read faults [1-9]' ||
	   ! last_boot | grep -q 'bindings restored'; then
		bad=$((bad + 1))
		echo "  round $r: $(last_boot)"
	fi
	r=$((r + 1))
done
check "A6.3 $ROUNDS power cuts: every boot judged an accepted slot, no read fault" "$bad" \
	"$(boots) boots, last: $(last_boot)"
# the journal still works after them: a bind is written and survives
python3 -I "$HERE/bind.py" veth0 020000fffe000002 020000fffe000001 0 0 >/dev/null 2>&1 || true
sleep 3
kill -9 "$CB"; wait "$CB" 2>/dev/null || true
start_b
# the restored binding settles once the talker's next ENTITY_AVAILABLE is seen: up to one
# re-advertise period (5 s, Milan v1.2 Table 5.50) after the restart, then the probe, so
# the window is two periods, not one
check "after them, a bind still survives a power cut" "$(wait_listening 10; echo $?)" "$(sink)"

# 4. a controller's settings: set, written (1 s debounce), power cut, served as set
settings() { python3 -I "$HERE/nvm_settings.py" "$@" --iface veth0 --mac 02:00:00:00:00:02 --media "$MDB" \
	--dp-bin "$B/milan-dp" --dp "$DPB"; }
check "a controller sets STREAM_OUTPUT 1's offset, edits STREAM_PORT_OUTPUT 0's and STREAM_PORT_INPUT 1's maps, names the ENTITY" \
	"$(settings set > "$TMP/set.log" 2>&1; echo $?)" "$(cat "$TMP/set.log")"
sleep 3
kill -9 "$CB"; wait "$CB" 2>/dev/null || true
start_b
sleep 1
check "the offset, both maps and the entity_name survive a power cut (Milan v1.2 5.3.7.6, 5.3.9.1, 5.3.10.1)" \
	"$(settings check > "$TMP/check.log" 2>&1; echo $?)" "$(cat "$TMP/check.log")"

# 5. a power cut once the window after B's answer has passed: the binding it answered is the
# one it restores, on a medium that takes SLOW_US for each synced write (tests/slowsync.c)
SLOW_US=5000
KILL_AFTER_MS=150
kill "$CB"; wait "$CB" 2>/dev/null || true
SLOW="$B/slowsync.so"
start_b
wait_listening 10 || true
wait_bound() { # <0|1>
	i=0
	while [ "$i" -lt 40 ] && ! sink | grep -q "bound:$1"; do sleep 0.05; i=$((i + 1)); done
	sink | grep -q "bound:$1"
}
lost=0; worst=0; took=""
logged0=$(grep -c 'binding log: 1 binding newer than the store' "$TMP/b.log" || true)
r=0
while [ "$r" -lt 6 ]; do
	if [ $((r % 2)) -eq 0 ]; then kind=unbind; want=0; else kind=bind; want=1; fi
	out=$(python3 -I "$HERE/durable.py" "$kind" veth0 020000fffe000002 020000fffe000001 "$CB" $((0x7400 + r)) \
		"$KILL_AFTER_MS" || true)
	wait "$CB" 2>/dev/null || true
	us=$(echo "$out" | sed -n 's/.* status 0 after \([0-9]*\) us,.*/\1/p')
	start_b
	if [ -z "$us" ] || ! wait_bound "$want"; then
		lost=$((lost + 1))
		echo "  round $r ($kind): $out; restarted: $(sink)"
	fi
	took="$took ${us:-none}"
	if [ "$r" -eq 0 ]; then
		first=$(( $(grep -c 'binding log: 1 binding newer than the store' "$TMP/b.log" || true) - logged0 ))
	fi
	if [ -n "$us" ] && [ "$us" -gt "$worst" ]; then worst=$us; fi
	r=$((r + 1))
done
check "a power cut $KILL_AFTER_MS ms after each BIND_RX or UNBIND_RX response, past the binding log's window, keeps what it answered (Milan v1.2 5.5.3.5.3)" "$lost" \
	"6 rounds, response latencies in us:$took"
check "each response, its binding saved behind it, within the 200 ms command timeout (Milan v1.2 Table 5.26)" \
	"$([ "$worst" -lt 200000 ]; echo $?)" "worst $worst us"
check "the first restart, its store still holding the binding of before, took the UNBIND_RX's from the binding log" \
	"$([ "$first" -eq 1 ]; echo $?)" "$first boot of 1 (binding_log.h)"

# 6. an update from the model this one replaces: its journal carried over, a former default name replaced
OLD=1BC5BBEE031383
NEW=$(sed -n 's/^entity_model_id=0x//p' "$E")
DEFAULT=$(sed -n 's/^  name: "\([^"]*\)".*/\1/p' "$HERE/../config/endstation_pb2_bridge.yaml")
check "this model's entity_model_id is not the one it replaces, 0x$OLD (IEEE 1722.1-2021 6.2.2.8)" \
	"$([ "$NEW" != "$OLD" ]; echo $?)" "0x$NEW"
SLOW=
JB="$TMP/journal-$NEW.bin"
update() { # <entity_name a controller sets before the update>
	kill "$CB"; wait "$CB" 2>/dev/null || true
	rm -f "$JB" "$JB.bindings" "$TMP/journal-$OLD.bin" "$TMP/journal-$OLD.bin.migrated"
	start_b
	settings set --name "$1" > "$TMP/set6.log" 2>&1 || echo "  set: $(cat "$TMP/set6.log")"
	sleep 3
	kill "$CB"; wait "$CB" 2>/dev/null || true
	python3 -I "$HERE/klj3.py" stamp "$JB" "$TMP/journal-$OLD.bin" "$OLD" > /dev/null || echo "  stamp: none sealed"
	rm -f "$JB" "$JB.bindings"
	sum=$(cksum < "$TMP/journal-$OLD.bin")
	start_b
	sleep 1
}
update "renamed by a controller"
check "an update keeps a controller's offset, both maps and its entity_name" \
	"$(settings check > "$TMP/check6.log" 2>&1; echo $?)" "$(cat "$TMP/check6.log")"
check "the update carried the earlier model's journal over, and left it as it was" \
	"$(grep -q "journal-$NEW.bin carried from model" "$TMP/b.log" &&
	   [ "$(cksum < "$TMP/journal-$OLD.bin")" = "$sum" ]; echo $?)" "$(last_boot)"
update "PocketBeagle 2 bridge"
check "an update replaces the earlier default entity_name with the model's own, the rest kept" \
	"$(settings check --name "$DEFAULT" > "$TMP/check6.log" 2>&1; echo $?)" "$(cat "$TMP/check6.log")"
sleep 3
check "the model's own name saved again, under the new ID" \
	"$(python3 -I "$HERE/klj3.py" newest "$JB" "$DEFAULT" > "$TMP/newest6.log" 2>&1 &&
	   grep -q "model 00$(echo "$NEW" | tr A-F a-f)," "$TMP/newest6.log"; echo $?)" "$(cat "$TMP/newest6.log")"
kill -9 "$CB"; wait "$CB" 2>/dev/null || true
start_b
sleep 1
check "after a power cut, still the model's own name" \
	"$(settings check --name "$DEFAULT" > "$TMP/check6.log" 2>&1; echo $?)" "$(cat "$TMP/check6.log")"

if [ "$fail" -ne 0 ]; then
	echo "--- B ---"; tail -40 "$TMP/b.log"
	echo "nvm: FAIL"
	exit 1
fi
echo "nvm: PASS"
