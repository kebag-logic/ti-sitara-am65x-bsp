#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Host test of trace-skip.sh and trace-skip-trigger.c on a fake tracefs and a fake media block (no kernel tracer).
# Usage: test-trace-skip.sh [MILAN_SRC_DIR] (the folder with media.h, shmblk.h and shmblk.c; by default the
# tree's milan-linux/src). Needs cc.

set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
[ $# -le 1 ] || {
	echo "usage: test-trace-skip.sh [MILAN_SRC_DIR]" >&2
	exit 2
}
SRC=${1:-$HERE/../../milan-linux/src}
[ -d "$SRC" ] || {
	echo "test-trace-skip: $SRC is not a directory" >&2
	exit 2
}
for f in media.h shmblk.h shmblk.c; do
	[ -f "$SRC/$f" ] || {
		echo "test-trace-skip: $SRC/$f is missing" >&2
		exit 2
	}
done
for f in trace-skip.sh trace-skip-trigger.c trace-skip-fake-media.c; do
	[ -f "$HERE/$f" ] || {
		echo "test-trace-skip: $f is missing next to the test" >&2
		exit 2
	}
done

W=$(mktemp -d)
trap 'rm -rf "$W"' EXIT
T="$W/t"

# ---------------------------------------------------------------- build ---

build() { # build OUTNAME SOURCE_C
	if cc -std=gnu11 -O2 -Wall -Wextra -Werror -I"$SRC" "$2" "$SRC/shmblk.c" \
			-o "$W/$1" 2>"$W/cc-$1.log"; then
		return 0
	fi
	if cc -std=gnu11 -O2 -Wall -Wextra -Werror -I"$SRC" "$2" "$SRC/shmblk.c" \
			-lrt -o "$W/$1" 2>>"$W/cc-$1.log"; then
		return 0
	fi
	cat "$W/cc-$1.log" >&2
	echo "test-trace-skip: build of $1 failed" >&2
	exit 1
}

build trace-skip-fake-media "$HERE/trace-skip-fake-media.c"
build trace-skip-trigger "$HERE/trace-skip-trigger.c"

# ------------------------------------------------------- fake tracefs ---

mkdir -p "$T/options" "$T/osnoise"
for c in 0 1 2 3; do
	mkdir -p "$T/per_cpu/cpu$c"
done
printf '%s\n' 1 > "$T/tracing_on"
printf '%s\n' nop > "$T/current_tracer"
printf '%s\n' "[local] global counter uptime perf mono mono_raw boot" \
	> "$T/trace_clock"
printf '%s\n' f > "$T/tracing_cpumask"
printf '%s\n' 128 > "$T/saved_cmdlines_size"
: > "$T/set_event"
printf '%s\n' "# tracer: nop" "#" " fake-1 [001] ..... 1.000000: x: y" \
	> "$T/trace"
: > "$T/trace_marker"
printf '%s\n' "timerlat osnoise function nop" > "$T/available_tracers"
printf '%s\n' "irq:softirq_entry" "sched:sched_switch" > "$T/available_events"
printf '%s\n' 1 > "$T/options/overwrite"
printf '%s\n' 1 > "$T/options/record-cmd"
printf '%s\n' "0-3" > "$T/osnoise/cpus"
printf '%s\n' 1000 > "$T/osnoise/timerlat_period_us"
printf '%s\n' 0 > "$T/osnoise/stop_tracing_us"
printf '%s\n' 0 > "$T/osnoise/stop_tracing_total_us"
for c in 0 1 2 3; do
	printf '%s\n' "7 (expanded: 1408)" > "$T/per_cpu/cpu$c/buffer_size_kb"
	printf '%s\n' "entries: 10" > "$T/per_cpu/cpu$c/stats"
done

TRACEFS="$W/t"
STATE="$W/state"
TRIGGER="$W/trace-skip-trigger"
TRIGGER_CPU=
MEDIA=/tsk-test-$$
export TRACEFS STATE TRIGGER TRIGGER_CPU MEDIA

# ------------------------------------------------------------- helpers ---

CASE=
CASE_FAIL=0
TOTAL_FAIL=0
NCASE=0

begin() {
	CASE=$1
	CASE_FAIL=0
	NCASE=$((NCASE + 1))
}

fail() {
	echo "FAIL $CASE: $*"
	CASE_FAIL=$((CASE_FAIL + 1))
}

check() { # check LABEL EXPECTED ACTUAL
	if [ "$2" != "$3" ]; then
		fail "$1 differs: expected [$2], got [$3]"
	fi
}

end() {
	if [ $CASE_FAIL -eq 0 ]; then
		echo "ok $CASE"
	else
		TOTAL_FAIL=$((TOTAL_FAIL + CASE_FAIL))
	fi
}

# ---------------------------------------------------------------- cases ---

