#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# Run the AF_XDP steering tests on a veth pair with eight queues each way, in a
# private network namespace. Loading an XDP program and BPF_PROG_TEST_RUN need
# CAP_BPF and CAP_NET_ADMIN, which a user namespace does not give: run as root.
# No interface outside the namespace is touched.
#
#   test_xdp_steer matrix   the program's verdict for every frame of a set on
#                           every queue (tests/test_xdp_steer.c)
#   xdp_hooks.py            frames sent onto chosen queues, counted where
#                           milan-ctrld, the control relay and the AF_XDP socket
#                           see them
#
# usage: run-netns-xdp.sh <test_xdp_steer> [AVB RX queue, default 2]

set -e
HERE=$(cd "$(dirname "$0")" && pwd)

if [ "$1" != --inside ]; then
	HELPER=$(realpath "${1:?usage: run-netns-xdp.sh <test_xdp_steer> [queue]}")
	[ "$(id -u)" = 0 ] || { echo "run-netns-xdp.sh: needs root (CAP_BPF, CAP_NET_ADMIN)" >&2; exit 2; }
	exec unshare -n sh "$0" --inside "$HELPER" "${2:-2}"
fi
HELPER=$2; QUEUE=$3
RELAY_BPF=$HERE/../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/control-relay.bpf

ip link set lo up
# no IPv6 link-local chatter: the relay's prefilter would count it
sysctl -qw net.ipv6.conf.all.disable_ipv6=1 net.ipv6.conf.default.disable_ipv6=1
ip link add xs0 address 02:1a:2b:3c:4d:5e numtxqueues 8 numrxqueues 8 type veth \
	peer name xs1 address 02:00:00:00:00:02 numtxqueues 8 numrxqueues 8
ip link set xs0 up
ip link set xs1 up
sleep 0.2
rc=0
"$HELPER" matrix xs0 "$QUEUE" 8 || rc=1
python3 -I "$HERE/xdp_hooks.py" --helper "$HELPER" --relay-bpf "$RELAY_BPF" --dut xs0 --peer xs1 \
	--queue "$QUEUE" || rc=1
exit "$rc"
