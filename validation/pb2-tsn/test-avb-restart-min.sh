#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# S95avb restart: the RX steering is installed after the PHY attach (the boot
# order), so the PHY trains during it; admission comes after the PHY readback
# and the policy verify; every failure ends with the port closed and no stack.
set -eu
. "$(dirname "$0")/avb-early-fixture.sh"
restart() { "$t/etc/init.d/S95avb" restart; }
pos() { grep -nx "$1" "$TRACE" | head -n 1 | cut -d: -f1; }
before() { a=$(pos "$1"); b=$(pos "$2"); [ -n "$a" ] && [ -n "$b" ] && [ "$a" -lt "$b" ] || { echo "FAIL: '$1' not before '$2'" >&2; cat "$TRACE" >&2; exit 1; }; }
reset_boot; echo armed > "$TRACE.gate"
restart
cat > "$t/expected" <<'TRACE'
milan-bridge.sh stop
avb-gptp.sh stop
ip link set eth0 down
ip link set eth0 allmulticast off
avb-prio.sh stop
avb-shaper.sh stop
avb-cgroup.sh daemons
avb-irq.sh pin
avb-shaper.sh admitted
avb-shaper.sh queues
avb-shaper.sh attach
ip link set eth0 allmulticast on
avb-prio.sh start
avb-irq.sh napi
avb-shaper.sh verify
avb-link.sh check
avb-shaper.sh admit
avb-gptp.sh start
milan-bridge.sh start
TRACE
sed 's/^avb-cgroup.sh daemons .*/avb-cgroup.sh daemons/' "$TRACE" | diff -u "$t/expected" -
# the owner's invariants hold in order: strict queues before the PHY attaches,
# PAUSE/EEE read back from the PHY and the live policy verified before admission
before 'avb-shaper.sh queues' 'avb-shaper.sh attach'
before 'avb-shaper.sh attach' 'avb-prio.sh start'
before 'avb-prio.sh start' 'avb-shaper.sh verify'
before 'avb-link.sh check' 'avb-shaper.sh admit'
before 'avb-shaper.sh admit' 'milan-bridge.sh start'
[ ! -e "$t/run/avb.stopped" ]
echo "PASS restart order"
for failure in 'avb-shaper.sh queues' 'avb-shaper.sh attach' 'avb-prio.sh start' 'avb-irq.sh napi' \
	'avb-shaper.sh verify' 'avb-link.sh check' 'avb-shaper.sh admit'; do
	reset_boot; echo armed > "$TRACE.gate"; export FAIL_CALL="$failure"
	reject restart; no_stack
	[ "$(tail -n 1 "$TRACE")" = 'ip link set eth0 down' ] || { echo "FAIL: $failure did not end closed" >&2; cat "$TRACE" >&2; exit 1; }
	[ "$(cat "$TRACE.gate")" = held ]
done
echo "PASS every start failure closes the port, no stack"
