#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Trace what holds CPU 1 around a talker skip, on the trace kernel only
# (docs/developer/trace-kernel.md). Runbook: trace-skip.md.
#
# setup     per-CPU ring buffers (CPUs 0-2 recorded, CPU 1 the largest), the
#           monotonic trace clock, and the events: scheduler switches and
#           wakeups, IRQ handlers, softirq raise/entry/exit, IPIs, hrtimer
#           expiry, NAPI polls, net_dev_xmit, workqueue items
# skips     arm, wait for a talker skip (trace-skip-trigger freezes the buffer),
#           save it, re-arm; until N saves or MAX_S seconds. COUNTER=late
#           freezes on a late PDU instead
# timerlat  the timerlat tracer on CPU 1 alone, stopped by the first latency
#           above TIMERLAT_STOP_US, then saved; run it on its own: it adds a
#           real-time thread on CPU 1
# status    what is set now; "tracing: off" is the state for overhead runs
# teardown  tracing off, events off, buffers, clock and CPU mask as found
#
# usage: trace-skip.sh [-n] setup
#        trace-skip.sh [-n] skips N MAX_S OUTDIR
#        trace-skip.sh [-n] timerlat MAX_S OUTDIR
#        trace-skip.sh [-n] status|teardown
#   -n   print every write and command instead of doing it
# Environment (defaults): TRACEFS (/sys/kernel/tracing), TRIGGER (trace-skip-trigger
#   next to this script), TRIGGER_CPU (0), MEDIA (/milan-media), PERIOD_US (10000),
#   CPUMASK (7: CPUs 0-2), BUF_KB_CPU0 (12288), BUF_KB_CPU1 (24576), BUF_KB_CPU2 (12288),
#   BUF_KB_OTHER (64), TIMERLAT_PRIO (95, the kernel's; 70 is the talker's),
#   TIMERLAT_STOP_US (125), TIMERLAT_STOP_IRQ_US (100), STATE (/tmp/trace-skip.state),
#   COUNTER (skipped, or late)
# Exit: 0 done, 1 error, 2 usage.

set -eu

usage() { sed -n '/^# usage:/,/^# Exit/p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; }

DRY=0
if [ "${1:-}" = -n ]; then DRY=1; shift; fi
[ $# -ge 1 ] || usage
ACTION=$1; shift

T=${TRACEFS:-/sys/kernel/tracing}
HERE=$(cd "$(dirname "$0")" && pwd)
TRIGGER=${TRIGGER:-$HERE/trace-skip-trigger}
TRIGGER_CPU=${TRIGGER_CPU-0}
MEDIA=${MEDIA:-/milan-media}
PERIOD_US=${PERIOD_US:-10000}
CPUMASK=${CPUMASK:-7}
BUF_KB_CPU0=${BUF_KB_CPU0:-12288}
BUF_KB_CPU1=${BUF_KB_CPU1:-24576}
BUF_KB_CPU2=${BUF_KB_CPU2:-12288}
BUF_KB_OTHER=${BUF_KB_OTHER:-64}
TIMERLAT_PRIO=${TIMERLAT_PRIO:-95}
TIMERLAT_STOP_US=${TIMERLAT_STOP_US:-125}
TIMERLAT_STOP_IRQ_US=${TIMERLAT_STOP_IRQ_US:-100}
STATE=${STATE:-/tmp/trace-skip.state}
COUNTER=${COUNTER:-skipped}

EVENTS="sched:sched_switch sched:sched_wakeup
irq:irq_handler_entry irq:irq_handler_exit irq:softirq_raise irq:softirq_entry irq:softirq_exit
ipi:ipi_entry ipi:ipi_exit timer:hrtimer_expire_entry timer:hrtimer_expire_exit
napi:napi_poll net:net_dev_xmit workqueue:workqueue_execute_start workqueue:workqueue_execute_end"

say() { echo "trace-skip: $*"; }
die() { echo "trace-skip: $*" >&2; exit 1; }

# w FILE VALUE: write VALUE to the tracefs file (truncating); a: append
w() {
	if [ $DRY = 1 ]; then echo "write $T/$1 <- '$2'"; else printf '%s\n' "$2" > "$T/$1"; fi
}
a() {
	if [ $DRY = 1 ]; then echo "append $T/$1 <- '$2'"; else printf '%s\n' "$2" >> "$T/$1"; fi
}
run() {
	if [ $DRY = 1 ]; then echo "run $*"; else "$@"; fi
}
# r FILE: the file's value (the first word of its first line; [x] for a choice list)
r() {
	if [ $DRY = 1 ]; then echo "?"; return; fi
	sed -n '1{s/.*\[\(.*\)\].*/\1/;s/ .*//;p;}' "$T/$1"
}

ncpus() { if [ $DRY = 1 ]; then echo 4; else ls -d "$T"/per_cpu/cpu* | wc -l; fi; }

need_trace_kernel() {
	[ $DRY = 1 ] && return 0
	[ -f "$T/available_events" ] || die "$T/available_events missing: not the trace kernel, or tracefs not mounted"
	grep -q '^irq:softirq_entry$' "$T/available_events" || die "irq:softirq_entry not available"
}

# The values setup changes, saved once so teardown puts them back.
save_state() {
	[ $DRY = 1 ] && { echo "save $STATE"; return; }
	[ -f "$STATE" ] && return 0
	{
		echo "trace_clock=$(r trace_clock)"
		echo "tracing_cpumask=$(cat "$T/tracing_cpumask")"
		echo "saved_cmdlines_size=$(r saved_cmdlines_size)"
		for d in "$T"/per_cpu/cpu*; do echo "$(basename "$d")=$(r "per_cpu/$(basename "$d")/buffer_size_kb")"; done
		for f in cpus timerlat_period_us stop_tracing_us stop_tracing_total_us; do echo "osnoise_$f=$(cat "$T/osnoise/$f")"; done
	} > "$STATE"
}
state() { sed -n "s/^$1=//p" "$STATE"; }
need_setup() { [ $DRY = 1 ] || [ -f "$STATE" ] || die "run setup first"; }

set_events() {
	w set_event ""
	for e in $EVENTS; do a set_event "$e"; done
}

buffers() {
	n=$(ncpus); c=0
	while [ $c -lt "$n" ]; do
		case $c in 0) kb=$BUF_KB_CPU0 ;; 1) kb=$BUF_KB_CPU1 ;; 2) kb=$BUF_KB_CPU2 ;; *) kb=$BUF_KB_OTHER ;; esac
		w "per_cpu/cpu$c/buffer_size_kb" "$kb"
		c=$((c + 1))
	done
}

