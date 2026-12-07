#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# Run tests/entity_strings.py: milan-ctrld's ENTITY firmware_version and
# serial_number given longer than their 64-octet fields, and of exactly 64,
# read over AECP across a veth pair in a private user and network namespace.
#
# usage: run-netns-entity-strings.sh <milan-ctrld> [entity.conf]

set -e
HERE=$(cd "$(dirname "$0")" && pwd)

if [ "$1" != --inside ]; then
	CTRLD=$(realpath "${1:?usage: run-netns-entity-strings.sh <milan-ctrld> [entity.conf]}")
	ENTITY=$(realpath "${2:-$HERE/../config/entity.conf}")
	exec timeout --kill-after=10s 120s unshare -rn sh "$0" --inside "$CTRLD" "$ENTITY"
fi
CTRLD=$2; ENTITY=$3
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

ip link set lo up
ip link add veth0 address 02:1a:2b:3c:4d:5e type veth peer name veth1 address 02:00:00:00:00:02
ip link set veth0 up
ip link set veth1 up
sleep 0.2
python3 -I "$HERE/entity_strings.py" --dut veth0 --peer veth1 --ctrld "$CTRLD" --entity "$ENTITY" --tmp "$TMP"
