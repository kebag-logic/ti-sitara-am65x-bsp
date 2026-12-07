#!/bin/sh
# Keep what users run on the board off the media plane's CPUs and memory.
# Usage: avb-cgroup.sh {setup|groups|exec GROUP CMD...|exec-required GROUP CMD...|daemons PID...|check|status}.
# Inputs: AVB_ENV profile, procfs and the cgroup2 file system. Root is
# required for changes. Output: the moves made, check verdicts.

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# Every ssh and serial console login, and whatever is started from one, runs
# in the "sessions" cgroup: on AVB_SESSION_CPUS (CPU 0) alone, at
# AVB_SESSION_CPU_WEIGHT against the system's 100, within
# AVB_SESSION_MEMORY_PCT of the RAM and AVB_SESSION_PIDS_MAX tasks, its I/O in
# the idle class. The other daemons (syslogd, udevd, crond, the watchdog
# feeder ...) run in "system" on CPU 0. The Milan daemons (milan-ctrld,
# milan-mediad, flexptpd) stay in the root cgroup, where their threads take
# CPUs 1-3 (avb.env, CPU placement). Bulk work started on purpose (load,
# stress, iperf: avb-management.sh exec) runs in "bulk", on every CPU at
# AVB_BULK_CPU_WEIGHT: logins and bulk are both best effort, and a login on
# CPU 0 weighs ten times a bulk worker there.
#
# isolcpus already starts every task on CPU 0, but any task could still ask
# for CPUs 1-3 (taskset, sched_setaffinity), and nothing bounded a login's
# memory, tasks or CPU share. In a cpuset of CPU 0 such a request fails; a
# runaway session meets its own memory limit, not the global OOM killer.
# Root can always leave (exec / below); the confinement keeps accidents off
# the audio, not intent.
#
# setup (S51cgroups, after sshd and before S95avb)
#   cgroup2 on /sys/fs/cgroup, the cpuset, cpu, memory and pids controllers
#   for its children, the three groups; sshd's listener into sessions, so each
#   login it forks starts there; every other process of the root cgroup into
#   system, but init, this script's own parents and any process with a
#   real-time thread or named in AVB_CGROUP_KEEP. A process of a login goes to
#   sessions. Run again, it moves only what is new.
#
# groups
#   setup's groups, controllers, CPUs, weights and limits alone, no process
#   moved (avb-management.sh setup). Exit 1 with AVB_CGROUPS other than yes:
#   no group is made.
#
# exec GROUP CMD...
#   CMD in GROUP: sessions, system, bulk, or / for the root cgroup. inittab starts
#   the serial console's getty so. CMD runs even if the move fails: a
#   console is never shut by it.
#
# exec-required GROUP CMD...
#   For service launchers: require placement when confinement is enabled.
#
# daemons PID...
#   Each PID into the root cgroup, its CPUs and its I/O class as they were
#   before a login set them: S95avb, avb-gptp.sh and milan-bridge.sh do it
#   before they start a daemon, so a restart typed in an ssh login does not
#   start the bridge in sessions, on CPU 0 alone. Exit 1 when a PID stays in
#   sessions or system.
#
# check
#   Whether logins land in sessions: sessions on AVB_SESSION_CPUS with its
#   limits, bulk at AVB_BULK_CPU_WEIGHT on every CPU the root has (its
#   cpuset.cpus.effective the root's), sshd's listener in it, and every
#   process of a login (under the listener, or in a session led by getty,
#   login or a shell) in it on those CPUs, but one a login put in bulk on
#   purpose (avb-management.sh exec), which may run on bulk's CPUs or some of
#   them (a load pins one worker to each CPU), as long as those workers
#   together are not held to the sessions' CPUs (a load that kept its login's
#   CPU 0); the processes named in AVB_CGROUP_KEEP in the root cgroup. Exit 0
#   = it holds, 1 = it does not.
#
# status
#   Each group's CPUs, limits, memory and tasks, and who is in the root.

ENV_FILE=${AVB_ENV:-/etc/avb/avb.env}
if [ -r "$ENV_FILE" ]; then . "$ENV_FILE"; fi

# the cgroup2 mount, procfs, sshd's pid file, mount and ionice (tests run on
# trees of their own); SELF is this script's process
CG=${AVB_CGROUPFS:-/sys/fs/cgroup}
PROC=${AVB_PROC:-/proc}
SSHD_PIDFILE=${AVB_SSHD_PIDFILE:-/var/run/sshd.pid}
MOUNT=${AVB_MOUNT:-mount}
IONICE=${AVB_IONICE:-ionice}
TASKSET=${AVB_TASKSET:-taskset}
SELF=${AVB_SELF:-$$}

