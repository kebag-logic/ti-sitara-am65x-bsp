#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Put the panic log's RAM (k3-am62-pocketbeagle2-panic-log.dtso) into built
# PocketBeagle 2 device trees, in place, and check the result: the node is
# there, and it overlaps no other reserved region. Developer builds only.
# Safe to repeat.
#
# Usage: apply-panic-log.sh DTB...
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
[ $# -gt 0 ] || { echo "usage: apply-panic-log.sh DTB..." >&2; exit 2; }
fail() { echo "panic log: $*" >&2; exit 1; }
for t in dtc fdtoverlay fdtget; do
	command -v $t >/dev/null || fail "$t required (device-tree-compiler)"
done
W=$(mktemp -d)
trap 'rm -rf "$W"' EXIT
dtc -q -@ -I dts -O dtb -o "$W/log.dtbo" "$HERE/k3-am62-pocketbeagle2-panic-log.dtso"

# region DTB NODE: the node's first and last byte, decimal; nothing without a reg
region() {
	# shellcheck disable=SC2046 # four cells, split
	set -- $(fdtget -t u "$1" "/reserved-memory/$2" reg 2>/dev/null)
	[ $# -ge 4 ] || return 0
	echo "$(($1 * 4294967296 + $2)) $(($1 * 4294967296 + $2 + $3 * 4294967296 + $4 - 1))"
}

for dtb; do
	fdtoverlay -i "$dtb" -o "$W/out.dtb" "$W/log.dtbo" || fail "$dtb: the overlay does not apply"
	log=$(fdtget -l "$W/out.dtb" /reserved-memory | grep '^ramoops@') || fail "$dtb: no ramoops node"
	[ "$(echo "$log" | wc -l)" = 1 ] || fail "$dtb: more than one ramoops node"
	# shellcheck disable=SC2046 # two numbers, split
	set -- $(region "$W/out.dtb" "$log")
	for node in $(fdtget -l "$W/out.dtb" /reserved-memory); do
		[ "$node" != "$log" ] || continue
		r=$(region "$W/out.dtb" "$node")
		[ -n "$r" ] || continue
		[ "${r#* }" -lt "$1" ] || [ "${r% *}" -gt "$2" ] || fail "$dtb: $log overlaps $node"
	done
	cat "$W/out.dtb" > "$dtb"
	echo "panic log: $log in $dtb, clear of every other reserved region"
done
