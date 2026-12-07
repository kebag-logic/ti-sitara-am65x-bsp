#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Host test of the daemons' record on the microSD (avb-trace.sh run), on a
# procfs tree of its own, with a flexptpd-status and a cyclictest that read
# and print what the test sets:
#
#   - gptp: flexptpd's port as it changes (grandmaster, lock, steps), a
#     second with no Sync and no update of the block, the block gone;
#   - wait: a daemon thread runnable and not run for 50 ms of a second, and
#     one in D, where it waits, and about how long;
#   - daemon: flexptpd restarted under another pid;
#   - probe: cyclictest's worst wake latency at flexptpd's priority and CPU;
#   - log: the syslog's lines from the boot's first, and flexptpd's log's;
#   - obs: milan-obs's summary while it runs; its frozen recorder saved
#     next to the record and re-armed; one save per OBS_SAVE_S, the rest
#     re-armed and counted;
#   - the record: on the "microSD" within a flush, kept through a kill -9;
#     a restart in the same boot appends and copies no log line twice; a
#     SIGTERM writes what is pending; two files of MAX_KB at most.
#
# usage: test-avb-trace.sh [BSP root]
# Exit 0 = pass, 1 = fail.

set -u

HERE=$(cd "$(dirname "$0")" && pwd)
BSP=${1:-$(cd "$HERE/../.." && pwd)}
TRACE=$BSP/br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-trace.sh
T=$(mktemp -d) && [ -n "$T" ] && [ -d "$T" ] || { echo "$0: no temporary directory (mktemp): not run" >&2; exit 1; }
export AVB_DIAG_FILE="$T/diag.env" AVB_DIAG_BIN="${TRACE%/*}/avb-diag"
"$AVB_DIAG_BIN" on || exit 1
RUNNER=
cleanup() {
	[ -n "$RUNNER" ] && { pkill -9 -P "$RUNNER" 2>/dev/null; kill -9 "$RUNNER" 2>/dev/null; }
	wait 2>/dev/null
	rm -rf "$T"
}
trap cleanup EXIT
trap 'exit 1' INT TERM
FAILS=0

ok()  { echo "  ok    $*"; }
bad() { echo "  FAIL  $*"; FAILS=$((FAILS + 1)); }

P=$T/proc
KEEP=$T/keep

# a thread's stat line: proc(5)'s fields, state 3, processor 39, rt_priority 40
stat_line() { # pid comm state cpu prio
	f="$1 ($2) $3"
	i=4
	while [ "$i" -le 52 ]; do
		case $i in 39) f="$f $4" ;; 40) f="$f $5" ;; *) f="$f 0" ;; esac
		i=$((i + 1))
	done
	echo "$f"
}
thread() { # pid tid comm state cpu prio run_delay_ns
	mkdir -p "$P/$1/task/$2"
	stat_line "$2" "$3" "$4" "$5" "$6" > "$P/$1/task/$2/stat"
	echo "1000 $7 10" > "$P/$1/task/$2/schedstat"
	echo 0 > "$P/$1/task/$2/wchan"
	[ "$1" = "$2" ] && cp "$P/$1/task/$2/stat" "$P/$1/stat"
}

mkdir -p "$P/sys/kernel/random" "$T/run" "$T/bin" "$T/ram"
echo "100.00 50.00" > "$P/uptime"
echo 11111111-2222-3333-4444-555555555555 > "$P/sys/kernel/random/boot_id"
thread 101 101 flexptpd S 0 53 0
thread 202 202 milan-ctrld S 0 40 0
thread 202 203 aecp S 0 40 0
thread 303 303 milan-mediad S 2 70 0
echo 101 > "$T/run/flexptpd.pid"
echo 202 > "$T/run/milan-ctrld.pid"
echo 303 > "$T/run/milan-mediad.pid"

