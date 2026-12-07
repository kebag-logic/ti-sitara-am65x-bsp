#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Host test of the login confinement (avb-cgroup.sh), on a procfs and a
# cgroup2 tree of its own, with mount, ionice and taskset that only record:
#
#   - setup makes "sessions" on CPU 0 (cpu.weight 100, half the RAM, 1024
#     tasks), "system" on CPU 0 and "bulk" on every CPU at cpu.weight 10;
#     moves sshd's listener and every process of
#     a login (under the listener, or led by getty, login or a shell) into
#     sessions, the other daemons into system; leaves init, the kernel's
#     threads, its own parents, the real-time processes and the Milan daemons
#     in the root cgroup; AVB_CGROUPS=no does nothing;
#   - exec runs its command in the group, and runs it even with no group;
#   - daemons takes a login's shell back to the root cgroup with the CPUs it
#     had and the I/O class of no login, and fails when it cannot;
#   - check passes a confined board, a login's process that exits while it
#     runs not counted, and an ssh login's load worker in bulk on bulk's
#     CPUs (avb-management.sh exec) accepted, a load's four workers pinned one
#     to each CPU and an unrestricted server beside them accepted, and fails
#     one where a login, sshd's listener or a Milan daemon is out of place, a
#     bulk worker beyond bulk's CPUs, bulk workers all held to the sessions'
#     CPU 0, sessions or bulk has another weight, or bulk is not on
#     every CPU the root has (restricted, or no effective list);
#   - groups with AVB_CGROUPS=no makes nothing and says so, exit 1;
#   - post-build.sh starts the serial console's getty in sessions, once;
#   - S95avb, avb-gptp.sh, the control relay and milan-bridge.sh leave a
#     login's cgroup before they start anything.
#
# usage: test-cgroups.sh [BSP root]
# Exit 0 = pass, 1 = fail.

set -u

HERE=$(cd "$(dirname "$0")" && pwd)
BSP=${1:-$(cd "$HERE/../.." && pwd)}
OVL=$BSP/br2-external/board/bb-pocketbeagle2/rootfs-overlay
CGS=$OVL/usr/sbin/avb-cgroup.sh
T=$(mktemp -d) && [ -n "$T" ] && [ -d "$T" ] || { echo "$0: no temporary directory (mktemp): not run" >&2; exit 1; }
trap 'chmod -R u+w "$T" 2>/dev/null; rm -rf "$T"' EXIT INT TERM
FAILS=0

ok()  { echo "  ok    $*"; }
bad() { echo "  FAIL  $*"; FAILS=$((FAILS + 1)); }

if [ ! -f "$CGS" ]; then
	bad "no avb-cgroup.sh in the overlay: logins are not confined"
	exit 1
fi

# a stat line: <pid> <comm> <ppid> <session> <policy>, the policy as field 41
stat_line() {
	f="S $3 $4 $4"
	i=7
	while [ "$i" -le 40 ]; do f="$f 0"; i=$((i + 1)); done
	f="$f $5"
	i=42
	while [ "$i" -le 52 ]; do f="$f 0"; i=$((i + 1)); done
	echo "$1 ($2) $f"
}

