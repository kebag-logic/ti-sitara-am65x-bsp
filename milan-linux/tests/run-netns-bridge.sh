#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# Run tests/bridge_msrp.py, three MSRP participants, against msrp-bridged (bridge/msrp_bridged.c) on three veth
# pairs, in a private user and network namespace (unshare -rn), so it needs no root and touches no real
# interface. int0, ext1 and ext2 are the daemon's ports; es0 (the end station), n1 and n2 are their peers.
# ext1 and ext2 are members of the Linux bridge br0, as the two external ports are; int0 is not.
#
# usage: run-netns-bridge.sh <msrp-bridged>

set -e
HERE=$(cd "$(dirname "$0")" && pwd)

if [ "$1" != --inside ]; then
	BRIDGED=$(realpath "${1:?usage: run-netns-bridge.sh <msrp-bridged>}")
	exec unshare -rn sh "$0" --inside "$BRIDGED"
fi
BRIDGED=$2
TMP=$(mktemp -d)
PID=
trap '[ -z "$PID" ] || { kill "$PID" 2>/dev/null; wait "$PID" 2>/dev/null; }; rm -rf "$TMP"' EXIT

ip link set lo up
add_pair() {
	ip link add "$1" address "$(printf '02:00:00:00:01:%02x' "$3")" type veth \
		peer name "$2" address "$(printf '02:00:00:00:02:%02x' "$3")"
}
add_pair int0 es0 0
add_pair ext1 n1 1
add_pair ext2 n2 2
ip link add br0 type bridge
ip link set ext1 master br0
ip link set ext2 master br0
for link in int0 es0 ext1 n1 ext2 n2 br0; do
	ip link set "$link" up
done
# veth reports carrier once both ends are up
sleep 0.3
if timeout 3 "$BRIDGED" 8000020000000010 3:2 ext1:0 ext1:0 2>"$TMP/duplicate.log"; then
	echo "duplicate interface accepted" >&2
	exit 1
fi
grep -q 'duplicate interface' "$TMP/duplicate.log"
"$BRIDGED" 8000020000000010 3:2 int0:30000 ext1:100000 ext2:250000 >"$TMP/bridged.log" &
PID=$!
python3 -I "$HERE/bridge_msrp.py" --log "$TMP/bridged.log"
