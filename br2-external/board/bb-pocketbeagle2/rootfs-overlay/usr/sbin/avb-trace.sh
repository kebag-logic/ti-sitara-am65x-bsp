#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# Persist daemon events across reboots. Each line starts with uptime and event type.
#
#   gptp    flexptpd's port as it changes (flexptpd-status, every second): its
#           state, link, asCapable, grandmaster, lock, steps and timeouts; a
#           second with under half the Syncs its logSyncInterval asks, or with
#           no update of the block
#   wait    a daemon's thread runnable and not run for more than WAIT_MS in a
#           second (schedstat's run_delay); a thread in D, an uninterruptible
#           wait such as a write to the microSD, where it waits and for how
#           long (10 looks a second); each minute, each daemon's worst second
#   probe   cyclictest at flexptpd's and milan-ctrld's priority, on their CPU:
#           the worst wake latency of every PROBE_S
#   daemon  a daemon's pid as it changes (a restart, a stop)
#   log     the syslog's and flexptpd's log lines, from the boot's first
#   clock   the wall clock at each flush, for the uptimes before it
#   obs     the outside observer (milan-obs, when S97milan-obs runs it): its
#           summary every OBS_S; its flight recorder, once frozen on a
#           trigger, saved next to the record as obs-<uptime>.txt (the
#           newest OBS_KEEP) and re-armed; one save every OBS_SAVE_S at most,
#           a recorder frozen sooner re-armed unsaved and counted
#
# The lines gather in RAM and go to TRACE_DIR every FLUSH_S, appended and
# synced, the file alone; at nice 19 and the idle I/O class, so the daemons
# never wait on the record. A reboot loses at most the last FLUSH_S. Two files
# of MAX_KB at most: trace.log, and trace.log.1 before it.
#
# Recording settings in /etc/avb/avb.env: AVB_TRACE_DIR,
# AVB_TRACE_FLUSH_S, AVB_TRACE_MAX_KB, AVB_TRACE_WAIT_MS, AVB_TRACE_PROBE_S,
# AVB_TRACE_OBS_S, AVB_TRACE_OBS_KEEP, AVB_TRACE_OBS_SAVE_S.
# For a host test: AVB_TRACE_PROC (procfs), AVB_TRACE_PIDS (pid files),
# AVB_TRACE_STATUS (flexptpd-status), AVB_TRACE_CYCLICTEST, AVB_TRACE_SYSLOG,
# AVB_TRACE_RUN (the RAM side), AVB_TRACE_OBS (milan-obs), MILAN_OBS_RUN.
#
# usage: avb-trace.sh {start|stop|restart|status|run}

ENV_FILE=${AVB_ENV:-/etc/avb/avb.env}
if [ -r "$ENV_FILE" ]; then . "$ENV_FILE"; fi

IF=${AVB_INTERFACE:-eth0}
DIR=${AVB_TRACE_DIR:-/var/lib/avb-trace}
FLUSH_S=${AVB_TRACE_FLUSH_S:-5}
MAX_KB=${AVB_TRACE_MAX_KB:-4096}
WAIT_MS=${AVB_TRACE_WAIT_MS:-20}
PROBE_S=${AVB_TRACE_PROBE_S:-10}
PROC=${AVB_TRACE_PROC:-/proc}
RUN=${AVB_TRACE_RUN:-/run/avb-trace}
STATUS=${AVB_TRACE_STATUS:-flexptpd-status}
CYCLICTEST=${AVB_TRACE_CYCLICTEST:-cyclictest}
SYSLOG=${AVB_TRACE_SYSLOG:-/var/log/messages}
GPTP_LOG=${AVB_GPTP_LOG:-/var/log/flexptpd.log}
PIDS=${AVB_TRACE_PIDS:-flexptpd=/run/avb/flexptpd.pid milan-ctrld=/run/avb/milan-ctrld.pid milan-mediad=/run/avb/milan-mediad.pid}
OBS=${AVB_TRACE_OBS:-milan-obs}
OBS_S=${AVB_TRACE_OBS_S:-60}
OBS_KEEP=${AVB_TRACE_OBS_KEEP:-10}
OBS_SAVE_S=${AVB_TRACE_OBS_SAVE_S:-60}
OBS_RUN=${MILAN_OBS_RUN:-/run/milan-obs}
PIDF=$RUN/avb-trace.pid
PENDING=$RUN/pending

# ---- the record --------------------------------------------------------------

say() { # kind text...
	# BusyBox 1.38 ash can spin in a builtin read after a trapped signal.
	# say also runs from the shutdown trap, so read uptime in a fresh process.
	up=$(cut -d " " -f 1 "$PROC/uptime")
	echo "$up $*" >> "$PENDING"
}

