#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# A verification uses one flag/stats snapshot and obtains fresh values the next time.
set -eu
src=${1:-"$(dirname "$0")/../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-shaper.sh"}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
sed '/^case "${1:-status}" in/,$d' "$src" > "$tmp/functions"
. "$tmp/functions"
ethtool() {
	echo "$1" >> "$tmp/queries"
	case "$1" in
	--show-priv-flags)
		echo "p0-rx-ptype-rrobin: off"
		echo "tx-dma-strict-bins: on"
		echo "dma-bus-levels: on"
		echo "tx-dma-bins-reset: off" ;;
	-S)
		echo "tx_dma_sched_bins_sent: 1"
		echo "tx0_dma_sched_bin_sent: 0"
		echo "dma_bus_levels_sent: 1"
		echo "rx_dma_bus_level_sent: 1"
		echo "tx0_dma_bus_level_sent: $level" ;;
	-l) printf 'Current hardware settings:\nTX: 1\n' ;;
	*) return 1 ;;
	esac
}
for level in 0 2; do
	: > "$tmp/queries"
	state=$(strict_state)
	[ "$state" = "off on 1 1 0 off on 1 1 $level" ]
	echo "level=$level flags=$(grep -cx -- --show-priv-flags "$tmp/queries") stats=$(grep -cx -- -S "$tmp/queries")"
	[ "$(wc -l < "$tmp/queries")" -eq 3 ]
done
