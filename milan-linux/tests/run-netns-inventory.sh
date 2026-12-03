#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# The board check's inventory (validation/control-relay/host_check.py) against
# two milan-ctrld entities on one bridge, in a private network namespace: the
# local entity on e1, a remote one on e2, the USB host on h0.
#   1. both advertise and answer, and the local entity_name and model name are
#      the default: the check passes
#   2. a controller renamed the local entity: the check fails and names the
#      saved name; with --set-name it renames the entity and passes
#   3. the remote entity's unicast to the host dropped at its bridge port: the
#      check fails on its AECP, its ADP still arriving
#   4. the remote entity departed: the check fails on its ADP
#
# usage: run-netns-inventory.sh <build dir>

set -e
HERE=$(cd "$(dirname "$0")" && pwd)

if [ "$1" != --inside ]; then
	B=$(realpath "${1:?usage: run-netns-inventory.sh <build dir>}")
	exec unshare -rn sh "$0" --inside "$B"
fi
B=$2
CHECK=$HERE/../../validation/control-relay/host_check.py
LOCAL=021a2bfffe3c4d5e
REMOTE=021a2bfffe3c4d5f
STALE="pocketbeagle 2 bridge"
TMP=$(mktemp -d)
PIDS=
trap 'kill $PIDS 2>/dev/null || true; wait; rm -rf "$TMP" /dev/shm/milan-*-inv-*-$$' EXIT

ip link set lo up
ip link add br0 type bridge
for port in e1,02:1a:2b:3c:4d:5e e2,02:1a:2b:3c:4d:5f h0,02:00:00:00:00:02; do
	ip link add "${port%,*}" address "${port#*,}" type veth peer name "${port%,*}p"
	ip link set "${port%,*}p" master br0 up
	ip link set "${port%,*}" up
done
ip link set br0 up

entity() {	# IFACE NAME: a milan-ctrld on IFACE, with no gPTP and no SRP
	"$B/milan-ctrld" -i "$1" -e "$HERE/../config/entity.conf" -g none -n -d "/milan-dp-inv-$2-$$" \
		-m "/milan-media-inv-$2-$$" -N "$TMP/journal-$2.bin" > "$TMP/ctrld-$2.log" 2>&1 &
	PIDS="$PIDS $!"
}
inventory() {	# RECEIPT [option...]: the check's exit status
	r=$1
	shift
	python3 -I "$CHECK" inventory --interface h0 --local-entity "$LOCAL" --seconds 20 --output "$TMP/$r" \
		"$@" > "$TMP/$r.out" 2>&1 && return 0 || return 1
}
field() {	# RECEIPT EXPRESSION: a field of the receipt's JSON, `r` in the expression
	python3 -I -c 'import json, sys; r = json.load(open(sys.argv[1])); print(eval(sys.argv[2]))' \
		"$TMP/$1/entities.json" "$2"
}
rc=0
check() {	# WHAT PASSED DETAIL
	if [ "$2" = 1 ]; then echo "[PASS] $1: $3"; else echo "[FAIL] $1: $3"; rc=1; fi
}

entity e1 local
entity e2 remote
printf '%s\n%s\n' "$LOCAL" "$REMOTE" > "$TMP/expected"

s=1; inventory pass --expected "$TMP/expected" || s=0
check "both entities advertise and answer; the local entity_name and model name are the default" \
	"$s" "$(field pass 'r["diagnosis"]')"
check "the remote entity's ENTITY descriptor reads too" \
	"$([ "$(field pass "r['entities']['$REMOTE']['status']")" = 0 ] && echo 1)" \
	"$(field pass "r['entities']['$REMOTE']['entity_name']")"

inventory stale-set --name "$STALE" --set-name || true
s=0; inventory stale || s=1
check "a saved entity_name: the check fails and names it" \
	"$([ $s = 1 ] && field stale 'r["diagnosis"]' | grep -q "a saved name" && echo 1)" "$(field stale 'r["diagnosis"]')"
s=1; inventory renamed --set-name || s=0
check "--set-name restores the default and passes" \
	"$([ $s = 1 ] && [ "$(field renamed 'r["renamed"]["before"]')" = "$STALE" ] && echo 1)" \
	"$(field renamed 'r["renamed"]')"

tc qdisc add dev e2p clsact
tc filter add dev e2p ingress protocol all flower dst_mac 02:00:00:00:00:02 action drop
s=0; inventory unicast-lost || s=1
check "the remote entity's unicast to the host lost: the check fails on its AECP, not its ADP" \
	"$([ $s = 1 ] && field unicast-lost 'r["diagnosis"]' | grep -q "AECP responses do not" && echo 1)" \
	"$(field unicast-lost 'r["diagnosis"]')"
tc qdisc del dev e2p clsact

kill "${PIDS##* }"
s=0; inventory departed || s=1
check "the remote entity departed: the check fails on its ADP" \
	"$([ $s = 1 ] && field departed 'r["diagnosis"]' | grep -q "no ADP from a remote entity" && echo 1)" \
	"$(field departed 'r["diagnosis"]')"

echo "inventory: $([ $rc = 0 ] && echo PASS || echo FAIL)"
exit "$rc"
