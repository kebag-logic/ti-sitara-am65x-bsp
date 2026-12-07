#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# The overlay builds, applies to every PocketBeagle 2 DTB the BSP ships, and
# leaves the region no-map, aligned for the M4F's RAT, inside the old M4F
# carve-out, clear of every other reserved-memory node; without it the
# default region is the top of the unmodified carve-out.
# usage: test_dtbo.sh <build dir>   (dtc, fdtoverlay, fdtget)
set -eu
O=$1; HERE=$(cd "$(dirname "$0")/.." && pwd); BSP=$(cd "$HERE/.." && pwd)
mkdir -p "$O"
dtc -q -@ -I dts -O dtb -o "$O/obs.dtbo" "$HERE/dts/k3-am62-pocketbeagle2-milan-obs.dtso"
hex() { printf '%d' "0x$1"; }
fails=0 n=0
for base in "$BSP"/res/tdm8-pb2/k3-am62-pocketbeagle2*.dtb; do
	n=$((n + 1)); out="$O/merged.dtb"; b=$(basename "$base")
	# unmodified: the default region is the carve-out's top 2 MiB
	set -- $(fdtget -t x "$base" /reserved-memory/memory@9cc00000 reg)
	[ $(( $(hex $2) + $(hex $4) )) -eq $((0x9d800000 + 0x200000)) ] || { echo "FAIL $b: carve-out does not end at the default region's end"; fails=$((fails + 1)); }
	fdtoverlay -i "$base" -o "$out" "$O/obs.dtbo"
	set -- $(fdtget -t x "$out" /reserved-memory/milan-obs@9d800000 reg)
	ob=$(hex $2) os=$(hex $4)
	[ "$ob" -eq $((0x9d800000)) ] && [ "$os" -eq $((0x200000)) ] && [ $((ob % os)) -eq 0 ] || { echo "FAIL $b: region $2/$4"; fails=$((fails + 1)); }
	fdtget -p "$out" /reserved-memory/milan-obs@9d800000 | grep -qx no-map || { echo "FAIL $b: not no-map"; fails=$((fails + 1)); }
	set -- $(fdtget -t x "$out" /reserved-memory/memory@9cc00000 reg)
	[ $(( $(hex $2) + $(hex $4) )) -eq "$ob" ] || { echo "FAIL $b: M4F carve-out does not end at the region"; fails=$((fails + 1)); }
	for node in $(fdtget -l "$out" /reserved-memory); do
		[ "$node" = milan-obs@9d800000 ] && continue
		r=$(fdtget -t x "$out" /reserved-memory/$node reg 2>/dev/null) || continue
		set -- $r; a=$(hex $2); s=$(hex $4)
		[ $((a + s)) -le "$ob" ] || [ "$a" -ge $((ob + os)) ] || { echo "FAIL $b: overlaps $node"; fails=$((fails + 1)); }
	done
	# the M4F still points at its (shrunken) region
	ph=$(fdtget -t x "$out" /reserved-memory/memory@9cc00000 phandle)
	fdtget -t x "$out" /bus@f0000/bus@4000000/m4fss@5000000 memory-region | grep -qw "$ph" || { echo "FAIL $b: m4fss memory-region"; fails=$((fails + 1)); }
done
[ "$n" -gt 0 ] || { echo "FAIL: no PocketBeagle 2 DTB under res/tdm8-pb2"; exit 1; }
echo "test_dtbo: $([ $fails -eq 0 ] && echo ok || echo FAIL) ($n DTBs, $fails failures)"
[ $fails -eq 0 ]