# The pending lines onto the microSD: appended, the file synced; then the
# older file dropped when this one is past MAX_KB
flush() {
	[ -s "$PENDING" ] || return 0
	say clock "$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
	mv "$PENDING" "$RUN/flushing"
	dd if="$RUN/flushing" of="$DIR/trace.log" oflag=append conv=notrunc,fsync 2>/dev/null ||
		{ cat "$RUN/flushing" >> "$DIR/trace.log"; sync; }
	rm -f "$RUN/flushing"
	if [ "$(wc -c < "$DIR/trace.log")" -gt $((MAX_KB * 1024)) ]; then
		mv "$DIR/trace.log" "$DIR/trace.log.1"
	fi
}

# ---- the daemons ---------------------------------------------------------------

# name=pid of each daemon running, from its pid file
daemons() {
	for d in $PIDS; do
		p=$(cat "${d#*=}" 2>/dev/null) || continue
		[ -n "$p" ] && [ -d "$PROC/$p" ] && echo "${d%%=*}=$p"
	done
}

# a daemon's pid as it changes
follow_pids() {
	now=$(daemons | tr '\n' ' ')
	[ "$now" = "$was_pids" ] && return 0
	for d in $PIDS; do
		n=${d%%=*}
		a=$(echo " $was_pids" | sed -n "s/.* $n=\([0-9]*\).*/\1/p")
		b=$(echo " $now" | sed -n "s/.* $n=\([0-9]*\).*/\1/p")
		[ "$a" = "$b" ] || say daemon "$n pid ${a:-none} -> ${b:-none}"
	done
	was_pids=$now
}

# A thread's field from its stat line, after the comm in parentheses: 1 is
# the state, 37 the CPU it last ran on, 38 rt_priority (proc(5)'s 3, 39, 40)
stat_field() { # stat-file n
	read -r line < "$1" 2>/dev/null || return 1
	echo "${line##*) }" | cut -d' ' -f"$2"
}

