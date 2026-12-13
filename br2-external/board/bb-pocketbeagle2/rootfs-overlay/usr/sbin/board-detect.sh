#!/bin/sh
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT
#
# One root file system, two boards: the PocketBeagle 2 and the TI SK-AM62B-P1
# run the same image. What differs between them is board data, and this picks
# it from the device tree, first thing in rcS, before anything reads it.
#
#   /proc/device-tree/compatible   board            board data
#   ti,am625-sk                    sk-am62b         /usr/share/board/sk-am62b/
#   anything else                  pocketbeagle2    none: the image's own files
#
# Each file in the board's directory is bind-mounted over the same path in /
# (/usr/share/board/sk-am62b/etc/avb/avb.env over /etc/avb/avb.env): the root
# file system stays read-only and nothing is written. The board's files are
# made at build time from the PocketBeagle 2's (br2-external/board/ti-sk-am62b/
# post-build.sh), so a file the board does not change is the image's own.
# A PocketBeagle 2 mounts nothing: its /etc is the image's.
#
# /etc/inittab among them (the SK's getty is on ttyS2): init re-reads it on
# SIGHUP. BusyBox init holds that signal until its sysinit actions, this rcS
# among them, are done, then reloads before it starts any respawn entry, so
# the image's getty never starts on the SK and the board's does.
#
# The board's name goes to /run/board.
#
# Usage: board-detect.sh [--dry-run]
#   --dry-run  print the board and each mount, change nothing
# Env (tests): BOARD_DT_COMPAT  the compatible file (/proc/device-tree/compatible)
#              BOARD_ROOT       the root the paths are under ("")
#              BOARD_RUN        where the board's name goes (/run)
#              BOARD_INIT_PID   the init told to reload inittab (1)
set -u

compat_file=${BOARD_DT_COMPAT:-/proc/device-tree/compatible}
root=${BOARD_ROOT:-}
run=${BOARD_RUN:-/run}
init_pid=${BOARD_INIT_PID:-1}
dry=0
case "${1:-}" in
"") ;;
--dry-run) dry=1 ;;
*) echo "usage: $0 [--dry-run]" >&2; exit 2 ;;
esac

# the device tree's compatible: NUL-separated strings, most specific first
board=pocketbeagle2
if [ -r "$compat_file" ]; then
	for c in $(tr '\0' ' ' < "$compat_file"); do
		case "$c" in
		ti,am625-sk) board=sk-am62b; break ;;
		esac
	done
fi

if [ "$dry" = 1 ]; then
	echo "board $board"
else
	# once per boot: a second run would mount every file twice
	[ ! -e "$run/board" ] || exit 0
	echo "$board" > "$run/board"
fi

dir=/usr/share/board/$board
[ -d "$root$dir" ] || exit 0

rc=0
n=0
hup=0
for f in $(cd "$root$dir" && find . -type f | sort); do
	f=${f#./}
	if [ ! -f "$root/$f" ]; then
		# a board file replaces one of the image's, never adds one
		echo "board-detect: $dir/$f: no /$f to replace" >&2
		rc=1
		continue
	fi
	if [ "$dry" = 1 ]; then
		echo "bind $dir/$f /$f"
	elif ! mount -o bind "$root$dir/$f" "$root/$f"; then
		echo "board-detect: cannot mount $dir/$f on /$f" >&2
		rc=1
		continue
	fi
	n=$((n + 1))
	[ "$f" != etc/inittab ] || hup=1
done

if [ "$dry" = 1 ]; then
	[ "$hup" = 0 ] || echo "reload /etc/inittab"
else
	[ "$hup" = 0 ] || kill -HUP "$init_pid"
	echo "board-detect: $board, $n file(s) from $dir"
fi
exit "$rc"
