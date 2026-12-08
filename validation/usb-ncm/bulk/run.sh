#!/bin/sh
# SPDX-License-Identifier: MIT
# Run as root inside a fresh, disposable Linux VM with the patched gadget
# modules, dummy_hcd, cdc_ncm, configfs, iproute2, tcpdump and iperf3.
# Install the bridge usb-net-priority.sh and its two .bpf files, and build
# markers.c as "markers" next to this script. Persist OUT for grade.py.
# One instance per boot. All created links belong to the VM's dummy bus.
set -eu
out=$(realpath "${1:?existing output directory}")
rate=${2:-50}
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
modprobe dummy_hcd ref_mbps="$rate"
[ "$(cat /sys/module/dummy_hcd/parameters/ref_mbps)" = "$rate" ]
modprobe libcomposite
modprobe cdc_ncm
g=/sys/kernel/config/usb_gadget/usbcap-test
mkdir "$g"
cd "$g"
echo 0x1d6b > idVendor
echo 0x0104 > idProduct
n=functions/ncm.cap
mkdir "$n"
echo "${QMULT:-1}" > "$n/qmult"
[ "$(cat "$n/bulk_mbps")" = 50 ]
for bad in 0 51; do
	if echo "$bad" > "$n/bulk_mbps" 2>/dev/null; then exit 1; fi
done
echo "$rate" > "$n/bulk_mbps"
cat "$n/bulk_mbps" > "$out/rate"
echo 'cap%d' > "$n/ifname"
echo 02:00:00:12:34:01 > "$n/dev_addr"
echo 02:00:00:12:34:02 > "$n/host_addr"
mkdir configs/c.1
ln -s "$PWD/$n" configs/c.1/
if echo 5 > "$n/bulk_mbps" 2>/dev/null; then exit 1; fi
echo dummy_udc.0 > UDC
dev=$(cat "$n/ifname")
usb-net-priority.sh "$dev"
ip addr add 192.0.2.1/24 dev "$dev"

# veth sender -> bridge -> Linux cdc_ncm -> dummy HCD -> f_ncm/u_ether.
# The separate namespace forces TCP across the endpoints in both directions.
host_nic() {
	for attempt in 1 2 3 4 5; do
		for nic in /sys/class/net/*; do
			if [ "$(cat "$nic/address")" = 02:00:00:12:34:02 ]; then
				basename "$nic"
				return
			fi
		done
		sleep 1
	done
	return 1
}
host=$(host_nic)
ip netns add flood
ip link add cv0 type veth peer name cv1 netns flood
# Keep the addressless bridge in its own namespace. Linux's weak host
# model can otherwise answer ARP on the bridge for the gadget's address.
ip netns add cable
ip link set "$host" netns cable
ip link set cv0 netns cable
ip -n cable link add cb0 type bridge stp_state 0 forward_delay 0
for nic in "$host" cv0; do ip -n cable link set "$nic" master cb0; ip -n cable link set "$nic" up; done
# Open the host data interface before the gadget reports carrier. The
# notification otherwise can arrive before cdc_ncm enables its status URB.
ip link set "$dev" promisc on up
ip -n cable link set cb0 up
ip -n flood link set cv1 address 02:00:00:12:34:03 up
ip -n flood addr add 192.0.2.2/24 dev cv1
wait_carrier() {
	for i in $(seq 1 30); do
		ip -n cable link show dev "$host" | grep -qw LOWER_UP && return 0
		sleep 1
	done
	return 1
}
wait_carrier
ip netns exec flood ping -c 2 -W 4 192.0.2.1 >/dev/null

case "${3:-suite}" in
rt-spin|rt-duty) exec sh "$here/rt.sh" "$dev" "$out" "$3" ;;
suite) ;;
*) exit 2 ;;
esac

# Submit one 32-segment UDP skb, then ADP while it drains at 2 Mbit/s.
if [ "$rate" = 2 ]; then
	ip netns exec flood tcpdump -i cv1 -Q in -U -s 100 -w "$out/gso.pcap" \
		'udp dst port 38271 or ether proto 0x22f0' 2>"$out/gso.log" &
	capture=$!
	sleep 1
	"$here/gso-priority" >"$out/issued.log"
	sleep 1
	kill -INT "$capture"
	wait "$capture"
fi

# Capture after traversal, with capture direction and a test-only marker.
ip netns exec flood tcpdump -Q in -i cv1 -s 64 -U -w "$out/in.pcap" \
	'ether[30:4] = 0x43544c21' 2>"$out/in.log" &
cap_in=$!
tcpdump -Q in -i "$dev" -s 64 -U -w "$out/out.pcap" \
	'ether[30:4] = 0x43544c21' 2>"$out/out.log" &
cap_out=$!
"$here/markers" "$dev" receive &
receiver=$!
iperf3 -s -1 -B 192.0.2.1 >"$out/server.log" 2>&1 &
server=$!
trap 'kill "$cap_in" "$cap_out" "$server" 2>/dev/null || true' EXIT
sleep 1
stats=/sys/class/net/$dev/statistics
cat "$stats/rx_bytes" "$stats/tx_bytes" > "$out/bytes.before"
ip netns exec flood iperf3 -c 192.0.2.1 --bidir -t 12 -J >"$out/iperf.json" &
client=$!
sleep 2
kill -0 "$client"
"$here/markers" "$dev" 02:00:00:12:34:03
ip netns exec flood "$here/markers" cv1 02:00:00:12:34:01 control
kill -0 "$client"
wait "$client"
wait "$server"
wait "$receiver"
cat "$stats/rx_bytes" "$stats/tx_bytes" > "$out/bytes.after"
kill -INT "$cap_in" "$cap_out"
wait "$cap_in"
wait "$cap_out"
trap - EXIT
tc -s qdisc show dev "$dev" > "$out/qdisc.txt"
# Each sender runs continuously. The controller meter includes every
# successful copy since enumeration, including the preceding bidirectional run.
for mode in out in small-out small-in; do
	case "$mode" in
	out) set -- ;;
	in) set -- -R ;;
	small-out) set -- -u -l 64 -b 0 ;;
	small-in) set -- -R -u -l 64 -b 0 ;;
	esac
	iperf3 -s -1 -B 192.0.2.1 >"$out/$mode.server" 2>&1 &
	server=$!
	sleep 1
	ip netns exec flood iperf3 -c 192.0.2.1 "$@" -t 5 -J >"$out/$mode.json"
	wait "$server"
done
cat /sys/module/dummy_hcd/parameters/in_measure \
	/sys/module/dummy_hcd/parameters/out_measure >"$out/hcd.txt"
cat "$stats/rx_dropped" "$stats/rx_errors" >"$out/rx-health"
# Exercise admin close/open and USB unbind/rebind with pending OUT requests.
ip link set "$dev" down
ip link set "$dev" up
ip netns exec flood ping -c 1 -W 4 192.0.2.1 >/dev/null
echo '' > UDC
echo dummy_udc.0 > UDC
[ "$(cat "$n/bulk_mbps")" = "$rate" ]
host=$(host_nic)
ip link set "$host" netns cable
ip -n cable link set "$host" master cb0
ip -n cable link set "$host" up
usb-net-priority.sh "$dev"
wait_carrier
ip netns exec flood ping -c 2 -W 4 192.0.2.1 >/dev/null
echo "capture complete; run grade.py on $out"