# a process: <pid> <comm> <ppid> <session> <cgroup> <cpus> [<tid>:<policy> ...]
# (no threads given: one, SCHED_OTHER)
mkp() {
	p=$1 c=$2 pp=$3 sid=$4 g=$5 cpus=$6
	shift 6
	d=$T/proc/$p
	mkdir -p "$d/task"
	echo "$c" > "$d/comm"
	echo "0::$g" > "$d/cgroup"
	printf 'Name:\t%s\nPPid:\t%s\nCpus_allowed_list:\t%s\n' "$c" "$pp" "$cpus" > "$d/status"
	[ $# -gt 0 ] || set -- "$p:0"
	stat_line "$p" "$c" "$pp" "$sid" 0 > "$d/stat"
	for t; do
		mkdir -p "$d/task/${t%%:*}"
		stat_line "${t%%:*}" "$c" "$pp" "$sid" "${t#*:}" > "$d/task/${t%%:*}/stat"
	done
}

# the board as S51cgroups finds it at boot, every process in the root cgroup,
# or, "confined", as setup leaves it; [mounted: 1]
board() { # <boot|confined> [mounted]
	rm -rf "$T/proc" "$T/cg"
	mkdir -p "$T/proc" "$T/cg"
	: > "$T/cg/cgroup.procs"
	: > "$T/cg/cgroup.subtree_control"
	[ "${2:-1}" = 1 ] && echo "cgroup2 $T/cg cgroup2 rw,nosuid,nodev,noexec,relatime,nsdelegate 0 0" > "$T/proc/mounts"
	[ "${2:-1}" = 1 ] || : > "$T/proc/mounts"
	echo "MemTotal:         491520 kB" > "$T/proc/meminfo"
	echo 0-3 > "$T/cg/cpuset.cpus.effective"
	if [ "$1" = confined ]; then
		S=/sessions Y=/system
		mkdir -p "$T/cg/sessions" "$T/cg/system" "$T/cg/bulk"
		echo "+cpuset +cpu +memory +pids" > "$T/cg/cgroup.subtree_control"
		echo 0 > "$T/cg/sessions/cpuset.cpus.effective"
		echo 0-3 > "$T/cg/bulk/cpuset.cpus.effective"
		echo 10 > "$T/cg/bulk/cpu.weight"
		echo 100 > "$T/cg/sessions/cpu.weight"
		echo 251658240 > "$T/cg/sessions/memory.max"
		echo 1024 > "$T/cg/sessions/pids.max"
	else
		S=/ Y=/
	fi
	mkp 1 init 0 1 / 0
	mkp 2 kthreadd 0 0 / 0-3
	mkp 15 irq/473-mmc1 2 0 / 0 15:1
	mkp 100 syslogd 1 100 "$Y" 0
	mkp 120 sshd 1 120 "$S" 0
	echo 120 > "$T/sshd.pid"
	mkp 130 watchdog 1 130 "$Y" 0
	mkp 200 milan-ctrld 1 200 / 0 200:1 201:0
	mkp 210 milan-mediad 1 210 / 0 210:0 211:1 212:1 213:1
	mkp 220 flexptpd 1 220 / 0 220:1
	# rcS running S51cgroups running avb-cgroup.sh (SELF), only at boot
	if [ "$1" = boot ]; then
		mkp 300 rcS 1 300 / 0
		mkp 301 S51cgroups 300 300 / 0
		mkp 302 avb-cgroup.sh 301 300 / 0
		# S04watchdog's deadline subshell, in rcS's session
		mkp 700 S04watchdog 1 300 / 0
	else
		mkp 700 S04watchdog 1 300 "$Y" 0
	fi
	# an ssh login (sshd-session, its shell) and the serial console's getty and
	# a shell that login became
	mkp 400 sshd-session 120 400 "$S" 0
	mkp 401 sh 400 401 "$S" 0
	mkp 500 getty 1 500 "$S" 0
	mkp 600 sh 1 600 "$S" 0
	: > "$T/ops.log"
}
for tool in mount ionice taskset; do
	printf '#!/bin/sh\necho "%s $*" >> "%s/ops.log"\n' "$tool" "$T" > "$T/$tool"
	chmod +x "$T/$tool"
done
: > "$T/avb.env"
echo AVB_CGROUPS=no > "$T/avb-no.env"

run() { # <env file> <args...>: its exit code, its output in $T/out
	e=$1
	shift
	AVB_ENV="$e" AVB_CGROUPFS="$T/cg" AVB_PROC="$T/proc" AVB_SSHD_PIDFILE="$T/sshd.pid" \
		AVB_MOUNT="$T/mount" AVB_IONICE="$T/ionice" AVB_TASKSET="$T/taskset" AVB_SELF=302 \
		sh "$CGS" "$@" > "$T/out" 2>&1
}
procs_of() { # <group dir>: its cgroup.procs, sorted, on one line
	sort -n "$1/cgroup.procs" 2>/dev/null | tr '\n' ' ' | sed 's/ $//'
}
say() { tr '\n' ' ' < "$T/out"; }

# --- setup at boot ---
board boot 0
if run "$T/avb.env" setup; then
	ok "setup: exit 0"
else
	bad "setup: exit $?: $(say)"
fi
grep -q "^mount -t cgroup2 .* $T/cg\$" "$T/ops.log" && ok "setup: cgroup2 mounted where it was not" ||
	bad "setup: no cgroup2 mount: $(tr '\n' ';' < "$T/ops.log")"
sc=$(tr '\n' ' ' < "$T/cg/cgroup.subtree_control")
case "$sc" in
*+cpuset*+cpu\ *+memory*+pids*) ok "setup: cpuset, cpu, memory and pids for the root's children" ;;
*) bad "setup: subtree_control '$sc'" ;;
esac
v="$(cat "$T/cg/sessions/cpuset.cpus" 2>/dev/null) $(cat "$T/cg/sessions/cpu.weight" 2>/dev/null)"
v="$v $(cat "$T/cg/sessions/memory.max" 2>/dev/null) $(cat "$T/cg/sessions/pids.max" 2>/dev/null)"
v="$v $(cat "$T/cg/system/cpuset.cpus" 2>/dev/null)"
v="$v $(cat "$T/cg/bulk/cpuset.cpus" 2>/dev/null) $(cat "$T/cg/bulk/cpu.weight" 2>/dev/null)"
[ "$v" = "0 100 251658240 1024 0 0-3 10" ] &&
	ok "setup: sessions on CPU 0, weight 100, half of 480 MiB, 1024 tasks; system on CPU 0; bulk on CPUs 0-3, weight 10" ||
	bad "setup: sessions cpus/weight/memory/pids, system cpus, bulk cpus/weight: '$v'"
