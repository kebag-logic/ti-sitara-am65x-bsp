#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# Run tests/acmp-bind-probe.py (no PROBE_TX_COMMAND of a replaced binding
# follows the BIND_RX that replaced it) against milan-ctrld across a veth pair,
# in a private user and network namespace (unshare -rn), so it needs no root
# and touches no real interface. veth0 is the DUT (02:00:00:00:00:01), veth1
# the peer.
#
# usage: run-netns-acmp-bind-probe.sh <milan-ctrld> [entity.conf]

set -eu
HERE=$(cd "$(dirname "$0")" && pwd)

if [ "$1" != --inside ]; then
	CTRLD=$(realpath "${1:?usage: run-netns-acmp-bind-probe.sh <milan-ctrld> [entity.conf]}")
	ENTITY=$(realpath "${2:-$HERE/../config/entity.conf}")
	exec timeout --kill-after=10s 300s unshare -rn sh "$0" --inside "$CTRLD" "$ENTITY"
fi
CTRLD=$2; ENTITY=$3
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

ip link set lo up
ip link add veth0 address 02:00:00:00:00:01 type veth peer name veth1 address 02:00:00:00:00:02
ip link set veth0 up
ip link set veth1 up
# veth reports carrier once both ends are up
sleep 0.2
python3 -I "$HERE/acmp-bind-probe.py" --dut veth0 --peer veth1 --ctrld "$CTRLD" --entity "$ENTITY" --tmp "$TMP"
