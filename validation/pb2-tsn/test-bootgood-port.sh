#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# S99bootgood's healthy() on fake roots: whether the AVB port is expected
# comes from the booted device tree, not from the port being there. With the
# Ethernet Cap's device tree (ti,tx-dma-strict-priority on the CPSW node), a
# missing eth0 is a failed CPSW probe (the system firmware refusing a DMA
# channel's configuration) and the slot must not be marked good. A TDM8 boot
# (no such property, no eth0) stays healthy without the AVB stack. S95avb's
# start and status say the same: a failed probe, exit 1, on the Ethernet
# Cap's tree; nothing to do, exit 0, on a TDM8 one.
#
# healthy() and its helpers are taken from S99bootgood, and S95avb's
# no_port(), with /proc, /sys and /run moved under a fake root; the CPUs, the
# watchdog daemon and a writable root are healthy in every case; no AVB daemon
# runs.
#
# usage: test-bootgood-port.sh [path to S99bootgood [path to S95avb]]
# Exit 0 = pass, 1 = fail.

set -u
HERE=$(cd "$(dirname "$0")" && pwd)
S=${1:-$HERE/../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S99bootgood}
S95=${2:-$(dirname "$S")/S95avb}
T=$(mktemp -d) && [ -d "$T" ] || { echo "no temporary directory" >&2; exit 1; }
trap 'rm -rf "$T"' EXIT INT TERM
FAILS=0

# <root> <ethcap dt: yes|no> <eth0: yes|no>
fake_root() {
	r=$1
	mkdir -p "$r/sys/devices/system/cpu" "$r/run" "$r/rootw" "$r/sys/class/net" "$r/proc/device-tree"
	echo 0-3 > "$r/sys/devices/system/cpu/online"
	echo 0-3 > "$r/sys/devices/system/cpu/possible"
	echo $$ > "$r/run/watchdog.pid"
	if [ "$2" = yes ]; then
		mkdir -p "$r/proc/device-tree/bus@f0000/ethernet@8000000"
		: > "$r/proc/device-tree/bus@f0000/ethernet@8000000/ti,tx-dma-strict-priority"
	fi
	[ "$3" = no ] || mkdir -p "$r/sys/class/net/eth0"
}

# healthy() and the functions it calls, with the paths under <root>
extract() { # <root>
	sed -n '/^running()/,/^}/p; /^avb_port_expected()/,/^}/p; /^healthy()/,/^}/p' "$S" |
		sed -e "s#/proc/#$1/proc/#g" -e "s#/sys/#$1/sys/#g" -e "s#/run/#$1/run/#g" \
		    -e "s#/usr/sbin/avb-shaper.sh#sh $(dirname "$S")/../../usr/sbin/avb-shaper.sh#g" \
		    -e "s#/\.bootgood-probe#$1/rootw/.bootgood-probe#g" > "$1/h.sh"
	grep -q '^healthy()' "$1/h.sh" || { echo "FAIL no healthy() in $S" >&2; exit 1; }
}

# <label> <ethcap dt> <eth0> <daemons: yes|no> <want: healthy|unhealthy>
case_() {
	r=$T/$(echo "$1" | tr -c 'a-z0-9\n' _)
	fake_root "$r" "$2" "$3"
	extract "$r"
	if [ "$3" = yes ]; then echo "${6:-armed} 0x7f8000" > "$r/sys/class/net/eth0/avb_policy"; fi
	if [ "${7:-}" = failed ]; then echo failed > "$r/run/avb.boot"; fi
	got=$(AVB_SYSFS_NET="$r/sys/class/net" AVB_ENV=/dev/null AVB_INTERFACE=eth0 AVB_STACK=native DAEMONS=$4 sh -c '
		. "$1"
		pidof() { [ "$DAEMONS" = yes ]; }
		healthy && echo healthy || echo unhealthy' sh "$r/h.sh")
	if [ "$got" = "$5" ]; then
		echo "PASS $1: $got"
	else
		echo "FAIL $1: $got, want $5"
		FAILS=$((FAILS + 1))
	fi
}

case_ "ethcap tree, no eth0 (firmware refused a DMA channel)" yes no  no  unhealthy
case_ "ethcap tree, eth0, AVB stack not running"              yes yes no  unhealthy
case_ "ethcap tree, eth0, AVB stack running"                  yes yes yes healthy
case_ "live processes after a service refusal" yes yes yes unhealthy armed failed
case_ "speed-dependent CBS refused after S95" yes yes yes unhealthy fault
case_ "TDM8 tree, no eth0"                                    no  no  no  healthy
case_ "tree without the property, eth0, stack not running"    no  yes no  unhealthy

# S95avb's message and exit without eth0
# <label> <ethcap dt> <want rc> <want text>
s95_() {
	r=$T/s95_$(echo "$1" | tr -c 'a-z0-9\n' _)
	fake_root "$r" "$2" no
	sed -n '/^no_port()/,/^}/p' "$S95" | sed "s#/proc/#$r/proc/#g" > "$r/n.sh"
	grep -q '^no_port()' "$r/n.sh" || { echo "FAIL no no_port() in $S95" >&2; exit 1; }
	got=$(AVB_INTERFACE=eth0 sh -c '. "$1"; no_port 2>&1' sh "$r/n.sh")
	rc=$?
	if [ "$rc" = "$3" ] && echo "$got" | grep -q "$4"; then
		echo "PASS S95avb $1: rc $rc, $got"
	else
		echo "FAIL S95avb $1: rc $rc, \"$got\"; want rc $3, \"$4\""
		FAILS=$((FAILS + 1))
	fi
}

s95_ "ethcap tree, no eth0" yes 1 "the CPSW probe failed"
s95_ "TDM8 tree, no eth0"   no  0 "not the ethcap label"

[ "$FAILS" -eq 0 ] && echo "PASS S99bootgood and S95avb: the AVB port expected from the booted device tree" && exit 0
exit 1
