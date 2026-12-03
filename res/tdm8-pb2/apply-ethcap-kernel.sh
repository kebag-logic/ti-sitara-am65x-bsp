#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT

# Apply the Ethernet Cap's CPSW patches (res/tdm8-pb2/ethcap-patches/) to a
# kernel tree, in lexical order, for the USB-to-Milan bridge:
#
#   0001  2048 TX descriptors per channel
#   0002  AF_XDP zero-copy transmit
#   0003  an XDP program attached without a port restart
#   0004  the RX flow count at probe (ti_am65_cpsw_nuss.rx_flows=)
#   0005  the DMA IRQs not force-threaded
#   0006  the DMA IRQ disabled before its flag is set
#   0007  AF_XDP zero-copy receive per RX flow (zc_rx_flows, default 2 and 3)
#   0008  RX steering by destination MAC (ethtool -N ... action FLOW)
#   0009  the host port blocked across an AF_XDP RX restart
#   0010  each queue names its NAPI (netdev netlink, for milan-napi)
#   0011  the cbs qdisc offloaded to the port's per-priority shaper (avb-shaper.sh)
#   0012  an ALE entry read twice alike, and the VLAN entries kept across the rx-mode update (a lost VLAN 0
#         dropped every untagged frame)
#   0013  RX steering by EtherType and priority (ethtool -N ... proto TYPE [vlan PCP<<13 m 0x1fff]), and no
#         priority from an IP frame's DSCP unless ti_am65_cpsw_nuss.dscp_map=1 (avb-prio.sh)
#   0014  guarded Q8 mqprio layout: DMA determines FIFO; PCP3 preserved on wire
#
#   0015  allow arm64 to append slot-local Q8 parameters without forcing a root device or RAUC slot
#
# Idempotent and all-or-nothing: the patches touch the same functions, so the
# series is recognised as applied as a whole: all of them reverse, last first,
# on a scratch copy of the files they touch. Otherwise each is dry-run before it is applied, and one that
# does not fit stops the script instead of half-patching the tree.
# Usage: apply-ethcap-kernel.sh [<linux-src>]   (default: ../../linux)
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
KSRC=${1:-$(cd "$HERE/../.." && pwd)/linux}
PATCHES="$HERE/ethcap-patches"

[ -f "$KSRC/Makefile" ] || { echo "not a kernel tree: $KSRC" >&2; exit 1; }

if [ -e "$KSRC/.git" ]; then
	patch_applied() { git -C "$KSRC" apply --reverse --check "$1" >/dev/null 2>&1; }
	patch_fits()    { git -C "$KSRC" apply --check "$1" >/dev/null 2>&1; }
	patch_apply()   { git -C "$KSRC" apply "$1"; }
else
	command -v patch >/dev/null 2>&1 || { echo "no patch(1): cannot apply $PATCHES" >&2; exit 1; }
	patch_applied() { patch -d "$KSRC" -p1 -F0 -R -f -s --dry-run < "$1" >/dev/null 2>&1; }
	patch_fits()    { patch -d "$KSRC" -p1 -F0 -f -s --dry-run < "$1" >/dev/null 2>&1; }
	patch_apply()   { patch -d "$KSRC" -p1 -F0 -f -s < "$1"; }
fi

# applied as a whole: every patch reverses, last first, on a copy of the
# files the series touches
applied() {
	scratch=$(mktemp -d)
	for f in $(sed -n 's|^+++ b/||p' "$PATCHES"/*.patch | sort -u); do
		[ -f "$KSRC/$f" ] || { rm -rf "$scratch"; return 1; }
		mkdir -p "$scratch/$(dirname "$f")"
		cp "$KSRC/$f" "$scratch/$f"
	done
	for p in $(ls -r "$PATCHES"/*.patch); do
		case "${1:-all}:${p##*/}" in
		through13:0014-*|through13:0015-*|through14:0015-*) continue ;;
		esac
		patch -d "$scratch" -p1 -F0 -R -f -s < "$p" >/dev/null 2>&1 || { rm -rf "$scratch"; return 1; }
	done
	rm -rf "$scratch"
}

if applied; then
	echo "Ethernet Cap kernel patches already applied to $KSRC"
	exit 0
fi

# Safe incremental transition from a verified complete preceding series: never
# mistake one matching hunk for a fully applied prefix.
q8="$PATCHES/0014-am65-cpsw-q8-dma-priority.patch"
if applied through13 && patch_fits "$q8"; then
	patch_apply "$q8"
	echo "patch: applied 0014 after verifying the complete 0001-0013 prefix"
fi

cmdline="$PATCHES/0015-arm64-cmdline-extend.patch"
if applied through14 && patch_fits "$cmdline"; then
	patch_apply "$cmdline"
	echo "patch: applied 0015 after verifying the complete 0001-0014 prefix"
	exit 0
fi

for p in "$PATCHES"/*.patch; do
	[ -f "$p" ] || continue
	n=$(basename "$p")
	if patch_fits "$p"; then
		patch_apply "$p"
		echo "patch: applied $n"
	else
		echo "patch: $n neither applies to $KSRC nor is already applied" >&2
		exit 1
	fi
done

echo "Ethernet Cap kernel patches applied to $KSRC"