setup() {
	need_trace_kernel
	save_state
	w tracing_on 0
	w current_tracer nop
	w trace_clock mono
	w options/overwrite 1
	w options/record-cmd 1
	w saved_cmdlines_size 8192
	w tracing_cpumask "$CPUMASK"
	buffers
	set_events
	w trace ""
	say "set up: CPUs mask $CPUMASK, buffers ${BUF_KB_CPU0}/${BUF_KB_CPU1}/${BUF_KB_CPU2} KiB on CPUs 0/1/2, clock mono"
}

# save BASE: the frozen buffer and how far back each recorded CPU reaches
save() {
	for c in 0 1 2; do run cp "$T/per_cpu/cpu$c/stats" "$1.stats-cpu$c"; done
	if [ $DRY = 1 ]; then echo "run nice -n 19 gzip -c $T/trace > $1.trace.gz"; else nice -n 19 gzip -c "$T/trace" > "$1.trace.gz"; fi
	say "saved $1.trace.gz"
}

trigger() { # TIMEOUT_S
	if [ -n "$TRIGGER_CPU" ]; then
		run taskset -c "$TRIGGER_CPU" "$TRIGGER" -t "$T" -m "$MEDIA" -p "$PERIOD_US" -w "$1" -c "$COUNTER"
	else
		run "$TRIGGER" -t "$T" -m "$MEDIA" -p "$PERIOD_US" -w "$1" -c "$COUNTER"
	fi
}

skips() { # N MAX_S OUTDIR
	[ $# -eq 3 ] || usage
	n=$1; max=$2; out=$3
	[ $DRY = 1 ] || [ -x "$TRIGGER" ] || die "$TRIGGER: not found or not executable"
	need_trace_kernel
	need_setup
	run mkdir -p "$out"
	start=$(date +%s); i=0
	while [ $i -lt "$n" ]; do
		left=$((max - ($(date +%s) - start)))
		[ $left -gt 0 ] || { say "time is up after $i saves"; break; }
		w trace ""
		w tracing_on 1
		say "armed $i at $(date +%T), waiting up to $left s"
		base=$out/skip-$i
		if [ $DRY = 1 ]; then trigger "$left"; rc=0; else
			rc=0; trigger "$left" > "$base.info" || rc=$?
		fi
		case $rc in
		0) save "$base"; i=$((i + 1)); [ $DRY = 0 ] || break ;;
		2) say "no skip in $left s"; rm -f "$base.info"; break ;;
		*) w tracing_on 0; die "trigger failed ($rc), see $base.info" ;;
		esac
	done
	w tracing_on 0
	say "$i saved in $out"
}

