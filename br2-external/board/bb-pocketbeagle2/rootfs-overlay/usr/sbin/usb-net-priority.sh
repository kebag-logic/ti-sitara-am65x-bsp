#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Install the two FIFO bands before bringing up the gadget network interface
# (NCM or RNDIS: both are paced by bulk_mbps, so the bands order what goes out).
# Usage: usb-net-priority.sh INTERFACE
set -eu
dev=${1:?network interface required}
rules=${USB_NET_RULES_DIR:-/etc/avb}
# sch_prio accepts a socket-supplied class ID before running its filters.
# Reset it even during early boot, before the relay starts.
# Classic BPF from validation/pb2-tsn/prio_bpf.py (docs/traffic-priority.md):
# prio_bpf.py [--list] MATCH_ALL
tc qdisc show dev "$dev" | grep -q 'qdisc clsact' || tc qdisc add dev "$dev" clsact
tc filter replace dev "$dev" egress protocol all pref 10 handle 1 bpf \
	bytecode '1,6 0 0 4294967295' action skbedit priority 0 continue
tc qdisc replace dev "$dev" root handle 51: prio bands 2 \
	priomap 1 1 1 1 1 1 1 1 1 1 1 1 1 1 1 1
tc qdisc replace dev "$dev" parent 51:1 handle 511: pfifo limit 32
tc qdisc replace dev "$dev" parent 51:2 handle 512: pfifo limit 128
# Match frame contents regardless of the originating socket or relay mark.
# usb-net-control.bpf: prio_bpf.py [--list] USB_CONTROL
tc filter replace dev "$dev" parent 51: protocol all pref 1 handle 1 bpf \
	bytecode "$(cat "$rules/usb-net-control.bpf")" flowid 51:1
# usb-net-data.bpf: prio_bpf.py [--list] USB_DATA
tc filter replace dev "$dev" parent 51: protocol all pref 2 handle 1 bpf \
	bytecode "$(cat "$rules/usb-net-data.bpf")" flowid 51:2
# prio_bpf.py [--list] MATCH_ALL
tc filter replace dev "$dev" parent 51: protocol all pref 3 handle 1 bpf \
	bytecode "1,6 0 0 4294967295" action drop
