#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# A burst of administrative reopens (ip link set eth0 down; up, back to back)
# while resume-port admits an earlier open. Each reopen gives the port a new
# open ID and holds it; each raises its own AVB_OPEN_ID event, queued behind
# the one being served. Whatever step the reopen or the close lands in, the
# event it superseded must leave quietly: the stack is never stopped, the port
# never taken down, and the newer event admits the newer open. A port closed
# for good stays down with the stack alive. A real refusal for the current
# open still takes the port down, with the stack alive.
set -eu
. "$(dirname "$0")/avb-early-fixture.sh"
id="$t/sys/class/net/eth0/avb_open_id"
flags="$t/sys/class/net/eth0/flags"
# The driver's side: an admission names the current, open port
# (avb-shaper.sh admit <id> is refused for another id or a closed port).
# An action may land during a call, before its effect: AT names the call,
# ACTION what happens (reopen or close).
for s in "$t"/usr/sbin/*.sh "$t/bin/ip"; do
	sed -i -e '/^if \[ "\$call" = "avb-shaper.sh admit 1" \]/d' \
		-e '/^echo "\$call" >> "\$TRACE"$/a\
if [ "${call% [0-9]*}" = "${AT:-}" ] \&\& [ ! -e "$TRACE.done" ]; then : > "$TRACE.done"; sh "$TRACE.$ACTION"; fi\
case "$call" in "avb-shaper.sh admit "*) [ "${call##* }" = "$(cat "$OPEN_ID")" ] \&\& [ $(($(cat "$FLAGS") \& 1)) -ne 0 ] || { echo "$call refused" >> "$TRACE"; exit 1; }; call="avb-shaper.sh admit" ;; esac' "$s"
done
export OPEN_ID="$id" FLAGS="$flags"
cat > "$TRACE.reopen" <<EOF
echo \$((\$(cat "$id") + 1)) > "$id"
echo held > "$TRACE.gate"
EOF
cat > "$TRACE.close" <<EOF
echo 0x1002 > "$flags"
echo held > "$TRACE.gate"
EOF
resume() { AVB_OPEN_ID=$(cat "$id") "$t/etc/init.d/S95avb" resume-port; }
stack_kept() {
	if grep -Eq '^(milan-bridge|avb-gptp)\.sh stop$' "$TRACE"; then
		echo "FAIL $1: the resume stopped the AVB stack" >&2
		sed 's/^/    /' "$TRACE" >&2
		exit 1
	fi
}
steps='avb-irq.sh pin|avb-shaper.sh resume-phy|avb-irq.sh napi|avb-shaper.sh verify|avb-link.sh check|avb-shaper.sh admit'
n=0
IFS='|'
for at in $steps; do
	unset IFS
	# Ending up: a reopen lands in this step of the first event's admission.
	reset_boot; rm -f "$TRACE.done"; echo 0x1003 > "$flags"
	export AT="$at" ACTION=reopen
	ev=$(cat "$id")
	rc=0; AVB_OPEN_ID=$ev "$t/etc/init.d/S95avb" resume-port || rc=$?
	stack_kept "reopen in '$at'"
	[ "$rc" = 0 ] || { echo "FAIL reopen in '$at': superseded event failed" >&2; exit 1; }
	! grep -qx 'ip link set eth0 down' "$TRACE" || { echo "FAIL reopen in '$at': port taken down" >&2; exit 1; }
	[ "$(cat "$id")" -gt "$ev" ]
	resume                                     # the newer open's own event
	[ "$(cat "$TRACE.gate")" = armed ] || { echo "FAIL reopen in '$at': newer open not admitted" >&2; exit 1; }
	stack_kept "reopen in '$at', newer event"
	# Ending down: the port is closed during this step and stays closed.
	reset_boot; rm -f "$TRACE.done"; echo 0x1003 > "$flags"
	export ACTION=close
	rc=0; resume || rc=$?
	stack_kept "close in '$at'"
	[ "$rc" = 0 ] || { echo "FAIL close in '$at': superseded event failed" >&2; exit 1; }
	[ "$(cat "$TRACE.gate")" = held ]
	n=$((n + 2))
	IFS='|'
done
unset IFS AT ACTION
# The bench's pattern: 20 down/up pairs and 5 double toggles, each event
# served after the next reopen has already happened, then the last one.
reset_boot; echo 0x1003 > "$flags"
for k in $(seq 1 30); do
	ev=$(cat "$id")
	sh "$TRACE.reopen"
	AVB_OPEN_ID=$ev "$t/etc/init.d/S95avb" resume-port || { echo "FAIL burst event $k failed" >&2; exit 1; }
done
resume
[ "$(cat "$TRACE.gate")" = armed ]
stack_kept "30-event burst"
! grep -qx 'ip link set eth0 down' "$TRACE"
# A real refusal of the current open: port down, stack kept.
reset_boot; echo 0x1003 > "$flags"
export FAIL_CALL='avb-irq.sh napi'
if resume; then echo "FAIL a refused current open succeeded" >&2; exit 1; fi
grep -qx 'ip link set eth0 down' "$TRACE"
[ "$(cat "$TRACE.gate")" = held ]
stack_kept "refused current open"
echo "PASS $n superseded resumes (reopen or close in each step), a 30-event burst and a real refusal: stack kept"
