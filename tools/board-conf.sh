#!/bin/sh
# Print one value of boards/BOARD.conf, for a script that reads a board's
# facts without taking in all of its names.
# Usage: tools/board-conf.sh BOARD NAME   (BOARD: pb2, sk or myir)

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT

set -eu
conf="$(dirname "$0")/../boards/${1:?usage: board-conf.sh BOARD NAME}.conf"
name=${2:?usage: board-conf.sh BOARD NAME}
case "$name" in
'' | [!A-Z]* | *[!A-Z0-9_]*) echo "board-conf.sh: $name is not a variable name" >&2; exit 1 ;;
esac
[ -f "$conf" ] || { echo "board-conf.sh: no $conf" >&2; exit 1; }
# The value comes from the conf alone, not from the caller's environment.
unset "$name"
. "$conf"
eval "[ \"\${$name+set}\" ]" || { echo "board-conf.sh: $1.conf sets no $name" >&2; exit 1; }
eval "printf '%s\n' \"\$$name\""
