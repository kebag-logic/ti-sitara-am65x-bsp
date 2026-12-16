#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Exercise the installed init entry points, including rcS continuing after an error.
set -eu
. "$(dirname "$0")/avb-early-fixture.sh"
reset_boot
s05; s07; sh "$t/hook"; s95
cat > "$t/expected" <<'TRACE'
avb-shaper.sh queues
avb-shaper.sh attach
ip link set eth0 allmulticast on
avb-link.sh train
avb-prio.sh start
avb-link.sh check
S41ptp0prio start
S51cgroups start
avb-cgroup.sh daemons
avb-irq.sh napi
avb-shaper.sh verify
avb-link.sh check
avb-shaper.sh admit
avb-gptp.sh start
milan-bridge.sh start
avb-shaper.sh admitted
avb-shaper.sh verify
avb-link.sh check
avb-shaper.sh admitted
avb-irq.sh napi-verify
TRACE
sed 's/^avb-cgroup.sh daemons .*/avb-cgroup.sh daemons/' "$TRACE" | diff -u "$t/expected" -
for failure in 'avb-shaper.sh queues' 'avb-prio.sh start' 'avb-shaper.sh attach' 'avb-link.sh train' 'avb-link.sh check'; do
	reset_boot; export FAIL_CALL="$failure"
	reject s05; s07; reject sh "$t/hook"; reject s95
	no_stack; grep -qx 'ip link set eth0 down' "$TRACE"
	# S05's output reaches only the console: the kernel log names the step and keeps what it said
	case "$failure" in
	'avb-shaper.sh queues') step=prepare_queues ;;
	'avb-shaper.sh attach') step=attach_port ;;
	'avb-link.sh check') step=link_check ;;
	*) step=$failure ;;
	esac
	grep -qxF "<3>S95avb: prepare-boot: $step: refused: $failure" "$AVB_KMSG"
	grep -qxF "<3>S95avb: prepare-boot: $step exited 1: eth0 taken down, no AVB stack" "$AVB_KMSG"
	grep -qxF "refused: $failure" "$t/run/avb/prepare-boot.out"
done
reset_boot; s05; [ ! -e "$AVB_KMSG" ]
for failure in 'avb-shaper.sh verify' 'avb-link.sh check' 'avb-irq.sh napi' 'S51cgroups start' 'S41ptp0prio start' 'avb-shaper.sh admit'; do
	reset_boot; s05; export FAIL_CALL="$failure"
	reject s07; reject sh "$t/hook"; reject s95; no_stack
done
reset_boot; s05; s07; export FAIL_CALL='avb-link.sh check'
reject s95
grep -qx 'milan-bridge.sh stop' "$TRACE"
grep -qx 'avb-gptp.sh stop' "$TRACE"
grep -qx 'ip link set eth0 down' "$TRACE"
reset_boot; export FAIL_CALL='avb-link.sh check'
reject s95; no_stack
# the bridge has a persistent static IP. S05 opens L2 and S40 retains the address.
reset_boot
cat > "$t/etc/network/interfaces" <<'PROFILE'
auto lo
iface lo inet loopback
auto eth0
iface eth0 inet static
	address 192.0.2.13
	netmask 255.255.255.0
PROFILE
s05
[ "$(cat "$t/run/avb.boot")" = prepared ]
s07
[ "$(cat "$t/run/avb.boot")" = started ]
grep -qx 'milan-bridge.sh start' "$TRACE"
sh "$t/hook"; s95
[ "$(grep -cx 'avb-shaper.sh attach' "$TRACE")" -eq 1 ]
[ "$(grep -cx 'milan-bridge.sh start' "$TRACE")" -eq 1 ]
reset_boot; s05; echo refused > "$t/run/avb/relay"
reject s07; reject sh "$t/hook"; reject s95; no_stack
echo placed > "$t/run/avb/relay"
# Defer a profile that changes the MAC before opening the port.
echo '	hwaddress ether 02:00:00:00:00:13' >> "$t/etc/network/interfaces"
reset_boot
s05; s07
[ ! -s "$TRACE" ]
# The pre-up hook runs after any stanza pre-up. Set its requested MAC
# before the open. S95 needs the separate receipt written by BusyBox.
export METHOD=static IF_HWADDRESS='ether 02:00:00:00:00:13'
sh "$t/hook"; method prepare
[ "$(cat "$t/run/avb.boot")" = ifup ]
awk '/ip link set eth0 address/ {mac=1} /avb-shaper.sh attach/ {if (!mac) exit 1}' "$TRACE"
reject s95; no_stack
reset_boot; s05; sh "$t/hook"; method prepare
echo eth0=eth0 > "$t/run/ifstate"; s95
[ "$(grep -cx 'avb-shaper.sh attach' "$TRACE")" -eq 1 ]
[ "$(grep -cx 'milan-bridge.sh start' "$TRACE")" -eq 1 ]
reset_boot; s05; export FAIL_CALL='avb-shaper.sh attach'
sh "$t/hook"; reject method prepare; reject s95; no_stack
cp "$overlay/etc/network/interfaces" "$t/etc/network/interfaces"
for failure in 'avb-gptp.sh start' 'milan-bridge.sh start'; do
	reset_boot; s05; export FAIL_CALL="$failure"
	reject s07; sh "$t/hook"; reject s95
	grep -qx 'milan-bridge.sh stop' "$TRACE"
	grep -qx 'avb-gptp.sh stop' "$TRACE"
	[ "$(cat "$TRACE.gate")" = armed ]
done
echo "PASS early/late admission, failed ifup, service unwind and management port"

