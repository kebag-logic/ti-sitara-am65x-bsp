#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Run with the kit BusyBox. Real ifup, addresses and bidirectional AF_PACKET.
set -eu
if [ "$1" != --inside ]; then
	exec unshare -rnm sh "$0" --inside "$(realpath "$1")"
fi
busy=$2
mount --make-rprivate /
. "$(dirname "$0")/avb-early-fixture.sh"
mount --bind "$t/etc" /etc
mount --bind "$t/run" /run
mkdir -p /etc/network/if-pre-up.d /etc/network/if-up.d /etc/network/if-down.d /etc/network/if-post-down.d
ln -s "$busy" "$t/bin/ifdown"
ln -s "$busy" "$t/bin/ifup"
ln -s "$busy" "$t/bin/run-parts"
# BusyBox creates a fresh environment for hooks, as on the bridge.
cat > /etc/network/if-pre-up.d/avb-pause <<HOOK
#!/bin/sh
export TRACE="$TRACE" AVB_RUN_DIR="$AVB_RUN_DIR"
exec sh "$t/hook"
HOOK
chmod +x /etc/network/if-pre-up.d/avb-pause
cat > /etc/network/if-method <<HOOK
#!/bin/sh
export TRACE="$TRACE" AVB_RUN_DIR="$AVB_RUN_DIR"
# A test control file survives BusyBox rebuilding the hook environment.
[ ! -r "$t/fail" ] || export FAIL_CALL="\$(cat "$t/fail")"
exec sh "$t/method" "\$@"
HOOK
chmod +x /etc/network/if-method
ipreal=/usr/bin/ip
$ipreal link add eth0 type veth peer name controller
$ipreal link set controller up
# The private bridge port models the MAC gate independently of eth0 IFF_UP.
# The separate driver model exercises the actual gate code against registers.
$ipreal link add br0 type bridge
$ipreal link set br0 up
$ipreal link add dut-peer type veth peer name dut
$ipreal link set dut-peer master br0
$ipreal link set controller master br0
$ipreal link set dut-peer up
$ipreal link set dut up
gate() { bridge link set dev dut-peer state "$1"; }
open_eth() { $ipreal link set eth0 up; gate 0; }
# The shaper stub supplies hardware effects at the production call sites.
cat > "$t/usr/sbin/avb-shaper.sh" <<STUB
#!/bin/sh
echo "shaper \$*" >> "$TRACE"
case "\$1" in
attach) $ipreal link set eth0 up; bridge link set dev dut-peer state 0 ;;
admit) bridge link set dev dut-peer state 3 && echo armed > "$TRACE.gate" ;;
admitted) [ "\$(cat "$TRACE.gate")" = armed ] ;;
esac
STUB
cat > "$t/bin/ip" <<STUB
#!/bin/sh
echo "ip \$*" >> "$TRACE"
if [ "\$*" = "link set eth0 down" ]; then
	bridge link set dev dut-peer state 0
	echo held > "$TRACE.gate"
fi
exec $ipreal "\$@"
STUB
cat > "$t/static" <<PROFILE
auto eth0
iface eth0 inet static
	address 192.0.2.13
	netmask 255.255.255.0
PROFILE
reset_port() {
	reset_boot
	gate 0
	rm -f "$t/fail"
	$ipreal link set eth0 down
	$ipreal addr flush dev eth0
	cp "$t/static" /etc/network/interfaces
}
packet() { python3 -I "$(dirname "$0")/avb-gate-packet.py" "$1"; }
ifup() { "$t/bin/ifup" -f -v -i /etc/network/interfaces eth0; }

# Start with a ready peer. A placement refusal never admits either direction.
reset_port; s05; packet blocked
export FAIL_CALL="avb-irq.sh napi"
reject s07; packet blocked; reject s95; no_stack

# Delay actual placement. Sample while it waits and after admission.
reset_port; s05
cp "$t/usr/sbin/avb-irq.sh" "$t/irq"
cat > "$t/usr/sbin/avb-irq.sh" <<STUB
#!/bin/sh
if [ "\$1" = napi ]; then
	touch "$t/placing"
	while [ ! -e "$t/release" ]; do sleep 0.02; done
fi
exec "$t/irq" "\$@"
STUB
s07 & early=$!
for i in $(seq 1 200); do [ ! -e "$t/placing" ] || break; sleep 0.02; done
test -e "$t/placing"; packet blocked
touch "$t/release"; wait "$early"; packet forwarded
cp "$t/irq" "$t/usr/sbin/avb-irq.sh"
ifup; s95