s=$(procs_of "$T/cg/sessions")
[ "$s" = "120 400 401 500 600" ] && ok "setup: sshd's listener, the ssh login, getty and a console shell into sessions" ||
	bad "setup: sessions holds '$s', not '120 400 401 500 600'"
y=$(procs_of "$T/cg/system")
[ "$y" = "100 130 700" ] && ok "setup: syslogd, the watchdog feeder and a boot script's child into system" ||
	bad "setup: system holds '$y', not '100 130 700'"
r=$(procs_of "$T/cg")
[ -z "$r" ] && ok "setup: init, kernel threads, its parents and the Milan daemons left in the root cgroup" ||
	bad "setup: wrote '$r' to the root cgroup"
n=$(grep -c '^ionice -c 3 -p ' "$T/ops.log")
[ "$n" = 5 ] && ok "setup: idle I/O class for the five session processes" || bad "setup: $n ionice -c 3 calls"
grep -q "200 milan-ctrld stays" "$T/out" && grep -q "210 milan-mediad stays" "$T/out" &&
	grep -q "220 flexptpd stays" "$T/out" && ok "setup: says which daemons stay" || bad "setup: output $(say)"

# The sweep's pipeline can list its own transient children. Synchronize at
# the end of enumeration, then model cgroup.procs rejecting their stale PIDs.
board confined
mkp 701 awk 1 1 / 0
mkp 702 sh 120 400 / 0
mkdir -p "$T/snapshot" "$T/cg/system/cgroup.procs" "$T/cg/sessions/cgroup.procs"
real_awk=$(command -v awk)
cat > "$T/snapshot/awk" <<EOF
#!/bin/sh
"$real_awk" "\$@" || exit 1
case "\$2" in sshd=*) rm -r "\$AVB_PROC/701" "\$AVB_PROC/702" ;; esac
EOF
chmod +x "$T/snapshot/awk"
if PATH="$T/snapshot:$PATH" run "$T/avb.env" setup &&
   [ ! -e "$T/proc/701" ] && [ ! -e "$T/proc/702" ]; then
	ok "setup: processes that exit after the snapshot need no placement"
