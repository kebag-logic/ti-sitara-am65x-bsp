#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# milan-ctrld's start over each kind of previous model's journal (import-fail.py),
# in a private network and SHM namespace.
# usage: run-netns-import-fail.sh <milan-ctrld> <entity.conf>
set -eu
if [ "$1" != --inside ]; then
	exec unshare -rnm "$0" --inside "$(realpath "$1")" "$(realpath "$2")"
fi
mount --make-rprivate /
mount -t tmpfs tmpfs /dev/shm
ip link add controller type veth peer name ctrl-peer
ip link set controller address 02:00:00:0c:00:01
ip link set controller up
ip link set ctrl-peer up
exec python3 -I "$(dirname "$0")/import-fail.py" "$2" "$3"