for open in no yes; do
	reset_port
	if [ "$open" = yes ]; then echo "    pre-up $ipreal link set eth0 up" >> /etc/network/interfaces; fi
	echo "    pre-up false" >> /etc/network/interfaces
	# A fresh driver open begins with a held MAC, even from a stanza command.
	open_eth; $ipreal link set eth0 down
	s05; s07; reject ifup
	packet blocked; reject s95; reject s95; no_stack
done
reset_port
echo "    hwaddress ether 02:00:00:00:00:13" >> /etc/network/interfaces
s05; s07; ifup
grep -qx eth0=eth0 /run/ifstate
$ipreal link show eth0 | grep -q 02:00:00:00:00:13
s95; packet forwarded

reset_port; s05
export FAIL_CALL="milan-bridge.sh start"
reject s07; ifup; reject s95
$ipreal -4 addr show eth0 | grep -q "192.0.2.13/24"
grep -qx "milan-bridge.sh stop" "$TRACE"
grep -qx "avb-gptp.sh stop" "$TRACE"
echo "PASS delayed and refused placement, two refused custom stanzas, custom MAC, management IPv4 after bridge failure"


# An arbitrary run-parts guard also owns a plain stanza. The S05 shortcut
# must defer before opening it. Inspect the wire inside the final guard.
for custom in yes no; do
	reset_port
	if [ "$custom" = yes ]; then echo "    hwaddress ether 02:00:00:00:00:13" >>/etc/network/interfaces; fi
	cat > /etc/network/if-pre-up.d/zz-owner-check <<GUARD
#!/bin/sh
python3 -I "$(realpath "$(dirname "$0")/avb-gate-packet.py")" blocked || exit 2
echo held > "$t/guard-ran"
exit 1
GUARD
	chmod +x /etc/network/if-pre-up.d/zz-owner-check
	s05; s07; reject ifup; test -f "$t/guard-ran"; packet blocked
	test ! -s /run/ifstate; reject s95; no_stack
	rm -f /etc/network/if-pre-up.d/zz-owner-check "$t/guard-ran"
done
reset_port
echo "    hwaddress ether 02:00:00:00:00:13" >> /etc/network/interfaces
s05; s07; ifup
export FAIL_CALL="avb-irq.sh napi-verify"
reject s95; packet blocked; no_stack; grep -qx failed "$t/run/avb.boot"

# A second open gets new queue IDs and must execute placement and
# admission again. Preserve IP/MAC and healthy bidirectional traffic.
reset_port
echo "    hwaddress ether 02:00:00:00:00:13" >> /etc/network/interfaces
s05; s07; ifup; s95
for placement in allowed refused; do
	"$t/bin/ifdown" -v -i /etc/network/interfaces eth0
	gate 0; echo held > "$TRACE.gate"; : > "$TRACE"
	if [ "$placement" = refused ]; then
		echo "avb-irq.sh napi" > "$t/fail"
		reject ifup; packet blocked; test ! -s /run/ifstate
	else
		ifup; packet forwarded
		$ipreal -4 addr show eth0 | grep -q 192.0.2.13/24
		$ipreal link show eth0 | grep -q 02:00:00:00:00:13
		test ! -e "$t/run/avb.boot"
		grep -qx 'avb-irq.sh napi' "$TRACE"
		test "$(grep -cx 'shaper admit 1' "$TRACE")" -eq 1
	fi
done

# BusyBox DHCP must see an admitted wire before its first transmit.
reset_port
cat > /etc/network/interfaces <<PROFILE
auto eth0
iface eth0 inet dhcp
	hwaddress ether 02:00:00:00:00:14
PROFILE
cat > "$t/bin/udhcpc" <<DHCP
#!/bin/sh
python3 -I "$(realpath "$(dirname "$0")/avb-gate-packet.py")" forwarded || exit 1
echo ready > "$t/dhcp-wire"
DHCP
chmod +x "$t/bin/udhcpc"
s05; s07; ifup; test -e "$t/dhcp-wire"; s95
# A post-up refusal must roll the now admitted port back synchronously.
reset_port
echo '    up false' >> /etc/network/interfaces
s05; s07; reject ifup; packet blocked; test ! -s /run/ifstate; reject s95
echo "PASS last pre-up veto, post-up rollback and drift, per-open placement and DHCP transmit"
