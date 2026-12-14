#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT

# Drop the SK-AM62B-P1's embedded AVB bridge device tree into a kernel source
# tree and register it in arch/arm64/boot/dts/ti/Makefile. Idempotent.
#
# The build runs this only with EMBEDDED_BRIDGE=1 (scripts/lib/embedded-bridge.sh,
# docs/design/embedded-bridge.md): no release image carries the tree. It
# includes k3-am625-sk-usb.dts, so apply-tdm8-sk-dts.sh runs first.
#
# Usage: apply-embedded-bridge-dts.sh [<linux-src>]   (default: ../../linux)
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
KSRC=${1:-$(cd "$HERE/../.." && pwd)/linux}
TI="$KSRC/arch/arm64/boot/dts/ti"
NAME=$(sh "$HERE/../../tools/board-conf.sh" sk DTB_BRIDGE_NAME)
BASE=$(sh "$HERE/../../tools/board-conf.sh" sk DTB_USB_NAME)

[ -f "$KSRC/Makefile" ] || { echo "not a kernel tree: $KSRC" >&2; exit 1; }
[ -f "$TI/$BASE.dts" ] || {
	echo "$TI/$BASE.dts missing - the bridge tree #includes it: run apply-tdm8-sk-dts.sh first" >&2
	exit 1
}

registration="dtb-\$(CONFIG_ARCH_K3) += $NAME.dtb"
if ! grep -Fxq "$registration" "$TI/Makefile"; then
	anchor='dtb-$(CONFIG_ARCH_K3) += k3-am625-sk.dtb'
	grep -Fxq "$anchor" "$TI/Makefile" || { echo "missing SK DTB registration anchor" >&2; exit 1; }
	awk -v anchor="$anchor" -v line="$registration" '{ print } $0 == anchor { print line }' \
		"$TI/Makefile" > "$TI/Makefile.bridge"
	mv "$TI/Makefile.bridge" "$TI/Makefile"
fi
[ "$(grep -Fxc "$registration" "$TI/Makefile")" = 1 ] || { echo "invalid bridge DTB registration" >&2; exit 1; }
cp "$HERE/$NAME.dts" "$TI/$NAME.dts"
echo "embedded bridge device tree applied to $KSRC"