else
	bad "setup: exited processes failed placement: $(say)"
fi
for grp in system sessions; do
	case "$grp" in system) parent=1 ;; sessions) parent=120 ;; esac
	mkp 701 worker "$parent" 1 / 0
	if run "$T/avb.env" setup || ! grep -q "701 worker refuses $grp" "$T/out"; then
		bad "setup: refused move of a live $grp process must fail: $(say)"
	else
		ok "setup: refused move of a live $grp process fails"
	fi
done

# --- setup with the switch off ---
board boot 0
if run "$T/avb-no.env" setup && [ ! -e "$T/cg/sessions" ] && [ ! -s "$T/ops.log" ]; then
	ok "AVB_CGROUPS=no: nothing mounted, made or moved"
else
	bad "AVB_CGROUPS=no: exit $?, ops $(tr '\n' ';' < "$T/ops.log")"
fi

# --- exec ---
board confined
if run "$T/avb.env" exec sessions sh -c 'echo ran' && grep -qx ran "$T/out" &&
	[ "$(procs_of "$T/cg/sessions")" = 302 ] && grep -qx 'ionice -c 3 -p 302' "$T/ops.log"; then
	ok "exec sessions: the command runs in sessions, idle I/O"
else
	bad "exec sessions: $(say) procs '$(procs_of "$T/cg/sessions")' ops $(tr '\n' ';' < "$T/ops.log")"
fi
# exec-required is used by sshd. Even a successful cgroup.procs write
# needs a matching procfs readback before the listener can fork.
mkp 302 avb-cgroup.sh 1 302 /sessions 0
if run "$T/avb.env" exec-required sessions sh -c 'echo ran' && grep -qx ran "$T/out"; then
	ok "placed service runs in sessions"
else
	bad "service placement: $(say)"
fi
echo '0::/' > "$T/proc/302/cgroup"
if run "$T/avb.env" exec-required sessions sh -c 'echo ran' || grep -qx ran "$T/out"; then
	bad "service escaped sessions"
else
	ok "service inhibited on refused placement"
fi
rm -rf "$T/cg/sessions"
if run "$T/avb.env" exec sessions sh -c 'echo ran' && grep -qx ran "$T/out"; then
	ok "exec sessions with no such group: the command still runs"
else
	bad "exec sessions with no such group: $(say)"
fi

# --- daemons ---
board confined
mkp 900 S95avb 401 401 /sessions 0
if run "$T/avb.env" daemons 900 200 && [ "$(procs_of "$T/cg")" = 900 ] &&
	grep -qx 'taskset -pc 0 900' "$T/ops.log" && grep -qx 'ionice -c 0 -p 900' "$T/ops.log" &&
	! grep -q ' 200$' "$T/ops.log"; then
	ok "daemons: S95avb typed in an ssh login back to the root cgroup, on CPU 0, no login's I/O class"
else
	bad "daemons: exit $?, root '$(procs_of "$T/cg")' ops $(tr '\n' ';' < "$T/ops.log") $(say)"
fi
if [ "$(id -u)" != 0 ]; then
	board confined
	mkp 900 S95avb 401 401 /sessions 0
	chmod a-w "$T/cg/cgroup.procs"
	if ! run "$T/avb.env" daemons 900 && grep -q "stays in /sessions" "$T/out"; then
		ok "daemons: a move refused fails the start"
	else
		bad "daemons: a refused move passed: $(say)"
	fi
	chmod u+w "$T/cg/cgroup.procs"
fi
board confined 0
mkp 900 S95avb 401 401 /sessions 0
if run "$T/avb.env" daemons 900 && [ ! -s "$T/ops.log" ] && [ -z "$(procs_of "$T/cg")" ]; then
	ok "daemons with no cgroup2: nothing to leave"
else
	bad "daemons with no cgroup2: exit $?, $(say)"