# One look at each daemon thread's state: a thread that enters D is said with
# where it waits, and again when it leaves, with about how long it was in it
waits_d() {
	for d in $was_pids; do
		n=${d%%=*}; p=${d#*=}
		for t in "$PROC/$p"/task/*; do
			tid=${t##*/}
			[ -r "$t/stat" ] || continue
			read -r line < "$t/stat" 2>/dev/null || continue
			comm=${line#*(}; comm=${comm%%)*}
			st=${line##*) }; st=${st%% *}
			eval "in_d=\${d_$tid:-0}"
			if [ "$st" = D ]; then
				if [ "$in_d" = 0 ]; then
					read -r wchan < "$t/wchan" 2>/dev/null || wchan=?
					say wait "$n tid $tid ($comm) in D, waiting in ${wchan:-?}"
				fi
				eval "d_$tid=$((in_d + 1))"
			elif [ "$in_d" != 0 ]; then
				say wait "$n tid $tid ($comm) out of D after about $((in_d * 1000 / LOOKS)) ms"
				eval "d_$tid=0"
			fi
		done
	done
}

# Each daemon thread's time runnable and not run in the last second
# (schedstat's second field, run_delay, in ns); each daemon's worst second
# of the minute, said at its end
waits_run() {
	for d in $was_pids; do
		n=${d%%=*}; p=${d#*=}
		key=$(echo "$n" | tr -c 'a-z0-9\n' '_')
		for t in "$PROC/$p"/task/*; do
			tid=${t##*/}
			read -r _ delay _ < "$t/schedstat" 2>/dev/null || continue
			eval "last=\${r_$tid:-}"
			eval "r_$tid=$delay"
			[ -n "$last" ] || continue
			ms=$(((delay - last) / 1000000))
			eval "worst=\${m_$key:-0}"
			[ "$ms" -gt "$worst" ] && eval "m_$key=$ms"
			if [ "$ms" -gt "$WAIT_MS" ]; then
				read -r line < "$t/stat" 2>/dev/null
				comm=${line#*(}; comm=${comm%%)*}
				say wait "$n tid $tid ($comm) runnable and not run for $ms ms of the last second"
			fi
		done
	done
	minute=$((minute + 1))
	if [ "$minute" -ge 60 ]; then
		line=
		for d in $PIDS; do
			key=$(echo "${d%%=*}" | tr -c 'a-z0-9\n' '_')
			eval "line=\"\$line ${d%%=*} \${m_$key:-none} ms\""
			eval "m_$key=0"
		done
		say wait "the minute's worst second runnable and not run:$line"
		minute=0
	fi
}

# ---- gPTP ----------------------------------------------------------------------

# flexptpd's port against the last second's: what changed, a second short of
# Syncs, a second with no update of the block
gptp() {
	if ! "$STATUS" "flexptpd.$IF" > "$RUN/gptp.now" 2>/dev/null; then
		[ "$gptp_gone" = 1 ] || say gptp "no status block flexptpd.$IF"
		gptp_gone=1
		return 0
	fi
	[ "$gptp_gone" = 1 ] && say gptp "status block flexptpd.$IF back"
	gptp_gone=0
	if [ -s "$RUN/gptp.was" ]; then
		awk '
			NR == FNR { was[$1] = $2; next }
			{ now[$1] = $2 }
			END {
				n = split("portState linkUp asCapable gmPresent locked gmIdentity gmPriority1 gmClockClass " \
					"stepsRemoved gmChanges steps syncTimeouts announceTimeouts pdelayLost txTimestampsLost " \
					"logSyncInterval", keys, " ")
				for (i = 1; i <= n; i++) {
					k = keys[i]
					if ((k in now) && was[k] != now[k]) {
						moved = moved " " k " " was[k] " -> " now[k] ";"
					}
				}
				if (moved != "") {
					print "gptp" moved
				}
				if (now["updates"] == was["updates"]) {
					print "gptp the block not updated in the last second"
				}
				# BusyBox awk in the image has no libm/exponent operator.
				want = 1
				for (j = 0; j > now["logSyncInterval"]; j--) want *= 2
				for (j = 0; j < now["logSyncInterval"]; j++) want /= 2
				got = now["syncRx"] - was["syncRx"]
				if (now["portState"] == "SLAVE" && was["portState"] == "SLAVE" && got < want / 2) {
					printf "gptp %d Syncs in the last second, %d asked (logSyncInterval %d)\n",
					       got, want, now["logSyncInterval"]
				}
			}' "$RUN/gptp.was" "$RUN/gptp.now" |
		while read -r kind text; do say "$kind" "$text"; done
	else
		say gptp "$(awk '{ v[$1] = $2 } END {
			n = split("portState gmIdentity locked steps", keys, " ")
			for (i = 1; i <= n; i++) printf "%s %s; ", keys[i], v[keys[i]]
		}' "$RUN/gptp.now")"
	fi
	mv "$RUN/gptp.now" "$RUN/gptp.was"
}

# ---- the logs ------------------------------------------------------------------

# A log's lines since the last call, from the boot's first on: its offset
# is kept in RAM, which a reboot clears and a restart of this keeps
tail_log() { # tag file
	off=0
	read -r off < "$RUN/offset.$1" 2>/dev/null
	size=$(wc -c < "$2" 2>/dev/null) || return 0
	[ "$size" -lt "$off" ] && off=0         # rotated
	[ "$size" -gt "$off" ] || return 0
	tail -c +$((off + 1)) "$2" | head -c $((size - off)) |
		while IFS= read -r l; do say log "$1 $l"; done
	echo "$size" > "$RUN/offset.$1"
}

# ---- the probes ----------------------------------------------------------------

# cyclictest at a daemon's priority on the CPU it last ran on, PROBE_S at a
# time, while the daemon runs
probe() { # name
	while :; do
		p=$(daemons | sed -n "s/^$1=//p")
		if [ -z "$p" ]; then
			sleep "$PROBE_S"
			continue
		fi
		cpu=$(stat_field "$PROC/$p/stat" 37)
		prio=$(stat_field "$PROC/$p/stat" 38)
		[ "${prio:-0}" -gt 0 ] || prio=1
		out=$("$CYCLICTEST" -q -m -p "$prio" -a "$cpu" -i 5000 -D "$PROBE_S" 2>&1)
		max=$(echo "$out" | sed -n 's/.*Avg: *\([0-9]*\) *Max: *\([0-9]*\).*/\1 \2/p' | tail -n 1)
		if [ -n "$max" ]; then
			say probe "$1's priority $prio on CPU $cpu: wake latency at most ${max#* } us, ${max% *} us on average," \
			    "over ${PROBE_S} s"
		else
			say probe "$1: no cyclictest result ($(echo "$out" | tail -n 1))"
			sleep "$PROBE_S"
		fi
	done
}

# ---- the outside observer --------------------------------------------------------

# At each flush, while milan-obs runs: its recorder, if a trigger froze it,
# kept as obs-<uptime>.txt and re-armed; its summary every OBS_S. A dump reads
# uncached memory on CPU 0, so a trigger storm (PAGE every few seconds) gets
# one save every OBS_SAVE_S; the recorders frozen in between are re-armed
# unsaved and counted, the count said with the next save or summary.
observer() {
	[ -e "$OBS_RUN/found" ] || return 0
	obs_save=$((obs_save + FLUSH_S))
	first=$("$OBS" summary 2>/dev/null | head -n 1)
	case "$first" in
	*state=frozen*)
		if [ "$obs_save" -lt "$OBS_SAVE_S" ]; then
			"$OBS" rearm
			obs_unsaved=$((obs_unsaved + 1))
		else
			up=$(cut -d " " -f 1 "$PROC/uptime")
			"$OBS" dump -w 1 > "$DIR/obs-$up.txt" 2>&1
			"$OBS" rearm
			say obs "$first; saved as obs-$up.txt, re-armed$(obs_unsaved_said)"
			obs_save=0 obs_unsaved=0
			# shellcheck disable=SC2012 # its own names, obs-<uptime>.txt; newest first
			ls -1t "$DIR"/obs-*.txt 2>/dev/null | tail -n +$((OBS_KEEP + 1)) | xargs -r rm -f
		fi
		;;
	esac
	obs_s=$((obs_s + FLUSH_S))
	[ "$obs_s" -ge "$OBS_S" ] || return 0
	obs_s=0
	"$OBS" summary 2>/dev/null > "$RUN/obs.summary"
	while read -r l; do say obs "$l"; done < "$RUN/obs.summary"
	[ "$obs_unsaved" -eq 0 ] && return 0
	say obs "$(obs_unsaved_said | cut -c 3-)"
	obs_unsaved=0
}

# "; N frozen recorder(s) re-armed unsaved (...)", or nothing
obs_unsaved_said() {
	[ "$obs_unsaved" -eq 0 ] && return 0
	printf '; %s frozen recorder(s) re-armed unsaved (one save per %s s)' \
		"$obs_unsaved" "$OBS_SAVE_S"
}

# ---- the service -----------------------------------------------------------------

run() {
	mkdir -p "$RUN" "$DIR" || exit 1
	rm -f "$RUN/gptp.was" "$RUN/gptp.now"
	read -r boot < "$PROC/sys/kernel/random/boot_id" 2>/dev/null || boot=?
	say start "avb-trace $$ on boot $boot, every ${FLUSH_S} s to $DIR"
	LOOKS=10
	sleep 0.1 2>/dev/null || LOOKS=1
	probes=
	for n in flexptpd milan-ctrld; do
		probe "$n" &
		probes="$probes $!"
	done
	trap 'finish; exit 0' TERM INT
	was_pids= minute=0 gptp_gone= second=0 obs_s=$OBS_S obs_save=$OBS_SAVE_S obs_unsaved=0
	while :; do
		follow_pids
		i=0
		while [ "$i" -lt "$LOOKS" ]; do
			waits_d
			if [ "$LOOKS" -gt 1 ]; then sleep 0.1; else sleep 1; fi
			i=$((i + 1))
		done
		waits_run
		gptp
		tail_log syslog "$SYSLOG"
		tail_log flexptpd "$GPTP_LOG"
		second=$((second + 1))
		if [ "$second" -ge "$FLUSH_S" ]; then
			observer
			flush
			second=0
		fi
	done
}

finish() {
	trap '' TERM INT
	kill $probes 2>/dev/null
	wait $probes 2>/dev/null
	say stop "avb-trace $$"
	flush
}

running() {
	[ -f "$PIDF" ] && kill -0 "$(cat "$PIDF")" 2>/dev/null
}

start() {
	if ! "${AVB_DIAG_BIN:-/usr/sbin/avb-diag}" enabled; then
		echo "avb-trace: diagnostics off"
		return 0
	fi
	if running; then
		echo "avb-trace: already running (pid $(cat "$PIDF"))"
		return 0
	fi
	mkdir -p "$RUN" "$DIR" || return 1
	# out of a login's cgroup, if start was typed in one (avb-cgroup.sh)
	[ -x /usr/sbin/avb-cgroup.sh ] && /usr/sbin/avb-cgroup.sh daemons $$
	io=
	command -v ionice > /dev/null && io="ionice -c 3"
	start-stop-daemon -S -b -m -p "$PIDF" -x /bin/sh -- -c "exec nice -n 19 $io /bin/sh $0 run"
	echo "avb-trace: recording to $DIR/trace.log"
}

stop() {
	running || return 0
	kill "$(cat "$PIDF")"
	i=0
	while running && [ "$i" -lt 20 ]; do sleep 0.1 2>/dev/null || sleep 1; i=$((i + 1)); done
	rm -f "$PIDF"
}

case "$1" in
start) start ;;
stop) stop ;;
restart) stop; start ;;
status)
	if running; then echo "avb-trace: running (pid $(cat "$PIDF")), $DIR"; else echo "avb-trace: not running"; fi
	tail -n 5 "$DIR/trace.log" 2>/dev/null
	;;
run) "${AVB_DIAG_BIN:-/usr/sbin/avb-diag}" enabled || exit 0; run ;;
*) echo "usage: $0 {start|stop|restart|status|run}" >&2; exit 1 ;;
esac