begin setup
sh "$HERE/trace-skip.sh" setup || fail "trace-skip.sh setup failed"
check trace_clock mono "$(cat "$T/trace_clock")"
check tracing_cpumask 7 "$(cat "$T/tracing_cpumask")"
check per_cpu/cpu1/buffer_size_kb 24576 "$(cat "$T/per_cpu/cpu1/buffer_size_kb")"
check per_cpu/cpu3/buffer_size_kb 64 "$(cat "$T/per_cpu/cpu3/buffer_size_kb")"
check "set_event event lines" 15 "$(grep -c . "$T/set_event")"
check "set_event first event" "sched:sched_switch" \
	"$(sed -n '/./p' "$T/set_event" | head -1)"
[ -f "$W/state" ] || fail "state file $W/state is missing"
end

begin skip
# The fake tracefs has no kernel to record into the buffer, and the skips
# action truncates the trace file before arming. Simulate one recorded
# line: once tracing_on goes to 1 (which happens after the truncation),
# append the fake-1 record so the frozen buffer can be captured.
(
	i=0
	while [ "$(cat "$T/tracing_on" 2>/dev/null)" != 1 ] && [ $i -lt 100 ]; do
		sleep 0.02
		i=$((i + 1))
	done
	if [ "$(cat "$T/tracing_on" 2>/dev/null)" = 1 ]; then
		printf '%s\n' " fake-1 [001] ..... 1.000000: x: y" >> "$T/trace"
	fi
) &
"$W/trace-skip-fake-media" "$MEDIA" 2 300 5 &
fwpid=$!
sh "$HERE/trace-skip.sh" skips 1 20 "$W/out" || fail "skips action failed"
wait "$fwpid" || fail "fake writer exited non-zero"
if [ -f "$W/out/skip-0.trace.gz" ]; then
	gunzip -c "$W/out/skip-0.trace.gz" 2>/dev/null | grep -q fake-1 ||
		fail "skip-0.trace.gz does not contain fake-1"
else
	fail "skip-0.trace.gz is missing"
fi
grep '^SKIP ' "$W/out/skip-0.info" 2>/dev/null | grep -q 'talker=2' ||
	fail "skip-0.info has no SKIP line with talker=2"
grep '^SKIP ' "$W/out/skip-0.info" 2>/dev/null | grep -q 'skipped=0->5' ||
	fail "skip-0.info SKIP line does not contain skipped=0->5"
check tracing_on 0 "$(cat "$T/tracing_on")"
grep -q "trace-skip-trigger: talker=2" "$T/trace_marker" 2>/dev/null ||
	fail "trace_marker lacks the trace-skip-trigger: talker=2 line"
for c in 0 1 2; do
	[ -f "$W/out/skip-0.stats-cpu$c" ] || fail "skip-0.stats-cpu$c is missing"
done
end

begin timeout
"$W/trace-skip-fake-media" "$MEDIA" 1 60000 3 &
gwpid=$!
rc=0
out=$(sh "$HERE/trace-skip.sh" skips 1 2 "$W/out2" 2>&1) || rc=$?
check "skips exit code" 0 "$rc"
case "$out" in
*"no skip in"*) : ;;
*) fail "output lacks 'no skip in': $out" ;;
esac
[ ! -e "$W/out2/skip-0.trace.gz" ] || fail "skip-0.trace.gz exists after timeout"
kill "$gwpid" 2>/dev/null || fail "could not kill the fake writer"
wait "$gwpid" 2>/dev/null || true
if [ -e "/dev/shm/tsk-test-$$" ]; then
	rm -f "/dev/shm/tsk-test-$$"
fi
end

begin teardown
sh "$HERE/trace-skip.sh" teardown || fail "trace-skip.sh teardown failed"
check tracing_on 0 "$(cat "$T/tracing_on")"
check current_tracer nop "$(cat "$T/current_tracer")"
check "set_event empty" "" "$(cat "$T/set_event")"
check trace_clock local "$(cat "$T/trace_clock")"
check tracing_cpumask f "$(cat "$T/tracing_cpumask")"
check per_cpu/cpu1/buffer_size_kb 7 "$(cat "$T/per_cpu/cpu1/buffer_size_kb")"
check osnoise/cpus "0-3" "$(cat "$T/osnoise/cpus")"
[ ! -e "$W/state" ] || fail "state file $W/state still exists"
end

begin "dry run"
rc=0
out=$(sh "$HERE/trace-skip.sh" -n skips 1 60 /x 2>&1) || rc=$?
check "dry skips exit code" 0 "$rc"
printf '%s\n' "$out" | grep -q '^run .*trace-skip-trigger -t' ||
	fail "no 'run ... trace-skip-trigger -t' line in: $out"
printf '%s\n' "$out" | grep -q 'gzip -c' ||
	fail "no 'gzip -c' line in: $out"
end

# ----------------------------------------------------------------- exit ---

if [ $TOTAL_FAIL -ne 0 ]; then
	echo "FAILED: $TOTAL_FAIL check(s) failed"
	exit 1
fi
echo "all $NCASE cases passed"
exit 0