fi

# --- check ---
board confined
if run "$T/avb.env" check && grep -q "processes of logins, all in sessions on CPU 0" "$T/out"; then
	ok "check: a confined board passes"
else
	bad "check: a confined board fails: $(say)"
fi
board confined
mkp 401 sh 400 401 /system 0
if ! run "$T/avb.env" check && grep -q "FAIL  401 sh, a login's, in /system" "$T/out"; then
	ok "check: an ssh login's shell outside sessions fails"
else
	bad "check: a stray login shell passed: $(say)"
fi
board confined
mkp 600 sh 1 600 /sessions 0-3
if ! run "$T/avb.env" check && grep -q "FAIL  600 sh, a login's, may run on CPU 0-3" "$T/out"; then
	ok "check: a console shell that may run on CPUs 1-3 fails"
else
	bad "check: a widened console shell passed: $(say)"
fi
# a login's process listed, then gone before its CPUs are read: run from an ssh
# login, the check's own pipeline (its subshells, awk) always is one
board confined
mkp 402 awk 401 400 /sessions 0
rm "$T/proc/402/status"
if run "$T/avb.env" check && ! grep -q ' 402 ' "$T/out"; then
	ok "check: a login's process gone before its CPUs are read is not counted"
else
	bad "check: a login's process gone before its CPUs are read fails the check: $(say)"
fi
board confined
mkp 120 sshd 1 120 / 0
if ! run "$T/avb.env" check && grep -q "FAIL  sshd's listener (120) in /," "$T/out"; then
	ok "check: sshd's listener outside sessions fails"
else
	bad "check: a stray sshd passed: $(say)"
fi
board confined
mkp 210 milan-mediad 1 210 /sessions 0 210:0 211:1
if ! run "$T/avb.env" check && grep -q "FAIL  210 milan-mediad in /sessions" "$T/out"; then
	ok "check: milan-mediad in sessions fails"
else
	bad "check: milan-mediad in sessions passed: $(say)"
fi
board confined
echo 20 > "$T/cg/sessions/cpu.weight"
if ! run "$T/avb.env" check && grep -q "FAIL  sessions' limits: cpu.weight '20'" "$T/out"; then
	ok "check: sessions at 3.96.11's cpu.weight 20 fails"
else
	bad "check: sessions at cpu.weight 20 passed: $(say)"
fi
board confined
rm -rf "$T/cg/bulk"
if ! run "$T/avb.env" check && grep -q "FAIL  bulk at cpu.weight 'no bulk group', not 10" "$T/out"; then
	ok "check: no bulk group fails"
else
	bad "check: no bulk group passed: $(say)"
fi
board confined
echo 0 > "$T/cg/bulk/cpuset.cpus.effective"
if ! run "$T/avb.env" check && grep -q "FAIL  bulk on CPU '0', not every CPU the root has ('0-3')" "$T/out"; then
	ok "check: bulk at weight 10 but on CPU 0 alone fails"
else
	bad "check: bulk restricted to CPU 0 passed: $(say)"
fi
board confined
rm "$T/cg/bulk/cpuset.cpus.effective"
if ! run "$T/avb.env" check && grep -q "FAIL  bulk on CPU 'none'" "$T/out"; then
	ok "check: bulk without an effective CPU list fails"
else
	bad "check: bulk without cpuset.cpus.effective passed: $(say)"
fi
# a load worker an ssh login started through avb-management.sh exec: in bulk
# on bulk's CPUs, beside its shell in sessions
board confined
mkp 403 iperf3 401 400 /bulk 0-3
if run "$T/avb.env" check && grep -q "ok    5 processes of logins, all in sessions on CPU 0 but 1 bulk workers on CPU 0-3" "$T/out"; then
	ok "check: an ssh login's iperf3 in bulk on CPUs 0-3 (avb-management.sh exec) passes"
else
	bad "check: an ssh login's bulk worker failed: $(say)"