# flexptpd-status: the port in gptp.txt, its Syncs and updates counting 8 a
# second from the clock unless gptp.pause holds them; none without gptp.txt
cat > "$T/bin/flexptpd-status" <<EOF
#!/bin/sh
[ "\$1" = flexptpd.eth0 ] && [ -r "$T/gptp.txt" ] || exit 1
n=\$((\$(date +%s) * 8))
[ -r "$T/gptp.pause" ] && n=\$(cat "$T/gptp.pause")
cat "$T/gptp.txt"
echo "updates \$n"
echo "syncRx \$n"
EOF
cat > "$T/bin/cyclictest" <<EOF
#!/bin/sh
echo "\$*" >> "$T/cyclictest.args"
d=1
while [ \$# -gt 0 ]; do [ "\$1" = -D ] && d=\$2; shift; done
sleep "\$d"
echo "T: 0 ( 999) P:53 I:5000 C:    200 Min:      4 Act:    9 Avg:    7 Max:    6123"
EOF
# milan-obs: its recorder's state in obs.state, its calls in obs.calls
cat > "$T/bin/milan-obs" <<EOF
#!/bin/sh
echo "\$1" >> "$T/obs.calls"
case "\$1" in
summary) echo "recorder state=\$(cat "$T/obs.state") records=12 triggers=1 reason=held"; echo "chan cpu2.timer runs=5" ;;
dump) echo "# recorder frozen; trigger held src=2 arg=4242" ;;
rearm) echo armed > "$T/obs.state" ;;
esac
EOF
echo armed > "$T/obs.state"
mkdir -p "$T/obsrun"
chmod +x "$T/bin/flexptpd-status" "$T/bin/cyclictest" "$T/bin/milan-obs"
port() { # gmIdentity locked steps
	printf 'portState SLAVE\nlinkUp 1\nasCapable 1\ngmPresent 1\nlocked %s\ngmIdentity %s\nsteps %s\n' \
		"$2" "$1" "$3" > "$T/gptp.txt.new"
	printf 'gmChanges 1\nlogSyncInterval -3\nsyncTimeouts 0\nannounceTimeouts 0\n' >> "$T/gptp.txt.new"
	mv "$T/gptp.txt.new" "$T/gptp.txt"
}
port 3cc0c6.fffe.0a0001 1 0

printf 'Dec  3 05:00:01 bridge kernel: booting\nDec  3 05:00:02 bridge milan-ctrld[202]: link up\n' > "$T/messages"
echo "flexptpd: started" > "$T/flexptpd.log"

export AVB_ENV=/dev/null AVB_INTERFACE=eth0 AVB_TRACE_DIR="$KEEP" AVB_TRACE_RUN="$T/ram" \
	AVB_TRACE_FLUSH_S=1 AVB_TRACE_PROBE_S=1 AVB_TRACE_WAIT_MS=20 AVB_TRACE_PROC="$P" \
	AVB_TRACE_PIDS="flexptpd=$T/run/flexptpd.pid milan-ctrld=$T/run/milan-ctrld.pid milan-mediad=$T/run/milan-mediad.pid" \
	AVB_TRACE_STATUS="$T/bin/flexptpd-status" AVB_TRACE_CYCLICTEST="$T/bin/cyclictest" \
	AVB_TRACE_SYSLOG="$T/messages" AVB_GPTP_LOG="$T/flexptpd.log" \
	AVB_TRACE_OBS="$T/bin/milan-obs" AVB_TRACE_OBS_S=1 AVB_TRACE_OBS_SAVE_S=3600 \
	MILAN_OBS_RUN="$T/obsrun"

start_runner() {
	sh "$TRACE" run > "$T/runner.out" 2>&1 &
	RUNNER=$!
}
# Bound graceful shutdown so a target-shell failure cannot hang the suite.
stop_runner() {
	kill "$RUNNER"
	n=0
	while kill -0 "$RUNNER" 2>/dev/null && [ "$n" -lt 100 ]; do
		sleep 0.1; n=$((n + 1))
	done
	if kill -0 "$RUNNER" 2>/dev/null; then
		bad "SIGTERM did not stop the trace within 10 seconds"
		pkill -9 -P "$RUNNER" 2>/dev/null
		kill -9 "$RUNNER" 2>/dev/null
	fi
	wait "$RUNNER" 2>/dev/null
	RUNNER=
}
# a line matching the pattern in the record, within 10 s
has() { # pattern
	i=0
	while [ "$i" -lt 100 ]; do
		grep -q -- "$1" "$KEEP/trace.log" 2>/dev/null && return 0
		sleep 0.1; i=$((i + 1))
	done
	return 1
}
expect() { # description pattern
	if has "$2"; then ok "$1"; else bad "$1: no line like '$2' in the record"; fi
}