ENABLED=${AVB_CGROUPS:-yes}
SESSION_CPUS=${AVB_SESSION_CPUS:-0}
SESSION_WEIGHT=${AVB_SESSION_CPU_WEIGHT:-100}
SESSION_MEM_PCT=${AVB_SESSION_MEMORY_PCT:-50}
SESSION_PIDS=${AVB_SESSION_PIDS_MAX:-1024}
SYSTEM_CPUS=${AVB_SYSTEM_CPUS:-0}
BULK_WEIGHT=${AVB_BULK_CPU_WEIGHT:-10}
# never moved out of the root cgroup, by comm (shell patterns)
KEEP=${AVB_CGROUP_KEEP:-'milan-* flexptpd'}
# a login's session leader, by comm
LOGIN_RE='^(getty|login|sh|ash|bash|dash|zsh)$'

dir_of() { # <group>
	if [ "$1" = / ]; then echo "$CG"; else echo "$CG/$1"; fi
}

mounted() {
	awk -v d="$CG" '$2 == d && $3 == "cgroup2" { f = 1 } END { exit !f }' "$PROC/mounts" 2>/dev/null
}

# These read /proc with the shell's own read: setup looks at every process,
# about 350 at boot, and a sed or cat for each costs about 5 ms on CPU 0.
group_of() { # <pid>: its cgroup, "/" for the root
	{ while IFS= read -r l || [ -n "$l" ]; do
		case "$l" in 0::*) echo "${l#0::}" ;; esac
	done < "$PROC/$1/cgroup"; } 2>/dev/null
}

ppid_of() { # <pid>
	{ while read -r k v; do
		[ "$k" = PPid: ] && { echo "$v"; return 0; }
	done < "$PROC/$1/status"; } 2>/dev/null
}

cpus_of() { # <pid>
	sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' "$PROC/$1/status" 2>/dev/null
}

cpu_list() { # <CPU list, e.g. 0-2,5>: its CPUs, one a line
	echo "$1" | tr ',' '\n' | while IFS=- read -r a b; do
		case "$a${b:-}" in '' | *[!0-9]*) continue ;; esac
		i=$a
		while [ "$i" -le "${b:-$a}" ]; do echo "$i"; i=$((i + 1)); done
	done
}

within() { # <CPU list> <CPU list>: the first names a CPU and every one is in the second
	set -- "$(cpu_list "$1")" "$(cpu_list "$2")"
	[ -n "$1" ] || return 1
	for i in $1; do
		echo "$2" | grep -qx "$i" || return 1
	done
}

comm_of() { # <pid>
	cat "$PROC/$1/comm" 2>/dev/null
}

kept() { # <comm>
	set -f
	for k in $KEEP; do
		# shellcheck disable=SC2254
		case "$1" in $k) set +f; return 0 ;; esac
	done
	set +f
	return 1
}