fi
mkp 404 stress 401 400 / 0-3
if ! run "$T/avb.env" check && grep -q "FAIL  404 stress, a login's, in /$" "$T/out" && ! grep -q "403 iperf3" "$T/out"; then
	ok "check: beside that bulk worker, a login's process escaped to the root cgroup still fails"
else
	bad "check: an escaped login process beside a bulk worker: $(say)"
fi
board confined
mkp 403 iperf3 401 400 /bulk 0
if ! run "$T/avb.env" check &&
	grep -q "FAIL  the logins' 1 bulk workers may run on CPU 0 alone, the sessions' (CPU 0), not across bulk's 0-3" "$T/out"; then
	ok "check: a bulk worker held to CPU 0 (its login's CPU) fails"
else
	bad "check: a bulk worker held to the sessions' CPU 0 passed: $(say)"
fi
board confined
mkp 403 iperf3 401 400 /bulk 0
mkp 404 iperf3 401 400 /bulk 0
if ! run "$T/avb.env" check && grep -q "FAIL  the logins' 2 bulk workers may run on CPU 0 alone" "$T/out"; then
	ok "check: two bulk workers both held to CPU 0 fail"
else
	bad "check: two bulk workers held to CPU 0 passed: $(say)"
fi
# a qualified load (stress/reconnect-board-load.py): one busy worker pinned to
# each CPU, all in bulk; beside them an unrestricted iperf3 server
board confined
for core in 0 1 2 3; do mkp $((470 + core)) sh 401 401 /bulk "$core"; done
if run "$T/avb.env" check && grep -q "ok    8 processes of logins, all in sessions on CPU 0 but 4 bulk workers on CPU 0-3" "$T/out"; then
	ok "check: a load's four workers in bulk, one pinned to each CPU, pass"
else
	bad "check: a load's four per-CPU bulk workers failed: $(say)"
fi
mkp 403 iperf3 401 400 /bulk 0-3
if run "$T/avb.env" check && grep -q "but 5 bulk workers on CPU 0-3" "$T/out"; then
	ok "check: those four and an unrestricted iperf3 server in bulk pass"
else
	bad "check: four per-CPU workers and an iperf3 server failed: $(say)"
fi
mkp 404 stress 401 400 / 0-3
if ! run "$T/avb.env" check && grep -q "FAIL  404 stress, a login's, in /$" "$T/out" && ! grep -q "47[0-3] sh" "$T/out"; then
	ok "check: beside them, a login's process escaped to the root cgroup still fails (and only it)"
else
	bad "check: an escaped login process beside the per-CPU workers: $(say)"
fi
board confined
for core in 0 1 2 3; do mkp $((470 + core)) sh 401 401 /bulk "$core"; done
echo 0 > "$T/cg/bulk/cpuset.cpus.effective"
if ! run "$T/avb.env" check && grep -q "FAIL  bulk on CPU '0', not every CPU the root has ('0-3')" "$T/out"; then
	ok "check: the per-CPU workers in a bulk group restricted to CPU 0 fail (the group)"
else
	bad "check: per-CPU workers in a bulk restricted to CPU 0 passed: $(say)"
fi
board confined
mkp 403 iperf3 401 400 /bulk 2-5
if ! run "$T/avb.env" check && grep -q "FAIL  403 iperf3, a login's bulk worker, may run on CPU 2-5, not within bulk's 0-3" "$T/out"; then
	ok "check: a bulk worker on CPUs beyond bulk's fails"
else
	bad "check: a bulk worker beyond bulk's CPUs passed: $(say)"
fi
board confined
if ! run "$T/avb-no.env" groups && grep -q "AVB_CGROUPS=no, no groups made" "$T/out"; then
	ok "groups with AVB_CGROUPS=no: said, exit 1"
else
	bad "groups with AVB_CGROUPS=no: $(say)"
fi
board confined 0
if ! run "$T/avb.env" check; then ok "check: no cgroup2 fails"; else bad "check: no cgroup2 passed"; fi