# The SK at boot, 12-14: no PHY attached when S05 checks it, and no link.
# PENDING is no failure: the port is admitted, the stack starts, and the
# policy is checked again in the background, for this open, once it reads.
reset_boot; export PENDING_CALL='avb-link.sh check'
s05; [ "$(cat "$t/run/avb.boot")" = prepared ]
# S05 admits nothing: its PENDING starts no verifier, the admission's check does
! grep -q 'verify-pending' "$TRACE"
s07; [ "$(cat "$t/run/avb.boot")" = started ]
grep -qx 'milan-bridge.sh start' "$TRACE"
[ "$(cat "$TRACE.gate")" = armed ]
! grep -qx 'ip link set eth0 down' "$TRACE"
traced_soon 'avb-link.sh verify-pending 1'
[ "$(cut -d' ' -f2 "$t/run/avb/link-verify")" = 1 ]
echo "PASS no PHY attached at boot: admitted, stack started, its open (1) checked again later"
# the late start, admitted and locked: its PENDING check starts a verifier of
# its own, outside the lock (link-refused takes it)
sh "$t/hook"; s95
[ "$(cat "$TRACE.gate")" = armed ]
i=0; until [ "$(grep -cx 'avb-link.sh verify-pending 1' "$TRACE")" -ge 2 ]; do
	i=$((i + 1)); [ "$i" -le 50 ] || exit 1; sleep 0.1
done
! grep -q '^verifier locked=1$' "$TRACE"
echo "PASS PENDING on an admitted port (the late start): a verifier, never with the admission lock"
# One verifier: a second replaces the first, stop ends the last.
reset_boot; export PENDING_CALL='avb-link.sh check' VERIFIER_RUNS=1
s05; s07; traced_soon 'avb-link.sh verify-pending 1'; verifier
read -r first _ < "$t/run/avb/link-verify"
sh "$t/hook"; s95
i=0; until [ "$(grep -cx 'avb-link.sh verify-pending 1' "$TRACE")" -ge 2 ]; do
	i=$((i + 1)); [ "$i" -le 50 ] || exit 1; sleep 0.1
done
read -r second _ < "$t/run/avb/link-verify"
[ "$first" != "$second" ] && verifier
i=0; while [ -e "/proc/$first" ]; do i=$((i + 1)); [ "$i" -le 50 ] || exit 1; sleep 0.1; done
"$t/etc/init.d/S95avb" stop
[ ! -e "$t/run/avb/link-verify" ]
i=0; while [ -e "/proc/$second" ]; do i=$((i + 1)); [ "$i" -le 50 ] || exit 1; sleep 0.1; done
echo "PASS one verifier: the next one replaces it, stop ends it"
# A violation the PHY shows, read late, refuses the port of the open checked
# and keeps the stack; an earlier open's, or one after a stop, refuses nothing.
reset_boot; s05; s07
"$t/etc/init.d/S95avb" link-refused 0
[ "$(cat "$TRACE.gate")" = armed ] && ! grep -qx 'ip link set eth0 down' "$TRACE"
reject "$t/etc/init.d/S95avb" link-refused 1
[ "$(cat "$TRACE.gate")" = held ] && grep -qx 'ip link set eth0 down' "$TRACE"
! grep -qx 'milan-bridge.sh stop' "$TRACE"
reset_boot; s05; s07; : > "$t/run/avb.stopped"
"$t/etc/init.d/S95avb" link-refused 1
[ "$(cat "$TRACE.gate")" = armed ] && ! grep -qx 'ip link set eth0 down' "$TRACE"
echo "PASS a violation shown late: its open refused, the stack kept; another open's or one after a stop refuses nothing"
# The port closed after S05 prepared it: opened again, then admitted.
reset_boot; s05; echo 0x1002 > "$NETFLAGS"
s07; [ "$(cat "$t/run/avb.boot")" = started ]
[ "$(grep -cx 'avb-shaper.sh attach' "$TRACE")" -eq 2 ]
awk '/avb-shaper.sh attach/ {n++} /avb-shaper.sh admit$/ {if (n != 2) exit 1}' "$TRACE"
grep -qx 'milan-bridge.sh start' "$TRACE"
echo "PASS the port closed after S05: opened again and admitted"
# A verified violation at S05 still blocks, as before (the loop above).


# Revalidate the queue IDs of this PM open. Ignore a delayed event from
# the prior open and keep a refused placement closed.
reset_boot
echo 0x1003 > "$t/sys/class/net/eth0/flags" # PM and a plain reopen keep IFF_UP
AVB_OPEN_ID=0 "$t/etc/init.d/S95avb" resume-port
[ ! -s "$TRACE" ]
AVB_OPEN_ID=1 "$t/etc/init.d/S95avb" resume-port
grep -qx 'avb-shaper.sh resume-phy' "$TRACE"
grep -qx 'avb-irq.sh napi' "$TRACE"
[ "$(cat "$TRACE.gate")" = armed ]
reset_boot; echo 0x1003 > "$t/sys/class/net/eth0/flags"
export AVB_OPEN_ID=1 FAIL_CALL='avb-irq.sh napi'
reject "$t/etc/init.d/S95avb" resume-port
[ "$(cat "$TRACE.gate")" = held ]
# S95avb stop closed the port on purpose, or the port is down again.
reset_boot; echo 0x1003 > "$t/sys/class/net/eth0/flags"
: > "$t/run/avb.stopped"
"$t/etc/init.d/S95avb" resume-port
[ ! -s "$TRACE" ] && [ "$(cat "$TRACE.gate")" = held ]
rm -f "$t/run/avb.stopped"
echo 0x1002 > "$t/sys/class/net/eth0/flags"
"$t/etc/init.d/S95avb" resume-port
[ ! -s "$TRACE" ] && [ "$(cat "$TRACE.gate")" = held ]
echo "PASS PM event, stale open ID and refused PM placement"
echo "PASS no re-admission after S95avb stop or for a port closed again"
