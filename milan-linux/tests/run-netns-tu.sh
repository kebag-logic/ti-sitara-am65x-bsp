#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# The talker's tu at its first start, across a grandmaster change, a step of
# the PHC, a grandmaster lost and found again and a link loss (tests/tu.py says
# what is graded), in a private user and network namespace (unshare -rn) on a
# veth pair: tu<pid> is the bridge, veth1 the observer.
# The bridge's end is named for the run: milan-mediad follows flexptpd's block
# by flexptpd's own name for it, flexptpd.<interface>, and /dev/shm is the
# host's.
#
# usage: run-netns-tu.sh <build dir>

set -eu
HERE=$(cd "$(dirname "$0")" && pwd)

if [ "${1:-}" != --inside ]; then
	B=$(realpath "${1:?usage: run-netns-tu.sh <build dir>}")
	exec unshare -rn sh "$0" --inside "$B"
fi
B=$2
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

DUT=tu$$
ip link set lo up
ip link add "$DUT" address 02:00:00:00:00:01 type veth peer name veth1 address 02:00:00:00:00:02
ip link set "$DUT" up
ip link set veth1 up
sleep 0.2
python3 -I "$HERE/tu.py" --dut "$DUT" --peer veth1 --build "$B" --entity "$HERE/../config/entity.conf" --tmp "$TMP"