# --- post-build: the serial console's getty ---
TT=$T/target
mkdir -p "$TT/etc"
printf '%s\n' '# /etc/inittab' '::sysinit:/etc/init.d/rcS' \
	'ttyS3::respawn:/sbin/getty -L  ttyS3 115200 vt100 # GENERIC_SERIAL' '::shutdown:/etc/init.d/rcK' > "$TT/etc/inittab"
: > "$TT/etc/fstab"
want='ttyS3::respawn:/usr/sbin/avb-cgroup.sh exec sessions /sbin/getty -L  ttyS3 115200 vt100 # GENERIC_SERIAL'
KL_MODDIR=none sh "$BSP/br2-external/board/bb-pocketbeagle2/post-build.sh" "$TT" > "$T/out" 2>&1
KL_MODDIR=none sh "$BSP/br2-external/board/bb-pocketbeagle2/post-build.sh" "$TT" >> "$T/out" 2>&1
if [ "$(grep -c GENERIC_SERIAL "$TT/etc/inittab")" = 1 ] && grep -qxF "$want" "$TT/etc/inittab"; then
	ok "post-build: getty starts in sessions, wrapped once over two runs"
else
	bad "post-build: inittab $(grep GENERIC_SERIAL "$TT/etc/inittab") / $(say)"
fi

# --- the daemons' starters leave a login's cgroup first ---
before() { # <file> <first pattern> <second pattern>: the first line comes before the second
	awk -v a="$2" -v b="$3" '$0 ~ a && !x { x = NR } $0 ~ b && !y { y = NR } END { exit !(x && y && x < y) }' "$1"
}
before "$OVL/etc/init.d/S95avb" 'avb-cgroup[.]sh daemons [$][$]' '^[[:space:]]*/usr/sbin/avb-irq[.]sh pin' &&
	ok "S95avb: out of a login's cgroup before it pins or starts anything" || bad "S95avb does not leave a login's cgroup first"
before "$OVL/usr/sbin/avb-gptp.sh" 'avb-cgroup[.]sh daemons [$][$]' 'start-stop-daemon -S' &&
	ok "avb-gptp.sh: out of a login's cgroup before flexptpd starts" || bad "avb-gptp.sh does not leave a login's cgroup first"
before "$OVL/etc/init.d/S99zz-control-relay" 'avb-cgroup[.]sh daemons [$][$]' 'exec taskset' &&
	ok "S99zz-control-relay: out of a login's cgroup before the relay starts" ||
	bad "S99zz-control-relay does not leave a login's cgroup first"
grep -q '^AVB_CGROUP_HELPER=/usr/sbin/avb-cgroup.sh$' "$OVL/etc/avb/avb.env" &&
	ok "avb.env names the helper for milan-bridge.sh" || bad "avb.env has no AVB_CGROUP_HELPER"
printf '#!/bin/sh\necho "helper $*" >> "%s/helper.log"\nexit 1\n' "$T" > "$T/helper" && chmod +x "$T/helper"
# nothing of the host's started, should the bridge go past its helper
mkdir -p "$T/bin"
printf '#!/bin/sh\nexit 1\n' > "$T/bin/start-stop-daemon" && chmod +x "$T/bin/start-stop-daemon"
: > "$T/helper.log"
if ! PATH="$T/bin:$PATH" AVB_ENV=/dev/null AVB_CGROUP_HELPER="$T/helper" AVB_ENTITY_CONF=/dev/null \
	AVB_JOURNAL="$T/journal/j.bin" sh "$BSP/milan-linux/scripts/milan-bridge.sh" start > "$T/out" 2>&1 &&
	grep -q '^helper daemons [0-9][0-9]*$' "$T/helper.log"; then
	ok "milan-bridge.sh: asks the helper first, and starts nothing when it cannot leave"
else
	bad "milan-bridge.sh: helper log '$(cat "$T/helper.log")' output $(say)"
fi

[ "$FAILS" -eq 0 ] && exit 0 || exit 1