echo "--- avb-trace.sh run, on a procfs of its own ---"
start_runner
expect "it starts, with the boot's id" " start avb-trace [0-9]* on boot 11111111-2222"
expect "the syslog from the boot's first line" " log syslog Dec  3 05:00:01 bridge kernel: booting"
expect "flexptpd's log" " log flexptpd flexptpd: started"
expect "flexptpd's port at the start" " gptp portState SLAVE; gmIdentity 3cc0c6.fffe.0a0001; locked 1; steps 0;"
expect "a probe at flexptpd's priority and CPU, its worst wake latency" \
	" probe flexptpd's priority 53 on CPU 0: wake latency at most 6123 us, 7 us on average"
grep -q -- "-p 53 -a 0 -i 5000 -D 1" "$T/cyclictest.args" 2>/dev/null &&
	ok "cyclictest asked for the daemon's priority and CPU" ||
	bad "cyclictest's arguments: $(sort -u "$T/cyclictest.args" 2>/dev/null)"

port 3cc0c6.fffe.0b0002 0 2
expect "a grandmaster change, with the lock and the step count" \
	" gptp locked 1 -> 0; gmIdentity 3cc0c6.fffe.0a0001 -> 3cc0c6.fffe.0b0002; steps 0 -> 2;"

echo $(($(date +%s) * 8)) > "$T/gptp.pause"
expect "a second with no Sync" " gptp 0 Syncs in the last second, 8 asked (logSyncInterval -3)"
expect "a second with no update of the block" " gptp the block not updated in the last second"
rm -f "$T/gptp.pause"

mv "$T/gptp.txt" "$T/gptp.gone"
expect "the block gone" " gptp no status block flexptpd.eth0"
mv "$T/gptp.gone" "$T/gptp.txt"
expect "the block back" " gptp status block flexptpd.eth0 back"

echo "1000 50000000 12" > "$P/202/task/203/schedstat"
expect "a thread runnable and not run 50 ms of a second" \
	" wait milan-ctrld tid 203 (aecp) runnable and not run for 50 ms of the last second"

stat_line 202 milan-ctrld D 0 40 > "$P/202/task/202/stat"
echo jbd2_log_wait_commit > "$P/202/task/202/wchan"
expect "a thread in D, where it waits" " wait milan-ctrld tid 202 (milan-ctrld) in D, waiting in jbd2_log_wait_commit"
sleep 0.6
stat_line 202 milan-ctrld S 0 40 > "$P/202/task/202/stat"
expect "out of D, and about how long" " wait milan-ctrld tid 202 (milan-ctrld) out of D after about [0-9]* ms"

thread 111 111 flexptpd S 0 53 0
echo 111 > "$T/run/flexptpd.pid"
expect "flexptpd restarted under another pid" " daemon flexptpd pid 101 -> 111"

echo "Dec  3 05:01:00 bridge milan-ctrld[202]: grandmaster 3cc0c6fffe0b0002" >> "$T/messages"
expect "a syslog line as it comes" " log syslog Dec  3 05:01:00 bridge milan-ctrld\[202\]: grandmaster"
expect "the wall clock with each flush" " clock 20[0-9-]*T[0-9:]*Z"

[ -s "$T/obs.calls" ] && bad "milan-obs asked while it was not running" ||
	ok "milan-obs not asked while it does not run"
