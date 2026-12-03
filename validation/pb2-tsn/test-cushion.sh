#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Host test of the board profile's talker cushion: the levels avb.env sets, as
# milan-bridge.sh passes them to milan-mediad (-L, -M), against the modelled
# host of milan-linux tests/test_cushion.c. A 2 ms host gap, the frames
# delayed, must be ridden with no silent PDU, no frame dropped and the capture
# buffer never full, and the servo must lock again within 30 s; a 3 ms gap,
# past the 3 ms cushion, must not be.
#
# usage: test-cushion.sh [path to the BSP]   (needs cc)
# Exit 0 = pass, 1 = fail.

set -u

BSP=${1:-$(cd "$(dirname "$0")/../.." && pwd)}
ML=$BSP/milan-linux
T=$(mktemp -d) && [ -n "$T" ] && [ -d "$T" ] || { echo "$0: no temporary directory (mktemp): not run" >&2; exit 1; }
trap 'rm -rf "$T"' EXIT INT TERM

# -L and -M as milan-bridge.sh passes them from the profile: its own lines
# that set them, and its own -M argument
AVB_ENV=$BSP/br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env
BRIDGE=$ML/scripts/milan-bridge.sh
levels=$(sh -c '. "$1"; eval "$(grep -E "^(LEVEL|LEVEL_MAX)=" "$2")"
	m=$(sed -n "s/^[[:space:]]*-M \(.*\) \\\\$/\1/p" "$2")
	eval "echo \"\$LEVEL\" $m"' _ "$AVB_ENV" "$BRIDGE")
echo "the profile's cushion: -L ${levels% *} -M ${levels#* }"

${CC:-cc} -std=gnu11 -O2 -Wall -Wextra -Werror -I"$ML/src" -o "$T/test_cushion" \
	"$ML/tests/test_cushion.c" "$ML/src/cushion.c" "$ML/src/servo.c" "$ML/src/talker_fifo.c" -lm || exit 1
# shellcheck disable=SC2086
"$T/test_cushion" $levels
