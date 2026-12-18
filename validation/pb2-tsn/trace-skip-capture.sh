#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Host side of the talker-skip trace (runbook: trace-skip.md). Drives
# trace-skip.sh on a PocketBeagle 2 running the trace kernel over ssh, and
# fetches and analyses what it saved.
#
# build      cross-compile trace-skip-trigger (CC: the image's Buildroot
#            cross compiler) against this checkout's media.h, static
# install    copy trace-skip.sh and the trigger to BOARD_DIR on HOST
# preflight  the trace kernel, tracefs, free memory, room in OUT_DIR, the
#            talkers and their skip counts, no other tracer running
# skips      setup, then the skip loop, detached on the board (survives ssh);
#            late freezes on the talkers' first late PDU instead of a skip
# timerlat   setup, then one timerlat run on CPU 1, detached on the board
# status     trace-skip.sh status, the run log's tail, the files saved
# fetch      copy OUT_DIR to LOCAL_DIR
# analyze    trace-skip-analyze.py on every save in LOCAL_DIR, into .txt
# teardown   stop a run (by its PID file), tracing off, everything as found
#
# usage: trace-skip-capture.sh [-n] build
#        trace-skip-capture.sh [-n] HOST install|preflight|status|teardown
#        trace-skip-capture.sh [-n] HOST skips N MAX_S [skipped|late]
#        trace-skip-capture.sh [-n] HOST timerlat MAX_S [PRIO]
#        trace-skip-capture.sh [-n] HOST fetch LOCAL_DIR
#        trace-skip-capture.sh [-n] analyze LOCAL_DIR
#   -n   print the commands instead of running them
# Environment (defaults): CC (aarch64-linux-gcc), TRIGGER_BIN (./trace-skip-trigger),
#   BOARD_DIR (/tmp/trace-skip), OUT_DIR (/data/trace-skip), SSH (ssh), SCP (scp -O)
# Exit: 0 done, 1 error, 2 usage.

set -eu

usage() { sed -n '/^# usage:/,/^# Exit/p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; }

DRY=0
if [ "${1:-}" = -n ]; then DRY=1; shift; fi
[ $# -ge 1 ] || usage

HERE=$(cd "$(dirname "$0")" && pwd)
BSP=$(cd "$HERE/../.." && pwd)
CC=${CC:-aarch64-linux-gcc}
TRIGGER_BIN=${TRIGGER_BIN:-./trace-skip-trigger}
BOARD_DIR=${BOARD_DIR:-/tmp/trace-skip}
OUT_DIR=${OUT_DIR:-/data/trace-skip}
SSH=${SSH:-ssh}
SCP=${SCP:-scp -O}

run() {
	if [ $DRY = 1 ]; then echo "$*"; else "$@"; fi
}
# on HOST CMD: one shell command line on the board
on() {
	h=$1; shift
	if [ $DRY = 1 ]; then echo "$SSH $h '$*'"; else $SSH "$h" "$*"; fi
}

case $1 in
build)
	[ $# -eq 1 ] || usage
	run "$CC" -std=gnu11 -O2 -Wall -Wextra -Werror -static -I"$BSP/milan-linux/src" \
		"$HERE/trace-skip-trigger.c" "$BSP/milan-linux/src/shmblk.c" -o "$TRIGGER_BIN"
	exit 0 ;;
analyze)
	[ $# -eq 2 ] || usage
	found=0
	for f in "$2"/*/skip-*.trace.gz "$2"/skip-*.trace.gz; do
		[ -e "$f" ] || continue
		found=1; run python3 "$HERE/trace-skip-analyze.py" "$f" > "${f%.trace.gz}.txt" || true
		[ $DRY = 1 ] || echo "$f: $(grep '^Longest non-talker work' "${f%.trace.gz}.txt" || echo 'see the .txt')"
	done
	for f in "$2"/*/timerlat-*.trace.gz "$2"/timerlat-*.trace.gz; do
		[ -e "$f" ] || continue
		found=1; run python3 "$HERE/trace-skip-analyze.py" --timerlat "$f" > "${f%.trace.gz}.txt" || true
		[ $DRY = 1 ] || echo "$f: $(grep '^Longest non-talker work' "${f%.trace.gz}.txt" || echo 'see the .txt')"
	done
	[ $found = 1 ] || [ $DRY = 1 ] || { echo "no saves in $2" >&2; exit 1; }
	exit 0 ;;
esac

[ $# -ge 2 ] || usage
H=$1; ACTION=$2; shift 2
# the board script, pinned to the housekeeping CPU 0 at nice 10; its trigger pins itself to CPU 0 too
B="taskset -c 0 nice -n 10 sh $BOARD_DIR/trace-skip.sh"

case $ACTION in
install)
	[ $# -eq 0 ] || usage
	[ $DRY = 1 ] || [ -x "$TRIGGER_BIN" ] || { echo "$TRIGGER_BIN: run build first" >&2; exit 1; }
	on "$H" "mkdir -p $BOARD_DIR"
	run $SCP "$HERE/trace-skip.sh" "$TRIGGER_BIN" "$H:$BOARD_DIR/"
	on "$H" "chmod 755 $BOARD_DIR/trace-skip-trigger && md5sum $BOARD_DIR/*"
	;;
preflight)
	[ $# -eq 0 ] || usage
	on "$H" "uname -r; grep -E 'MemAvailable|Hugetlb' /proc/meminfo; df -h ${OUT_DIR%/*}; \
pidof milan-mediad; milan-dp | grep -E '^(n_talkers|talker[0-9]*_(active|skipped|late|pto_ns))='; milan-napi eth0; \
for t in available_events current_tracer set_event; do [ -e /sys/kernel/tracing/\$t ] || echo \"no /sys/kernel/tracing/\$t\"; done; \
$B status"
	;;
skips)
	[ $# -ge 2 ] && [ $# -le 3 ] || usage
	on "$H" "mkdir -p $OUT_DIR && $B setup && (COUNTER=${3:-skipped} nohup $B skips $1 $2 $OUT_DIR > $OUT_DIR/run.log 2>&1 < /dev/null & echo \$! > $OUT_DIR/run.pid) && sleep 1 && cat $OUT_DIR/run.log"
	;;
timerlat)
	[ $# -ge 1 ] && [ $# -le 2 ] || usage
	on "$H" "mkdir -p $OUT_DIR && $B setup && (TIMERLAT_PRIO=${2:-95} nohup $B timerlat $1 $OUT_DIR > $OUT_DIR/timerlat.log 2>&1 < /dev/null & echo \$! > $OUT_DIR/run.pid) && sleep 2 && cat $OUT_DIR/timerlat.log"
	;;
status)
	[ $# -eq 0 ] || usage
	on "$H" "$B status; tail -5 $OUT_DIR/run.log $OUT_DIR/timerlat.log 2>/dev/null; ls -la $OUT_DIR 2>/dev/null"
	;;
fetch)
	[ $# -eq 1 ] || usage
	run mkdir -p "$1"
	run $SCP -r "$H:$OUT_DIR" "$1/"
	;;
teardown)
	[ $# -eq 0 ] || usage
	on "$H" "if [ -f $OUT_DIR/run.pid ]; then p=\$(cat $OUT_DIR/run.pid); kill \$p 2>/dev/null && echo stopped \$p; \
for c in \$(pidof trace-skip-trigger); do kill \$c; echo stopped trigger \$c; done; fi; $B teardown; $B status"
	;;
*) usage ;;
esac
