#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# milan-ctrld's first boots of a new entity model beside the previous model's
# journal (model-change.py), in a private network and SHM namespace. With the
# previous image's milan-ctrld and entity.conf, that image boots last, as after
# a fallback to it, and must find its settings.
# usage: run-netns-model-change.sh <milan-ctrld> <entity.conf> [<previous milan-ctrld> <its entity.conf>]
set -eu
if [ "$1" != --inside ]; then
	old=; oldconf=
	if [ $# -eq 4 ]; then old=$(realpath "$3"); oldconf=$(realpath "$4"); fi
	exec unshare -rnm "$0" --inside "$(realpath "$1")" "$(realpath "$2")" "$old" "$oldconf"
fi
mount --make-rprivate /
mount -t tmpfs tmpfs /dev/shm
ip link add controller type veth peer name ctrl-peer
ip link set controller address 02:00:00:0c:00:01
ip link set controller up
ip link set ctrl-peer up
exec python3 -I "$(dirname "$0")/model-change.py" "$2" "$3" "$4" "$5"
