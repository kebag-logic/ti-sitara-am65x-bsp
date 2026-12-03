#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# Run tests/shaper.py (the class A cbs qdisc's idle slope follows what SRP
# admits) against milan-ctrld across a veth pair, in a private user and network
# namespace (unshare -rn), so it needs no root and touches no real interface.
# veth0, the DUT, gets two TX queues, a software mqprio (class A on queue 1,
# 100:2) and a cbs qdisc there at a 1000 kb/s marker, as avb-shaper.sh lays
# out the board's. Then the plant: milan-ctrld without -Q must fail it.
# It needs the kernel's mqprio and cbs qdiscs (sch_mqprio, sch_cbs).
#
# usage: run-netns-shaper.sh <milan-ctrld> [milan-dp] [entity.conf]

set -eu
HERE=$(cd "$(dirname "$0")" && pwd)

if [ "${1:-}" != --inside ]; then
	CTRLD=$(realpath "${1:?usage: run-netns-shaper.sh <milan-ctrld> [milan-dp] [entity.conf]}")
	DP=$(realpath "${2:-$(dirname "$CTRLD")/milan-dp}")
	ENTITY=$(realpath "${3:-$HERE/../config/entity.conf}")
	exec unshare -rn sh "$0" --inside "$CTRLD" "$DP" "$ENTITY"
fi
CTRLD=$2; DP=$3; ENTITY=$4
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

ip link set lo up
ip link add veth0 numtxqueues 2 address 02:00:00:00:00:01 type veth peer name veth1 address 02:00:00:00:00:02
ip link set veth0 up
ip link set veth1 up
tc qdisc add dev veth0 root handle 100: mqprio num_tc 2 map 0 0 0 1 0 0 0 0 0 0 0 0 0 0 0 0 \
	queues 1@0 1@1 hw 0
tc qdisc replace dev veth0 parent 100:2 cbs idleslope 1000 sendslope -999000 hicredit 2 locredit -1521 offload 0
# veth reports carrier once both ends are up
sleep 0.2

run() { python3 -I "$HERE/shaper.py" --dut veth0 --peer veth1 --ctrld "$CTRLD" --dp "$DP" --entity "$ENTITY" --tmp "$TMP" "$@"; }

run
tc qdisc change dev veth0 parent 100:2 cbs idleslope 1000 sendslope -999000 hicredit 2 locredit -1521 offload 0
if run --no-shaper > "$TMP/plant.log" 2>&1; then
	echo "shaper plant: milan-ctrld without -Q passed: the test does not see the fault it guards"
	exit 1
fi
echo "shaper plant: milan-ctrld without -Q fails, as it must"