touch "$T/obsrun/found"
expect "the observer's summary while it runs" " obs recorder state=armed records=12"
expect "each line of it" " obs chan cpu2.timer runs=5"
echo frozen > "$T/obs.state"
expect "a frozen recorder, saved and re-armed" " obs recorder state=frozen .*; saved as obs-100.00.txt, re-armed"
grep -q "trigger held src=2" "$KEEP/obs-100.00.txt" 2>/dev/null && grep -q rearm "$T/obs.calls" &&
	ok "the recorder's dump next to the record, then re-armed" || bad "no saved dump or no re-arm"
echo frozen > "$T/obs.state"
expect "frozen again within OBS_SAVE_S: re-armed, counted, not saved" \
	" obs 1 frozen recorder(s) re-armed unsaved (one save per 3600 s)"
[ "$(grep -c '^dump' "$T/obs.calls")" = 1 ] && [ "$(grep -c '^rearm' "$T/obs.calls")" = 2 ] &&
	ok "one dump for two triggers" || bad "dumps: $(grep -c '^dump' "$T/obs.calls"), want 1"
rm -f "$T/obsrun/found"

echo "--- kept through a kill -9 ---"
before=$(wc -l < "$KEEP/trace.log")
pkill -9 -P "$RUNNER"; kill -9 "$RUNNER"; wait "$RUNNER" 2>/dev/null; RUNNER=
[ "$(wc -l < "$KEEP/trace.log")" -ge "$before" ] && [ "$before" -gt 10 ] &&
	ok "the record holds its $before lines after a kill -9" || bad "the record after a kill -9: $(wc -l < "$KEEP/trace.log") lines"

echo "--- a restart in the same boot ---"
echo "Dec  3 05:02:00 bridge kernel: after the restart" >> "$T/messages"
start_runner
expect "the restart appends" " log syslog Dec  3 05:02:00 bridge kernel: after the restart"
n=$(grep -c " start avb-trace " "$KEEP/trace.log")
[ "$n" = 2 ] && ok "both starts in the one record" || bad "$n starts in the record"
n=$(grep -c "bridge kernel: booting" "$KEEP/trace.log")
[ "$n" = 1 ] && ok "no syslog line copied twice" || bad "the boot's first syslog line $n times"

echo "--- a SIGTERM writes what is pending ---"
sleep 1.2
echo "Dec  3 05:03:00 bridge kernel: the last line" >> "$T/messages"
sleep 1.1                       # read into RAM at the second's end, past the flush it may have just done
stop_runner
grep -q " log syslog Dec  3 05:03:00 bridge kernel: the last line" "$KEEP/trace.log" &&
	grep -q " stop avb-trace " "$KEEP/trace.log" &&
	ok "the last line and the stop, written at the SIGTERM" || bad "the SIGTERM: $(tail -n 3 "$KEEP/trace.log")"

echo "--- two files of MAX_KB at most ---"
i=0
while [ "$i" -lt 200 ]; do echo "Dec  3 05:04:00 bridge filler line $i of the syslog, to fill the record"; i=$((i + 1)); done >> "$T/messages"
AVB_TRACE_MAX_KB=4 start_runner
sleep 3
i=0
while [ "$i" -lt 200 ]; do echo "Dec  3 05:05:00 bridge filler line $i of the syslog, to fill the record"; i=$((i + 1)); done >> "$T/messages"
sleep 3
stop_runner
a=$(wc -c < "$KEEP/trace.log"); b=$(wc -c < "$KEEP/trace.log.1" 2>/dev/null || echo 0)
# a file is moved aside past 4 KB: each holds at most 4 KB and the last flush
[ "$b" -gt 4096 ] && [ "$b" -lt 40000 ] && [ "$a" -lt 40000 ] &&
	ok "trace.log.1 moved aside past 4 KB ($b octets), trace.log $a octets" ||
	bad "the files past MAX_KB: trace.log $a, trace.log.1 $b octets"

if [ "$FAILS" -ne 0 ]; then
	echo "--- the record ---"; cat "$KEEP/trace.log.1" "$KEEP/trace.log" 2>/dev/null | tail -n 60
	echo "--- the runner ---"; cat "$T/runner.out"
	echo "test-avb-trace: FAIL ($FAILS)"
	exit 1
fi
echo "test-avb-trace: PASS"
