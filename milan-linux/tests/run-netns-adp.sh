#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Two bridge daemons and a controller on a private switch. Isolate their SHM too.
set -eu
if [ "$1" != --inside ]; then
	for scenario in up late contested contested-late flap; do
		unshare -rnm "$0" --inside "$scenario" "$(realpath "$1")" "$(realpath "$2")"
	done
	exit 0
fi
mount --make-rprivate /
mount -t tmpfs tmpfs /dev/shm
ip link add br0 type bridge mcast_snooping 0
ip link set br0 up
for port in talker listener controller; do
	ip link add "$port" type veth peer name "p-$port"
	ip link set "p-$port" master br0
	ip link set "p-$port" up
done
ip link set talker address 02:00:00:0a:00:01
ip link set listener address 02:00:00:0b:00:01
ip link set controller up
ip link set listener up
case "$2" in
*late)
	ip link set p-talker down
	ip link add usb0 type veth peer name usb-host
	ip link set usb-host up
	ip link set usb0 up ;;
esac
ip link set talker up
exec python3 -I "$(dirname "$0")/adp-ready.py" "$2" "$3" "$4"