timerlat() { # MAX_S OUTDIR
	[ $# -eq 2 ] || usage
	max=$1; out=$2
	need_trace_kernel
	need_setup
	grep -qw timerlat "$T/available_tracers" 2>/dev/null || [ $DRY = 1 ] || die "timerlat tracer not available"
	run mkdir -p "$out"
	w tracing_on 0
	w osnoise/cpus 1
	w osnoise/timerlat_period_us 1000
	w osnoise/stop_tracing_us "$TIMERLAT_STOP_IRQ_US"
	w osnoise/stop_tracing_total_us "$TIMERLAT_STOP_US"
	w trace ""
	w current_tracer timerlat
	w tracing_on 1
	if [ "$TIMERLAT_PRIO" != 95 ]; then
		if [ $DRY = 1 ]; then echo "run chrt -f -p $TIMERLAT_PRIO <pid of timerlat/1>"; else
			pid=$(ps -o pid,comm | awk '$2 == "timerlat/1" {print $1}')
			[ -n "$pid" ] || die "no timerlat/1 thread"
			chrt -f -p "$TIMERLAT_PRIO" "$pid"
		fi
	fi
	say "timerlat on CPU 1 at FIFO $TIMERLAT_PRIO, stops above $TIMERLAT_STOP_IRQ_US us (IRQ) or $TIMERLAT_STOP_US us (thread), up to $max s"
	waited=0
	while [ $DRY = 0 ] && [ $waited -lt "$max" ] && [ "$(r tracing_on)" = 1 ]; do
		sleep 1; waited=$((waited + 1))
	done
	w tracing_on 0
	stamp=$(date +%Y%m%d-%H%M%S)
	if [ $DRY = 0 ]; then
		echo "stopped_by_threshold=$([ $waited -lt "$max" ] && echo 1 || echo 0) waited_s=$waited" > "$out/timerlat-$stamp.info"
	fi
	save "$out/timerlat-$stamp"
	w current_tracer nop
}

status() {
	echo "kernel: $(uname -r)"
	if [ $DRY = 0 ] && [ ! -f "$T/available_tracers" ]; then echo "tracing: not available (no tracefs at $T)"; return; fi
	on=$(r tracing_on); tracer=$(r current_tracer)
	if [ $DRY = 0 ]; then
		nev=$(grep -c . "$T/set_event" || true)
	else
		nev=?
	fi
	echo "tracer: $tracer  events: $nev  tracing_on: $on  clock: $(r trace_clock)  cpumask: $(r tracing_cpumask)"
	if [ "$tracer" = nop ] && [ "$nev" = 0 ]; then echo "tracing: off"; else echo "tracing: ON"; fi
	n=$(ncpus); c=0
	while [ $c -lt "$n" ]; do echo "cpu$c buffer_size_kb: $(r "per_cpu/cpu$c/buffer_size_kb")"; c=$((c + 1)); done
}

teardown() {
	w tracing_on 0
	w current_tracer nop
	w set_event ""
	w trace ""
	if [ $DRY = 0 ] && [ ! -f "$STATE" ]; then say "no $STATE: buffers, clock and CPU mask left as they are"; return; fi
	if [ $DRY = 1 ]; then echo "restore from $STATE"; return; fi
	w trace_clock "$(state trace_clock)"
	w tracing_cpumask "$(state tracing_cpumask)"
	w saved_cmdlines_size "$(state saved_cmdlines_size)"
	for d in "$T"/per_cpu/cpu*; do
		c=$(basename "$d"); w "per_cpu/$c/buffer_size_kb" "$(state "$c")"
	done
	for f in cpus timerlat_period_us stop_tracing_us stop_tracing_total_us; do w "osnoise/$f" "$(state "osnoise_$f")"; done
	rm -f "$STATE"
	say "torn down, as found"
}

case $ACTION in
setup) [ $# -eq 0 ] || usage; setup ;;
skips) skips "$@" ;;
timerlat) timerlat "$@" ;;
status) [ $# -eq 0 ] || usage; status ;;
teardown) [ $# -eq 0 ] || usage; teardown ;;
*) usage ;;
esac