# "<pid> <ppid> <session> <group> <comm>" for every process but the kernel's
# threads (kthreadd, 2, and its children)
procs() {
	for d in "$PROC"/[0-9]*; do
		st=
		{ IFS= read -r st < "$d/stat"; } 2>/dev/null
		[ -n "$st" ] || continue
		p=${d#"$PROC"/}
		c=${st#*(}
		c=${c%)*}
		# the fields after the comm, which may hold a space: state, ppid,
		# pgrp, session
		# shellcheck disable=SC2086
		set -- ${st##*) }
		if [ "$p" = 2 ] || [ "$2" = 2 ]; then continue; fi
		g=$(group_of "$p")
		echo "$p $2 $4 ${g:-?} $c"
	done
}

# procs, each line marked "login" or "-": a process of a login is under sshd's
# listener ($1), or in a session whose leader is getty, login or a shell
mark_logins() { # <sshd pid>
	awk -v sshd="$1" -v re="$LOGIN_RE" '
		{
			pp[$1] = $2; sid[$1] = $3; c = $0
			sub(/^[^ ]+ [^ ]+ [^ ]+ [^ ]+ /, "", c); comm[$1] = c
			line[n] = $0; pid[n++] = $1
		}
		END {
			for (i = 0; i < n; i++) {
				p = pid[i]; login = 0
				if (p != sshd && comm[sid[p]] ~ re) login = 1
				d = 0
				for (q = pp[p]; q != "" && q > 1 && d < 64; q = pp[q]) {
					if (q == sshd) login = 1
					d++
				}
				print (login ? "login " : "- ") line[i]
			}
		}'
}

realtime() { # <pid>: has a SCHED_FIFO, SCHED_RR or SCHED_DEADLINE thread
	for s in "$PROC/$1"/task/*/stat; do
		[ -r "$s" ] || continue
		# field 41, the policy, counted past the comm
		st=
		{ IFS= read -r st < "$s"; } 2>/dev/null
		set -f
		# shellcheck disable=SC2086 # the fields are meant to split
		set -- ${st##*) }
		set +f
		pol=${39:-}
		case "$pol" in 1 | 2 | 6) return 0 ;; esac
	done
	return 1
}

ancestor() { # <pid>: SELF or one of its parents
	q=$SELF
	d=0
	while [ -n "$q" ] && [ "$q" -gt 0 ] 2>/dev/null && [ "$d" -lt 64 ]; do
		[ "$q" = "$1" ] && return 0
		q=$(ppid_of "$q")
		d=$((d + 1))
	done
	return 1
}

move() { # <group> <pid>
	echo "$2" >> "$(dir_of "$1")/cgroup.procs" 2>/dev/null
}

sshd_pid() {
	p=$(cat "$SSHD_PIDFILE" 2>/dev/null)
	[ -n "$p" ] && [ -d "$PROC/$p" ] && echo "$p"
}

mkgroup() { # <group> <cpus>
	d=$(dir_of "$1")
	mkdir -p "$d" || return 1
	echo "$2" > "$d/cpuset.cpus" || { echo "avb-cgroup: $1 refuses CPUs $2" >&2; return 1; }
}

groups() {
	if ! mounted; then
		mkdir -p "$CG"
		$MOUNT -t cgroup2 -o nsdelegate cgroup2 "$CG" || { echo "avb-cgroup: no cgroup2 on $CG" >&2; return 1; }
	fi
	rc=0
	for c in cpuset cpu memory pids; do
		if ! grep -qw "$c" "$CG/cgroup.subtree_control" 2>/dev/null; then
			echo "+$c" >> "$CG/cgroup.subtree_control" ||
				{ echo "avb-cgroup: no $c controller" >&2; rc=1; }
		fi
	done
	mkgroup system "$SYSTEM_CPUS" || rc=1
	mkgroup sessions "$SESSION_CPUS" || rc=1
	s=$CG/sessions
	echo "$SESSION_WEIGHT" > "$s/cpu.weight" || rc=1
	mem=$(awk -v p="$SESSION_MEM_PCT" '/^MemTotal:/ { printf "%d", $2 * 1024 / 100 * p }' "$PROC/meminfo")
	echo "${mem:-max}" > "$s/memory.max" || rc=1
	echo "$SESSION_PIDS" > "$s/pids.max" || rc=1
	# bulk on every CPU the root has
	bulk_cpus=$(cat "$CG/cpuset.cpus.effective" 2>/dev/null)
	if mkgroup bulk "$bulk_cpus"; then
		echo "$BULK_WEIGHT" > "$CG/bulk/cpu.weight" || rc=1
	else
		rc=1
	fi
	echo "avb-cgroup: sessions on CPU $SESSION_CPUS, cpu.weight $SESSION_WEIGHT, memory.max ${mem:-max}," \
	     "pids.max $SESSION_PIDS, idle I/O; system on CPU $SYSTEM_CPUS; bulk on CPU $bulk_cpus, cpu.weight $BULK_WEIGHT"
	return $rc
}

setup() {
	if [ "$ENABLED" != yes ]; then
		echo "avb-cgroup: AVB_CGROUPS=$ENABLED, logins not confined"
		return 0
	fi
	groups || return 1

	# A snapshot can include its own pipeline or a boot helper that has
	# exited by the time cgroup.procs is written. Fail only for live PIDs.
	sshd=$(sshd_pid)
	nsys=0
	nses=0
	while read -r kind p _ _ g c; do
		[ "$g" = / ] || continue
		[ "$p" = 1 ] && continue
		ancestor "$p" && continue
		if kept "$c" || realtime "$p"; then
			echo "avb-cgroup: $p $c stays in the root cgroup"
			continue
		fi
		if [ "$p" = "$sshd" ] || [ "$kind" = login ]; then
			if move sessions "$p"; then
				$IONICE -c 3 -p "$p" 2>/dev/null
				nses=$((nses + 1))
			else
				[ -d "$PROC/$p" ] || continue
				echo "avb-cgroup: $p $c refuses sessions" >&2
				rc=1
			fi
		elif move system "$p"; then
			nsys=$((nsys + 1))
		else
			[ -d "$PROC/$p" ] || continue
			echo "avb-cgroup: $p $c refuses system" >&2
			rc=1
		fi
	done <<-EOF
	$(procs | mark_logins "$sshd")
	EOF
	echo "avb-cgroup: $nses processes into sessions (sshd's listener: ${sshd:-none yet}), $nsys into system"
	return $rc
}

# exec GROUP CMD...: never fails to run CMD
run_in() {
	mode=$1
	shift
	g=$1
	shift
	if [ "$ENABLED" = yes ]; then
		if [ "$mode" = exec-required ]; then
			move "$g" "$SELF" && [ "$(group_of "$SELF")" = "/${g#/}" ] ||
				{ echo "avb-cgroup: cannot launch $* in $g" >&2; return 1; }
		elif [ -d "$(dir_of "$g")" ]; then
			move "$g" "$SELF" || echo "avb-cgroup: $SELF stays in $(group_of "$SELF")" >&2
		else
			exec "$@"
		fi
		[ "$g" = sessions ] && $IONICE -c 3 -p "$SELF" 2>/dev/null
	fi
	exec "$@"
}

daemons() {
	{ [ "$ENABLED" = yes ] && mounted; } || return 0
	rc=0
	for p; do
		g=$(group_of "$p")
		case "$g" in
		/ | "") continue ;;
		esac
		cpus=$(cpus_of "$p")
		if move / "$p"; then
			# the root cgroup allows every CPU: back to those it had, and
			# off a login's idle I/O class
			[ -n "$cpus" ] && $TASKSET -pc "$cpus" "$p" > /dev/null
			$IONICE -c 0 -p "$p" 2>/dev/null
			echo "avb-cgroup: $p out of $g into the root cgroup, on CPU $cpus"
		else
			echo "avb-cgroup: $p ($(comm_of "$p")) stays in $g; what it starts would run there" >&2
			rc=1
		fi
	done
	return $rc
}

check() {
	fails=0
	ok() { echo "  ok    $*"; }
	bad() { echo "  FAIL  $*"; fails=$((fails + 1)); }
	if [ "$ENABLED" != yes ]; then
		bad "AVB_CGROUPS=$ENABLED: logins are not confined"
		return 1
	fi
	mounted || { bad "no cgroup2 on $CG"; return 1; }
	s=$CG/sessions
	for c in cpuset cpu memory pids; do
		grep -qw "$c" "$CG/cgroup.subtree_control" 2>/dev/null || bad "the $c controller is off for the root's children"
	done
	eff=$(cat "$s/cpuset.cpus.effective" 2>/dev/null)
	if [ "$eff" = "$SESSION_CPUS" ]; then
		ok "sessions on CPU $eff"
	else
		bad "sessions on CPU '${eff:-none}', not $SESSION_CPUS"
	fi
	w=$(cat "$s/cpu.weight" 2>/dev/null)
	m=$(cat "$s/memory.max" 2>/dev/null)
	n=$(cat "$s/pids.max" 2>/dev/null)
	if [ "$w" = "$SESSION_WEIGHT" ] && [ -n "$m" ] && [ "$m" != max ] && [ -n "$n" ] && [ "$n" != max ]; then
		ok "sessions at cpu.weight $w, memory.max $m, pids.max $n"
	else
		bad "sessions' limits: cpu.weight '${w}', memory.max '${m}', pids.max '${n}'"
	fi
	bw=$(cat "$CG/bulk/cpu.weight" 2>/dev/null)
	bulk_cpus=$(cat "$CG/bulk/cpuset.cpus.effective" 2>/dev/null)
	root_cpus=$(cat "$CG/cpuset.cpus.effective" 2>/dev/null)
	if [ "$bw" != "$BULK_WEIGHT" ]; then
		bad "bulk at cpu.weight '${bw:-no bulk group}', not $BULK_WEIGHT"
	elif [ -z "$bulk_cpus" ] || [ "$bulk_cpus" != "$root_cpus" ]; then
		bad "bulk on CPU '${bulk_cpus:-none}', not every CPU the root has ('${root_cpus:-none}')"
	else
		ok "bulk at cpu.weight $bw, on CPU $bulk_cpus (every CPU the root has)"
	fi
	sshd=$(sshd_pid)
	if [ -z "$sshd" ]; then
		bad "no sshd listener ($SSHD_PIDFILE)"
	elif [ "$(group_of "$sshd")" = /sessions ]; then
		ok "sshd's listener ($sshd) in sessions: every ssh login starts there"
	else
		bad "sshd's listener ($sshd) in $(group_of "$sshd"), not sessions"
	fi
	logins=0
	strays=0
	kept_ok=0
	workers=0
	worker_cpus=
	while read -r kind p _ _ g c; do
		if [ "$kind" = login ]; then
			cpus=$(cpus_of "$p")
			# listed, then gone before its CPUs were read: it exited (from a
			# login, this check's own pipeline always has)
			[ -n "$cpus" ] || [ -r "$PROC/$p/status" ] || continue
			logins=$((logins + 1))
			if [ "$g" = /bulk ]; then
				# put there on purpose (avb-management.sh exec): bulk's CPUs,
				# or some of them (a load's worker pinned to one CPU)
				workers=$((workers + 1))
				worker_cpus=$worker_cpus${worker_cpus:+,}$cpus
				if ! within "$cpus" "$bulk_cpus"; then
					bad "$p $c, a login's bulk worker, may run on CPU $cpus, not within bulk's $bulk_cpus"
					strays=$((strays + 1))
				fi
			elif [ "$g" != /sessions ]; then
				bad "$p $c, a login's, in $g"
				strays=$((strays + 1))
			elif [ "$cpus" != "$SESSION_CPUS" ]; then
				bad "$p $c, a login's, may run on CPU $cpus"
				strays=$((strays + 1))
			fi
		fi
		if kept "$c"; then
			if [ "$g" = / ]; then
				kept_ok=$((kept_ok + 1))
			else
				bad "$p $c in $g, not the root cgroup: its threads cannot take CPUs 1-3"
			fi
		fi
	done <<-EOF
	$(procs | mark_logins "$sshd")
	EOF
	# together, the bulk workers must reach past the sessions' CPUs: one held
	# there kept its login's CPU 0, a load bulk was made to take off CPU 0
	if [ "$workers" -gt 0 ] && within "$worker_cpus" "$SESSION_CPUS" && ! within "$bulk_cpus" "$SESSION_CPUS"; then
		bad "the logins' $workers bulk workers may run on CPU $SESSION_CPUS alone, the sessions' (CPU $worker_cpus), not across bulk's $bulk_cpus"
		strays=$((strays + 1))
	fi
	[ "$strays" -eq 0 ] && ok "$logins processes of logins, all in sessions on CPU $SESSION_CPUS but $workers bulk workers on CPU ${bulk_cpus:-none}"
	echo "  info  this shell: $(group_of "$SELF"), CPU $(cpus_of "$SELF"); $kept_ok Milan daemons in the root cgroup"
	[ "$fails" -eq 0 ]
}

status() {
	mounted || { echo "avb-cgroup: no cgroup2 on $CG"; return 0; }
	echo "controllers for the root's children: $(cat "$CG/cgroup.subtree_control")"
	for g in system sessions bulk; do
		d=$CG/$g
		[ -d "$d" ] || { echo "$g: none"; continue; }
		echo "$g: CPU $(cat "$d/cpuset.cpus.effective"), cpu.weight $(cat "$d/cpu.weight")," \
		     "memory $(cat "$d/memory.current")/$(cat "$d/memory.max"), tasks $(cat "$d/pids.current")/$(cat "$d/pids.max")," \
		     "$(wc -l < "$d/cgroup.procs") processes"
	done
	echo "root cgroup:"
	procs | while read -r p _ _ g c; do
		[ "$g" = / ] && echo "  $p $c CPU $(cpus_of "$p")"
	done
}

case "${1:-status}" in
setup) setup ;;
groups)
	if [ "$ENABLED" = yes ]; then groups; else echo "avb-cgroup: AVB_CGROUPS=$ENABLED, no groups made" >&2; exit 1; fi
	;;
exec|exec-required)
	[ $# -ge 3 ] || { echo "usage: $0 exec GROUP CMD..." >&2; exit 2; }
	run_in "$@"
	;;
daemons)
	shift
	daemons "$@"
	;;
check) check ;;
status) status ;;
*)
	echo "usage: $0 {setup|groups|exec GROUP CMD...|exec-required GROUP CMD...|daemons PID...|check|status}" >&2
	exit 2
	;;
esac
