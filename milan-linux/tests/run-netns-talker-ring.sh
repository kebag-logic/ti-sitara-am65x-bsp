#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# The talker on AF_XDP across its outputs stopping and starting again (tests/talker-ring.py
# says what is graded), in a private user and network namespace (unshare -rn)
# on a veth pair with eight queues each way: ring<pid> is the bridge, veth1 the
# observer. The bridge's end is named for the run: milan-mediad follows
# flexptpd's block by flexptpd's own name for it, flexptpd.<interface>, and
# /dev/shm is the host's.
#
# usage: run-netns-talker-ring.sh <build dir>

set -eu
HERE=$(cd "$(dirname "$0")" && pwd)

if [ "${1:-}" != --inside ]; then
	B=$(realpath "${1:?usage: run-netns-talker-ring.sh <build dir>}")
	exec unshare -rn sh "$0" --inside "$B"
fi
B=$2
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

DUT=ring$$
ip link set lo up
ip link add "$DUT" address 02:00:00:00:00:01 numtxqueues 8 numrxqueues 8 type veth \
	peer name veth1 address 02:00:00:00:00:02 numtxqueues 8 numrxqueues 8
ip link set "$DUT" up
ip link set veth1 up
sleep 0.2
python3 -I "$HERE/talker-ring.py" --dut "$DUT" --peer veth1 --build "$B" --entity "$HERE/../config/entity.conf" \
	--tmp "$TMP"
