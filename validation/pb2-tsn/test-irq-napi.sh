#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Host test of avb-irq.sh's napi, napi-verify, check and readback steps, on
# procfs and sysfs trees of their own laid out as the bridge's (Q8: eight RX
# flows, eight TX channels) with its streams up: the RX flows' NAPI threads
# (napi/eth0-519 .. -526), the TX channels' (NAPI IDs 527 .. 534, their pids
# in no channel order), usb0's NAPI thread and backlog_napi/0 at the relay's
# SCHED_FIFO 20, milan-talker at SCHED_FIFO 70 and milan-listener at 69.
# taskset, chrt and renice write the tree; milan-napi prints the lines the
# kernel gives it; logger records; the check's sleep moves the tree on by one
# 5 s sample.
#
# - napi: each thread by the queue milan-napi names for it, never by its name
#   (also when every TX thread is "napi/eth0-0", the name a TX NAPI's thread
#   keeps from before its NAPI had an ID): TX7's on CPU 1 and RX2's on CPU 2
#   at 68; on CPU 0 gPTP TX6/RX5 66, MRP TX5/RX6 58, ATDECC TX4/RX4 39,
#   interactive TX1/RX7 2, and the best effort (RX 0, 1, 3; TX 0, 2, 3) at
#   SCHED_OTHER nice 19 (the 12-06 board A/B's arm B). Threaded NAPI on, never
#   toggled.
# - napi fails closed (exit 1, no thread changed, every problem on stderr and
#   one daemon.err line in the system log) on the tree as 3.96.11's kernel
#   leaves it: every TX thread "napi/eth0-0" and milan-napi naming no TX
#   queue's NAPI; on a queue without a NAPI ID, a NAPI without a thread, a
#   thread no queue names, two queues on one thread, milan-napi failing.
# - napi-verify after napi: PASS, a line for each of the 16 eth0 threads and
#   the two relay threads with policy, priority, nice, CPU and cgroup; FAIL on
#   a best-effort thread at 3.96.11's SCHED_FIFO 1, the relay time-shared, the
#   class A thread off its CPU, priorities out of the owner's order, an
#   unresolved thread.
# - check after napi: PASS with the board's class A sample; FAIL when the
#   busiest TX thread is not the one milan-napi names for channel 7, or the
#   class A thread is misplaced; without class A traffic placement is still
#   judged (exit 0) and the cross-check said skipped.
# - AVB_NAPI_A_TX_PRIO: class A's TX thread alone at it (71, above
#   milan-talker's 70), RX flow 2 kept at AVB_NAPI_PRIO, napi-verify and check
#   PASS; empty: 68, napi and napi-verify PASS; a thread that does not take 71
#   fails closed; the layout refuses it at the talker's priority
#   (AVB_MEDIAD_PRIO) or as no number.
# - AVB_MEDIAD_PRIO: each spelling of milan-linux/tests/fifo-prio.txt taken or
#   refused as milan-mediad's -P does; a refused one fails napi closed, and
#   napi-verify and readback. Every other priority in plain digits too.
# - check: the TX thread on the side of the running talker that the settings
#   put it: at 71 a talker at 70 PASS, 71 and 72 FAIL; at 68 one at 70 PASS,
#   68 and 67 FAIL; below a talker configured above it PASS, above FAIL.
# - the layout before any write: the shipped profile on four TX channels, a
#   selector out of range or not a number, two roles on one queue, a required
#   role without a queue, priorities out of the owner's order, a value
#   holding spaces (a quoted several-word avb.env value), flexptpd
#   (AVB_GPTP_PRIO) not above MRP's or a lower tier's priority on CPU 0: napi
#   fails closed and napi-verify fails; STRICT-PRIO's four-TX layout by
#   settings of its own, AVB_NAPI_A_TX_PRIO unset (TX3 68, TX2 64, TX1 57,
#   TX0 38), is placed and verified, and
#   so is the shipped avb.env (flexptpd at 60).
# - one NAPI ID for two queues fails closed; napi that turned threaded NAPI on
#   and then cannot name the threads turns it off again, one that found it on
#   leaves it and the threads; a thread refusing its place puts all back.
# - renice absolute (the stub's -n is relative, as BusyBox's).
# - napi-verify fails when usb0 is up without its NAPI thread, without the
#   backlog thread, or both, and without usb0 unless AVB_CONTROL_RELAY=no.
# - readback: one row per RX and TX queue, by milan-napi, with nice, then the
#   relay's threads; "unresolved" rows and exit 1 when a queue has no NAPI ID
#   or milan-napi fails. milan-napi is asked once and the rows printed are the
#   rows judged (its first reply without TX 6, or with one pid for two queues,
#   its second whole); exit 1 when the rows' priorities (and a running
#   flexptpd's) are out of the owner's order or the layout does not hold.
# - AVB_LOOPS (milan-mediad -Z): the talker loop's RX flow (AVB_XSK's first
#   queue, 3,2 when unset as milan-bridge.sh's) placed by napi at class A's
#   priority on CPU 0 beside RX2 and TX3; napi-verify and readback PASS; the
#   thread at SCHED_OTHER (as fix2's milan-mediad left it at its stop) FAIL,
#   and without AVB_LOOPS that flow at FIFO 68 FAIL (fix2's boot loop:
#   milan-mediad raised it, the plan wants the best effort); combined-napi
#   off, on with class A's channel by the talker's flow (ok), on with another
#   map (FAIL); the layout refused with AVB_XSK empty, not a number, out of
#   range or another role's queue; AVB_XSK alone (no AVB_LOOPS) changes
#   nothing.
# - S95avb start stops (no gPTP, no stack) when napi fails.
#
# usage: test-irq-napi.sh [path to avb-irq.sh]
# Exit 0 = pass, 1 = fail.

set -u

HERE=$(cd "$(dirname "$0")" && pwd)
OVL=$HERE/../../br2-external/board/bb-pocketbeagle2/rootfs-overlay
IRQ=${1:-$OVL/usr/sbin/avb-irq.sh}
T=$(mktemp -d) && [ -n "$T" ] && [ -d "$T" ] || { echo "$0: no temporary directory (mktemp): not run" >&2; exit 1; }
trap 'rm -rf "$T"' EXIT INT TERM
FAILS=0

ok()  { echo "  ok    $*"; }
bad() { echo "  FAIL  $*"; FAILS=$((FAILS + 1)); }

# <tid> <comm> <cpus> <policy> <priority> <voluntary switches> [process pid]
# A thread of its own process (a kernel thread) has its files in the process's
# directory and its task directory alike.
thread() {
	pp=${7:-$1}
	d=$T/proc/$pp
	mkdir -p "$d/task"
	[ -e "$d/comm" ] || echo "$2" > "$d/comm"
	z="0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0"
	if [ "$pp" = "$1" ]; then
		ln -s .. "$d/task/$1"
		echo "0::/" > "$d/cgroup"
	else
		mkdir -p "$d/task/$1"
	fi
	echo "$2" > "$d/task/$1/comm"
	# fields 4 .. 38 (19 the nice), then 39 the CPU, 40 the real-time priority, 41 the policy
	echo "$1 ($2) S $z 0 $5 $4 0 0 0 0 0 0 0 0 0 0 0" > "$d/task/$1/stat"
	printf 'Name:\t%s\nCpus_allowed_list:\t%s\nvoluntary_ctxt_switches:\t%s\n' "$2" "$3" "$6" > "$d/task/$1/status"
}

# <tx0> .. <tx7> <rx1> <rx2>: the DMA channels' interrupt counts, on CPU 0
irqs() {
	{
		echo "           CPU0       CPU1       CPU2       CPU3"
		echo " 289:      43977          0     839613          0    GICv3 134 Level     8000000.ethernet"
		c=0
		for n in "$1" "$2" "$3" "$4" "$5" "$6" "$7" "$8"; do
			echo " $((400 + c)): $n 0 0 0 MSI-INTA 1970707 Level 8000000.ethernet-tx$c"
			c=$((c + 1))
		done
		echo " 300: 4 0 0 0 MSI-INTA 1971731 Level 8000000.ethernet-rx0"
		echo " 301: $9 0 0 0 MSI-INTA 1971732 Level 8000000.ethernet-rx1"
		echo " 302: ${10} 0 0 0 MSI-INTA 1971733 Level 8000000.ethernet-rx2"
		echo " 291:          0          0          0     812345     GICv3 258 Level     dwc3"
	} > "$T/proc/interrupts"
}

# TX channel c's thread pid: the kernel makes them in no channel order
txpid() { echo $((617 - ($1 * 5) % 8)); }

# the bridge's threads before napi, every eth0 NAPI thread as the kernel makes
# it, on any CPU at SCHED_OTHER; usb0's relay as usbnet leaves it.
# [threaded NAPI 0|1] [TX thread names: id (the TX NAPI ID patch) | zero (every
# one napi/eth0-0)]; NTX TX channels (8)
tree() {
	rm -rf "$T/proc" "$T/sys"
	mkdir -p "$T/proc" "$T/sys/class/net/eth0/queues" "$T/sys/class/net/usb0/queues/rx-0"
	for q in 0 1 2 3 4 5 6 7; do
		mkdir -p "$T/sys/class/net/eth0/queues/rx-$q"
		thread $((600 + q)) "napi/eth0-$((519 + q))" 0-3 0 0 2
		[ "$q" -lt "${NTX:-8}" ] || continue
		mkdir -p "$T/sys/class/net/eth0/queues/tx-$q"
		if [ "${2:-id}" = zero ]; then n=0; else n=$((527 + q)); fi
		thread "$(txpid $q)" "napi/eth0-$n" 0-3 0 0 2
	done
	echo "${1:-0}" > "$T/sys/class/net/eth0/threaded"
	thread 700 napi/usb0-535 0 1 20 9
	thread 15 backlog_napi/0 0 1 20 9
	thread 11020 milan-talker 1 1 70 4349248 11016
	thread 11023 milan-listener 2 1 69 4986590 11016
	irqs 18 3 2 5 7 9 4 7229058 6800229 10722752
	# milan-napi as the kernel with the TX NAPI ID patch answers
	{
		for q in 0 1 2 3 4 5 6 7; do echo "rx $q napi $((519 + q)) pid $((600 + q))"; done
		q=0
		while [ "$q" -lt "${NTX:-8}" ]; do echo "tx $q napi $((527 + q)) pid $(txpid $q)"; q=$((q + 1)); done
	} > "$T/napi-rows"
	rm -f "$T/next" "$T/syslog" "$T/napi-fails" "$T/chrt-refuses" "$T/napi-nothreads" "$T/chrt-silent" "$T/taskset-silent"
}

# 3.96.11's kernel: every TX thread napi/eth0-0, no TX queue names a NAPI
# (old: milan-napi leaves the TX queues out; new: it prints them as napi 0)
tree_3961() { # <old|new>
	tree 1 zero
	if [ "$1" = old ]; then
		grep '^rx' "$T/napi-rows" > "$T/napi-rows.x"
	else
		sed 's/^\(tx [0-7]\) napi [0-9]* pid [0-9]*$/\1 napi 0 pid 0/' "$T/napi-rows" > "$T/napi-rows.x"
	fi
	mv "$T/napi-rows.x" "$T/napi-rows"
}

# the field of a status or stat line of <tid>
allowed() { sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' "$T"/proc/*/task/"$1"/status 2>/dev/null; }
# <policy>/<priority>/<nice>
prio() { sed 's/^.*) //' "$T"/proc/*/task/"$1"/stat 2>/dev/null | awk '{ print $39 "/" $38 "/" $17 }'; }

# the next sample's change: <tid> <wakes added> ... | <tx0 .. tx7 rx1 rx2>
next() { echo "$*" > "$T/next"; }

cat > "$T/taskset" << EOF
#!/bin/sh
# taskset -pc CPU PID; a pid in taskset-silent: exit 0, nothing changed
! grep -qx "\$3" "$T/taskset-silent" 2>/dev/null || exit 0
f=\$(ls "$T"/proc/*/task/"\$3"/status) || exit 1
sed -i "s/^Cpus_allowed_list:.*/Cpus_allowed_list:\t\$2/" "\$f"
EOF
cat > "$T/chrt" << EOF
#!/bin/sh
# chrt -f|-r -p PRIO PID | chrt -o|-b|-i -p 0 PID; a pid in chrt-refuses is refused,
# one in chrt-silent left as it is with exit 0
case "\$1" in -f) pol=1 ;; -r) pol=2 ;; -o) pol=0 ;; -b) pol=3 ;; -i) pol=5 ;; *) exit 2 ;; esac
! grep -qx "\$4" "$T/chrt-refuses" 2>/dev/null || { echo "chrt: failed to set pid \$4's policy: Operation not permitted" >&2; exit 1; }
! grep -qx "\$4" "$T/chrt-silent" 2>/dev/null || exit 0
f=\$(ls "$T"/proc/*/task/"\$4"/stat) || exit 1
awk -v p="\$3" -v pol="\$pol" '{ \$40 = p; \$41 = pol; print }' "\$f" > "\$f.new" && mv "\$f.new" "\$f"
EOF
cat > "$T/renice" << EOF
#!/bin/sh
# renice NICE -p PID: absolute; renice -n INCREMENT -p PID: relative, as
# BusyBox's and util-linux's under POSIXLY_CORRECT
rel=0
[ "\$1" != -n ] || { rel=1; shift; }
[ "\$2" = -p ] || exit 2
f=\$(ls "$T"/proc/*/task/"\$3"/stat) || exit 1
awk -v n="\$1" -v rel="\$rel" '{ \$19 = (rel ? \$19 + n : n); print }' "\$f" > "\$f.new" && mv "\$f.new" "\$f"
EOF
cat > "$T/milan-napi" << EOF
#!/bin/sh
[ ! -e "$T/napi-fails" ] || { echo "milan-napi: no netdev netlink family" >&2; exit 1; }
# napi-nothreads: the NAPIs have IDs but threaded NAPI makes no thread for them
if [ -e "$T/napi-nothreads" ]; then sed 's/pid [0-9]*\$/pid 0/' "$T/napi-rows"; else cat "$T/napi-rows"; fi
EOF
cat > "$T/logger" << EOF
#!/bin/sh
echo "\$*" >> "$T/syslog"
EOF
# the check's sleep: the tree moves on by "$T/next"
cat > "$T/sleep" << EOF
#!/bin/sh
[ "\$1" != 0.2 ] || echo wait >> "$T/thread-creation-waits"
[ -r "$T/next" ] || exit 0
set -- \$(cat "$T/next")
while [ "\$1" != "|" ]; do
	f=\$(ls "$T"/proc/*/task/"\$1"/status)
	v=\$(sed -n 's/^voluntary_ctxt_switches:[[:space:]]*//p' "\$f")
	sed -i "s/^voluntary_ctxt_switches:.*/voluntary_ctxt_switches:\t\$((v + \$2))/" "\$f"
	shift 2
done
shift
awk -v t0="\$1" -v t1="\$2" -v t2="\$3" -v t3="\$4" -v t4="\$5" -v t5="\$6" -v t6="\$7" -v t7="\$8" -v r1="\$9" -v r2="\${10}" '
	/ethernet-tx0\$/ { \$2 += t0 } /ethernet-tx1\$/ { \$2 += t1 } /ethernet-tx2\$/ { \$2 += t2 } /ethernet-tx3\$/ { \$2 += t3 }
	/ethernet-tx4\$/ { \$2 += t4 } /ethernet-tx5\$/ { \$2 += t5 } /ethernet-tx6\$/ { \$2 += t6 } /ethernet-tx7\$/ { \$2 += t7 }
	/ethernet-rx1\$/ { \$2 += r1 } /ethernet-rx2\$/ { \$2 += r2 }
	{ print }' "$T/proc/interrupts" > "$T/proc/interrupts.new" && mv "$T/proc/interrupts.new" "$T/proc/interrupts"
rm -f "$T/next"
EOF
# ethtool --show-priv-flags IF: combined-napi as "$T/combined-napi" holds it (none: not offered)
cat > "$T/ethtool" << EOF
#!/bin/sh
[ "\$1" = --show-priv-flags ] || exit 2
echo "Private flags for \$2:"
[ ! -r "$T/combined-napi" ] || echo "combined-napi     : \$(cat "$T/combined-napi")"
EOF
chmod +x "$T/taskset" "$T/chrt" "$T/renice" "$T/milan-napi" "$T/logger" "$T/sleep" "$T/ethtool"
# avb-irq.sh's own defaults (the shipped avb.env's), the test's CPU names
printf '%s\n' "AVB_IRQ_MATCH='8000000\\.ethernet\$'" AVB_RT_CPU=1 AVB_RX_CPU=2 > "$T/avb.env"
run() { # <step> [args]: its exit code, its output in $T/out
	AVB_ENV="$T/avb.env" AVB_PROC="$T/proc" AVB_SYSFS="$T/sys" AVB_CHRT="$T/chrt" AVB_TASKSET="$T/taskset" \
		AVB_RENICE="$T/renice" AVB_LOGGER="$T/logger" AVB_NAPI_LIST="$T/milan-napi" AVB_SLEEP="$T/sleep" \
		AVB_RUN_DIR="$T/run" AVB_S95="$T/no-S95avb" AVB_ETHTOOL="$T/ethtool" sh "$IRQ" "$@" > "$T/out" 2>&1
}
out() { tr '\n' ' ' < "$T/out"; }
# the board's sample, class A on channel 7: its thread wakes with tx7's
# interrupts, channel 0's with tx0's, flow 2's (602) with rx2's
BOARD="$(txpid 7) 40012 $(txpid 0) 18 602 39177 11020 39990 11023 39850 | 18 0 0 0 0 0 0 39000 1 39356"

# "<pid>=<policy>/<priority>/<nice>@<cpus>" of every eth0 NAPI thread: RX flows 0 .. 7, TX channels 0 .. 7
NAPIS="600 601 602 603 604 605 606 607 $(for q in 0 1 2 3 4 5 6 7; do printf '%s ' "$(txpid $q)"; done)"
state() { for p in $NAPIS; do printf '%s=%s@%s ' "$p" "$(prio $p)" "$(allowed $p)"; done; }
# arm B: best effort SCHED_OTHER nice 19, the rest SCHED_FIFO at their tier
WANT="600=0/0/19@0 601=0/0/19@0 602=1/68/0@2 603=0/0/19@0 604=1/39/0@0 605=1/66/0@0 606=1/58/0@0 607=1/2/0@0 "
WANT="$WANT$(txpid 0)=0/0/19@0 $(txpid 1)=1/2/0@0 $(txpid 2)=0/0/19@0 $(txpid 3)=0/0/19@0 "
WANT="$WANT$(txpid 4)=1/39/0@0 $(txpid 5)=1/58/0@0 $(txpid 6)=1/66/0@0 $(txpid 7)=1/68/0@1 "

# --- napi: identity by queue ---
tree 0
if run napi && [ "$(state)" = "$WANT" ] && [ "$(cat "$T/sys/class/net/eth0/threaded")" = 1 ]; then
	ok "napi: every thread by its queue; class A TX7/RX2 on CPUs 1/2 at 68, gPTP 66, MRP 58, ATDECC 39," \
		"interactive 2, best effort RX 0 1 3 / TX 0 2 3 SCHED_OTHER nice 19 on CPU 0"
else
	bad "napi: exit $?, state $(state), want $WANT, output: $(out)"
fi

if [ ! -e "$T/thread-creation-waits" ]; then
	ok "immediately available queue threads are placed without the creation wait"
else
	bad "already-published queue threads waited for creation"
fi

tree 1 zero
if run napi && [ "$(state)" = "$WANT" ] && ! grep -q 'off and on' "$T/out"; then
	ok "napi: every TX thread named napi/eth0-0 and their pids in no channel order: each still by its queue (milan-napi), threaded NAPI not toggled"
else
	bad "napi with duplicate TX names: exit $?, state $(state), want $WANT, output: $(out)"
fi

# --- napi fails closed ---
fail_closed() { # <label> <stderr pattern>
	before=$(state)
	if ! run napi && [ "$(state)" = "$before" ] && grep -q "FAIL CLOSED" "$T/out" && grep -q -- "$2" "$T/out" &&
		grep -q "daemon.err napi: FAIL CLOSED" "$T/syslog" 2>/dev/null; then
		ok "napi fails closed, $1: exit 1, no thread changed, logged ($(grep -m1 -o -- "$2" "$T/out"))"
	else
		bad "napi, $1: state $(state) (before $before), syslog '$(cat "$T/syslog" 2>/dev/null)', output: $(out)"
	fi
}
tree_3961 old
fail_closed "3.96.11's kernel (TX threads all napi/eth0-0, milan-napi names no TX queue)" "tx 0: milan-napi names no NAPI for it"
tree_3961 new
fail_closed "3.96.11's kernel, milan-napi printing the TX queues without a NAPI" "tx 3: no NAPI ID (a TX channel's NAPI has one with the TX NAPI ID patch)"
tree 1
thread 777 napi/eth0-0 0-3 0 0 2
fail_closed "a napi/eth0-* thread no queue names" "thread 777 (napi/eth0-0) serves no queue"
tree 1
sed -i 's/^rx 6 napi 525 pid 606$/rx 6 napi 525 pid 0/' "$T/napi-rows"
fail_closed "a NAPI without a thread" "rx 6: NAPI 525 has no thread"
tree 1
sed -i "s/^tx 5 napi 532 pid .*/tx 5 napi 532 pid $(txpid 4)/" "$T/napi-rows"
fail_closed "two queues on one thread" "pid $(txpid 4) serves both tx 4 and tx 5"
tree 1
sed -i '$d' "$T/napi-rows"
fail_closed "a TX queue milan-napi leaves out" "tx 7: milan-napi names no NAPI for it"
tree 1
sed -i "s/^tx 2 napi 529 pid .*/tx 2 napi 529 pid 15/" "$T/napi-rows"
fail_closed "a queue's thread that is no eth0 NAPI thread" "is no napi/eth0-\* thread"
tree 1
touch "$T/napi-fails"
fail_closed "milan-napi failing" "milan-napi eth0 failed"

# --- napi-verify ---
tree 1
run napi
if run napi-verify && grep -q 'napi-verify: PASS' "$T/out" && [ "$(grep -c '^  ok    eth0 [rt]x [0-7] NAPI' "$T/out")" = 16 ] &&
	grep -q "ok    eth0 rx 1 NAPI 520 (best effort) pid 601: SCHED_OTHER prio 0 nice 19 CPU 0 cgroup /; want SCHED_OTHER nice 19 CPU 0 cgroup /" "$T/out" &&
	grep -q "ok    eth0 tx 7 NAPI 534 (class A) pid $(txpid 7): SCHED_FIFO prio 68 nice 0 CPU 1 cgroup /" "$T/out" &&
	grep -q "ok    napi/usb0-535 (relay) pid 700: SCHED_FIFO prio 20" "$T/out" && grep -q "ok    backlog_napi/0 (relay) pid 15: SCHED_FIFO prio 20" "$T/out" &&
	grep -q "ok    rx priorities in the owner's order: class_A=68 gPTP=66 MRP=58 ATDECC=39 relay=20 interactive=2 best_effort=0" "$T/out" &&
	grep -q "ok    tx priorities in the owner's order: class_A=68 gPTP=66 MRP=58 ATDECC=39 relay=20 interactive=2 best_effort=0" "$T/out"; then
	ok "napi-verify after napi: PASS, 16 eth0 threads and 2 relay threads with policy, priority, nice, CPU and cgroup"
else
	bad "napi-verify after napi: exit $?, output: $(out)"
fi
verify_fails() { # <label> <pattern>
	if ! run napi-verify && grep -q 'napi-verify: FAIL' "$T/out" && grep -q -- "$2" "$T/out"; then
		ok "napi-verify fails: $1"
	else
		bad "napi-verify, $1: output: $(out)"
	fi
}
"$T/chrt" -f -p 1 601
verify_fails "a best-effort thread at 3.96.11's SCHED_FIFO 1" "FAIL  eth0 rx 1 NAPI 520 (best effort) pid 601: SCHED_FIFO prio 1"
run napi
"$T/chrt" -o -p 0 700
verify_fails "the relay time-shared (arm C)" "FAIL  napi/usb0-535 (relay) pid 700: SCHED_OTHER"
run napi
"$T/taskset" -pc 0 "$(txpid 7)"
verify_fails "the class A TX thread off CPU 1" "FAIL  eth0 tx 7 NAPI 534 (class A) pid $(txpid 7): SCHED_FIFO prio 68 nice 0 CPU 0"
run napi
echo "0::/bulk" > "$T/proc/603/cgroup"
verify_fails "a NAPI thread out of the root cgroup" "FAIL  eth0 rx 3 NAPI 522 (best effort) pid 603: .* cgroup /bulk"
run napi
echo AVB_RELAY_PRIO=40 >> "$T/avb.env"
verify_fails "the relay above ATDECC (priorities out of the owner's order)" "FAIL  layout: rx: relay at 40, not below ATDECC's 39"
sed -i '/^AVB_RELAY_PRIO=40$/d' "$T/avb.env"
tree_3961 old
verify_fails "3.96.11's kernel, TX threads unresolved" "FAIL  unresolved: tx 0: milan-napi names no NAPI for it"

# --- the layout, checked before anything is written ---
envwith() { # <VAR=value> ...: the test's avb.env and these lines
	printf '%s\n' "AVB_IRQ_MATCH='8000000\\.ethernet\$'" AVB_RT_CPU=1 AVB_RX_CPU=2 "$@" > "$T/avb.env"
}
layout_fails() { # <label> <stderr pattern> <VAR=value> ...
	label=$1 pattern=$2
	shift 2
	envwith "$@"
	fail_closed "$label" "$pattern"
	if ! run napi-verify && grep -q "FAIL  layout: .*$pattern" "$T/out"; then
		ok "napi-verify fails the same layout: $label"
	else
		bad "napi-verify, $label: output: $(out)"
	fi
	envwith
}
NTX=4 tree 0
layout_fails "the shipped 8-TX layout on 4 TX channels (a reduced layout)" \
	"eth0 has 8 RX and 4 TX queues in sysfs; the layout is for 8 and 8"
[ "$(cat "$T/sys/class/net/eth0/threaded")" = 0 ] && ok "a reduced layout: threaded NAPI left off" || bad "a reduced layout: threaded NAPI turned on"
tree 0
layout_fails "a TX channel out of range" "tx class A: AVB_NAPI_TX_CHANNEL=9, but eth0 has 8 tx queues" AVB_NAPI_TX_CHANNEL=9
tree 0
layout_fails "two roles on one TX channel (class A and gPTP on 7)" "tx 7: named by two roles, class A and gPTP" AVB_NAPI_NETCTL_TX_CHANNEL=7
tree 0
layout_fails "two roles on one RX flow (ATDECC on MRP's 6)" "rx 6: named by two roles, MRP and ATDECC" AVB_AVDECC_RX_FLOW=6
tree 0
layout_fails "a required role without a queue" "tx MRP: no queue (AVB_NAPI_MRP_TX_CHANNEL=-)" AVB_NAPI_MRP_TX_CHANNEL=-
tree 0
layout_fails "MRP above gPTP" "rx: MRP at 70, not below gPTP's 66" AVB_NAPI_MRP_PRIO=70
tree 0
layout_fails "a selector that is no number" "AVB_NAPI_RX_FLOW=\"two\" is no queue number" AVB_NAPI_RX_FLOW=two
tree 0
layout_fails "the class A flow named \"relay\" (no queue variable stands for the relay)" \
	"AVB_NAPI_RX_FLOW=\"relay\" is no queue number" AVB_NAPI_RX_FLOW=relay
tree 0
layout_fails "TX gPTP 55 and TX MRP 50 under RX MRP's 58 (each direction in order, the two crossed on CPU 0)" \
	"gPTP at 55 (its lowest over RX and TX), not above MRP's 58 (its highest)" AVB_NAPI_NETCTL_TX_PRIO=55 AVB_NAPI_MRP_TX_PRIO=50
tree 0
layout_fails "TX ATDECC 59 above RX MRP's 58" "MRP at 58 (its lowest over RX and TX), not above ATDECC's 59" \
	AVB_NAPI_AVDECC_TX_PRIO=59 AVB_NAPI_MRP_TX_PRIO=60
tree 0
envwith AVB_RELAY_PRIO=40
fail_closed "the relay above ATDECC: napi checks the relay's place in the order too" "rx: relay at 40, not below ATDECC's 39"
tree 0
envwith AVB_RELAY_PRIO=0
fail_closed "the relay time-shared at boot (arm C, AVB_RELAY_PRIO=0 in avb.env): refused, usbnet alone keeps the diagnostic" \
	"the relay time-shared (AVB_RELAY_PRIO=0), not between ATDECC and interactive"
envwith

# STRICT-PRIO's layout, four TX channels, by this fixture's settings (not the
# shipped avb.env, whose AVB_NAPI_A_TX_PRIO puts TX3 at 71): class A TX3 68,
# gPTP TX2 64, MRP TX1 57, ATDECC/MAAP TX0 (shared with the best effort) 38,
# no interactive TX channel; RX as arm B
STRICT4="AVB_NAPI_TX_QUEUES=4 AVB_NAPI_TX_CHANNEL=3 AVB_NAPI_NETCTL_TX_CHANNEL=2 AVB_NAPI_NETCTL_TX_PRIO=64
AVB_NAPI_MRP_TX_CHANNEL=1 AVB_NAPI_MRP_TX_PRIO=57 AVB_NAPI_AVDECC_TX_CHANNEL=0 AVB_NAPI_AVDECC_TX_PRIO=38
AVB_NAPI_INTERACTIVE_TX_CHANNEL=-"
# shellcheck disable=SC2086 # one VAR=value each
envwith $STRICT4
NTX=4 tree 0
NAPIS4="600 601 602 603 604 605 606 607 $(txpid 0) $(txpid 1) $(txpid 2) $(txpid 3)"
state4() { for p in $NAPIS4; do printf '%s=%s@%s ' "$p" "$(prio $p)" "$(allowed $p)"; done; }
WANT4="600=0/0/19@0 601=0/0/19@0 602=1/68/0@2 603=0/0/19@0 604=1/39/0@0 605=1/66/0@0 606=1/58/0@0 607=1/2/0@0 "
WANT4="$WANT4$(txpid 0)=1/38/0@0 $(txpid 1)=1/57/0@0 $(txpid 2)=1/64/0@0 $(txpid 3)=1/68/0@1 "
if run napi && [ "$(state4)" = "$WANT4" ] && grep -q "tx 0, NAPI 527, ATDECC) on CPU 0, SCHED_FIFO 38" "$T/out"; then
	ok "napi, STRICT-PRIO's four TX channels by avb.env: TX3 68 on CPU 1, TX2 64, TX1 57, TX0 38; RX 0 1 3 nice 19"
else
	bad "napi, four TX channels: exit $?, state $(state4), want $WANT4, output: $(out)"
fi
if run napi-verify && grep -q "ok    tx priorities in the owner's order: class_A=68 gPTP=64 MRP=57 ATDECC=38 relay=20 best_effort=0" "$T/out" &&
	[ "$(grep -c '^  ok    eth0 [rt]x [0-7] NAPI' "$T/out")" = 12 ]; then
	ok "napi-verify, four TX channels: PASS, 12 eth0 threads, the TX order without an interactive channel"
else
	bad "napi-verify, four TX channels: exit $?, output: $(out)"
fi
"$T/chrt" -f -p 68 "$(txpid 2)"
verify_fails "four TX channels, gPTP's TX2 at class A's 68" "FAIL  eth0 tx 2 NAPI 529 (gPTP) pid $(txpid 2): SCHED_FIFO prio 68"
# four TX channels, class A's TX3 thread: its scheduler change refused, or a
# tool that exits 0 and leaves it at policy/priority 0/0
for tool in chrt-refuses chrt-silent; do
	NTX=4 tree 0
	before=$(state4)
	txpid 3 > "$T/$tool"
	if ! run napi && [ "$(state4)" = "$before" ] &&
		grep -q "FAIL CLOSED: the NAPI thread of tx 3 refused its place (above); every NAPI thread put back as it was" "$T/out" &&
		grep -q "daemon.err napi: FAIL CLOSED" "$T/syslog"; then
		ok "napi, four TX channels: class A's TX3 thread with a $tool tool: FAIL CLOSED, all 12 back as they were"
	else
		bad "napi, four TX channels, TX3 with a $tool tool: state $(state4) (before $before), output: $(out)"
	fi
done
envwith

# --- duplicate NAPI IDs ---
tree 1
sed -i "s/^tx 7 napi 534 /tx 7 napi 527 /" "$T/napi-rows"
fail_closed "one NAPI ID for two queues" "NAPI 527 named for both tx 0 and tx 7"

# --- no unplaced threads left behind ---
tree 0
touch "$T/napi-nothreads"
before=$(state)
if ! run napi && [ "$(cat "$T/sys/class/net/eth0/threaded")" = 0 ] && [ "$(state)" = "$before" ] &&
	grep -q "FAIL CLOSED: .*threaded NAPI off again (as it was)" "$T/out"; then
	ok "napi turned threaded NAPI on, then could not name the threads: off again, nothing placed"
else
	bad "napi rollback from off: threaded $(cat "$T/sys/class/net/eth0/threaded"), output: $(out)"
fi
tree 1
touch "$T/napi-nothreads"
before=$(state)
if ! run napi && [ "$(cat "$T/sys/class/net/eth0/threaded")" = 1 ] && [ "$(state)" = "$before" ] &&
	! grep -q "off again" "$T/out"; then
	ok "napi found threaded NAPI on and could not name the threads: left on, its threads as they were"
else
	bad "napi with threaded NAPI on before: threaded $(cat "$T/sys/class/net/eth0/threaded"), output: $(out)"
fi
tree_3961 old
echo 0 > "$T/sys/class/net/eth0/threaded"
if ! run napi && [ "$(cat "$T/sys/class/net/eth0/threaded")" = 0 ] && grep -q "no NAPI thread changed, threaded NAPI left off" "$T/out"; then
	ok "napi on 3.96.11's kernel with threaded NAPI off: the missing TX NAPI IDs found before threaded NAPI is turned on"
else
	bad "napi, 3.96.11's kernel, threaded off: threaded $(cat "$T/sys/class/net/eth0/threaded"), output: $(out)"
fi

# --- a thread that refuses its place: every one put back ---
tree 1
"$T/chrt" -f -p 5 603
"$T/renice" 7 -p "$(txpid 2)"
before=$(state)
txpid 6 > "$T/chrt-refuses"
if ! run napi && [ "$(state)" = "$before" ] && grep -q "FAIL CLOSED: the NAPI thread of tx 6 refused its place (above); every NAPI thread put back as it was" "$T/out" &&
	grep -q "daemon.err napi: FAIL CLOSED" "$T/syslog"; then
	ok "napi: TX6's thread refuses SCHED_FIFO 66 after 14 were placed: all 16 back as they were (one at FIFO 5, one at nice 7), logged"
else
	bad "napi with a refusal: state $(state) (before $before), output: $(out)"
fi

# --- the put-back, read back ---
tree 1
txpid 6 > "$T/chrt-refuses"
cp "$T/taskset" "$T/taskset.ok"
printf '#!/bin/sh\n# RX0 cannot go back to CPUs 0-3\n[ "$2-$3" != 0-3-600 ] || exit 1\nexec "%s" "$@"\n' "$T/taskset.ok" > "$T/taskset"
if ! run napi && [ "$(allowed 600)" = 0 ] && grep -q "thread 600 not put back: policy 0 priority 0 nice 0 CPU 0, was policy 0 priority 0 nice 0 CPU 0-3" "$T/out" &&
	grep -q "FAIL CLOSED: the NAPI thread of tx 6 refused its place (above); NOT every NAPI thread put back: pid 600 (above)" "$T/out" &&
	! grep -q "every NAPI thread put back as it was" "$T/out" && grep -q "daemon.err napi: FAIL CLOSED: .*NOT every NAPI thread put back: pid 600" "$T/syslog"; then
	ok "napi: TX6 refuses, then RX0 refuses CPUs 0-3 back: RX0 named as not put back, no claim that all were, logged"
else
	bad "napi, a put-back refused: RX0 on $(allowed 600), output: $(out)"
fi
cp "$T/taskset.ok" "$T/taskset"
tree 1
rm -f "$T/proc/603/stat"
before=$(state)
if ! run napi && [ "$(state)" = "$before" ] &&
	grep -q "FAIL CLOSED: the state of the NAPI thread of rx 3 (pid 603) cannot be read, so it could not be put back; no NAPI thread changed" "$T/out"; then
	ok "napi: one thread's state unreadable before any write: fails closed, no thread changed"
else
	bad "napi, a state unreadable: state $(state) (before $before), output: $(out)"
fi

# --- a tool that exits 0 without the change: read back, every one put back ---
# (class A's TX thread left at policy/priority 0/0, its RX thread on CPU 0)
for c in "chrt-silent tx 7 SCHED_FIFO 68 on CPU 1" "taskset-silent rx 2 CPU 2"; do
	set -- $c
	tree 1
	"$T/chrt" -f -p 5 603
	before=$(state)
	if [ "$2" = tx ]; then txpid "$3" > "$T/$1"; else echo $((600 + $3)) > "$T/$1"; fi
	if ! run napi && [ "$(state)" = "$before" ] && grep -q "($2 $3, NAPI [0-9]*, class A) did not take CPU" "$T/out" &&
		grep -q "FAIL CLOSED: the NAPI thread of $2 $3 refused its place (above); every NAPI thread put back as it was" "$T/out" &&
		grep -q "daemon.err napi: FAIL CLOSED" "$T/syslog"; then
		ok "napi: class A's ${2} ${3} thread, its $1 tool exiting 0 unchanged: read back, FAIL CLOSED, all 16 back as they were"
	else
		bad "napi with a $1 tool: state $(state) (before $before), output: $(out)"
	fi
done

# --- renice: absolute ---
tree 1
echo AVB_NAPI_BE_NICE=5 >> "$T/avb.env"
run napi
run napi
if [ "$(prio 601)" = 0/0/5 ] && run napi-verify; then
	ok "napi twice with AVB_NAPI_BE_NICE=5: nice 5, not 10 (renice without -n, absolute everywhere)"
else
	bad "napi twice at nice 5: $(prio 601), output: $(out)"
fi
envwith

# --- the relay's threads, each required ---
tree 1
run napi
rm -rf "$T/proc/700"
verify_fails "usb0 up, no napi/usb0-* thread" "FAIL  no napi/usb0-\\* thread"
tree 1
run napi
rm -rf "$T/proc/15"
verify_fails "usb0 up, no backlog_napi/0 thread" "FAIL  no backlog_napi/0 thread"
tree 1
run napi
rm -rf "$T/proc/15" "$T/proc/700"
if ! run napi-verify && grep -q "FAIL  no napi/usb0-\\* thread" "$T/out" && grep -q "FAIL  no backlog_napi/0 thread" "$T/out" &&
	grep -q "napi-verify: FAIL (2)" "$T/out"; then
	ok "napi-verify fails: usb0 up, neither relay thread (two failures)"
else
	bad "napi-verify, no relay thread: output: $(out)"
fi
rm -rf "$T/sys/class/net/usb0"
verify_fails "no usb0 with AVB_CONTROL_RELAY=yes" "FAIL  no usb0: the control relay's gadget is not up"
echo AVB_CONTROL_RELAY=no >> "$T/avb.env"
if run napi-verify && grep -q "info  no usb0 and AVB_CONTROL_RELAY=no: no relay to check" "$T/out"; then
	ok "napi-verify without usb0, AVB_CONTROL_RELAY=no: said, PASS"
else
	bad "napi-verify, relay off: output: $(out)"
fi
envwith

# --- check ---
tree 1
run napi
next $BOARD
if run check && grep -q "TX channel 7 (class A): pid $(txpid 7) on CPU 1.*below milan-talker.s 70.*PASS" "$T/out" &&
	grep -q 'RX flow 2 (AVTP): pid 602 on CPU 2.*below milan-listener.s 69.*PASS' "$T/out" &&
	grep -q "TX channel 7: 39000 interrupts in 5 s; TX NAPI thread pid $(txpid 7): 40012 wakes" "$T/out"; then
	ok "check after napi, the board's sample: class A threads placed, the busiest TX thread the one milan-napi names"
else
	bad "check after napi: exit $?, output: $(out)"
fi
tree 1
run napi
next "$(txpid 7) 18 $(txpid 0) 40012 602 39177 11020 39990 11023 39850 | 18 0 0 0 0 0 0 39000 1 39356"
run check
rc=$?
if [ "$rc" = 1 ] && grep -q "TX channel 7's thread by its wakes is pid $(txpid 0), but milan-napi names pid $(txpid 7): FAIL" "$T/out"; then
	ok "check: the busiest TX thread not the one milan-napi names for channel 7 fails"
else
	bad "check, cross-check: exit $rc, output: $(out)"
fi
tree 1
run napi
"$T/taskset" -pc 0 "$(txpid 7)"
next $BOARD
run check
rc=$?
if [ "$rc" = 1 ] && grep -q "TX channel 7 (class A): pid $(txpid 7) on CPU 0.*FAIL" "$T/out"; then
	ok "check: the class A TX thread on CPU 0 fails"
else
	bad "check, class A on CPU 0: exit $rc, output: $(out)"
fi
tree 1
run napi
next "$(txpid 7) 3 602 39177 | 18 0 0 0 0 0 0 0 1 39356"
if run check && grep -q 'no class A traffic, its thread.s wakes not cross-checked' "$T/out" &&
	grep -q "TX channel 7 (class A): pid $(txpid 7) on CPU 1.*PASS" "$T/out"; then
	ok "check without class A traffic: placement judged (exit 0), the cross-check said skipped"
else
	bad "check without class A traffic: exit $?, output: $(out)"
fi
tree_3961 old
run check
rc=$?
if [ "$rc" = 1 ] && grep -q 'check: unresolved: tx 0' "$T/out"; then
	ok "check on 3.96.11's kernel: the TX threads unresolved, FAIL"
else
	bad "check on 3.96.11's kernel: exit $rc, output: $(out)"
fi

# --- AVB_NAPI_A_TX_PRIO: class A's TX thread alone above milan-talker ---
envwith AVB_NAPI_A_TX_PRIO=71
tree 1
run napi
if [ "$(prio "$(txpid 7)")" = 1/71/0 ] && [ "$(prio 602)" = 1/68/0 ] && run napi-verify; then
	ok "AVB_NAPI_A_TX_PRIO=71: class A's TX thread at 71, RX flow 2 at 68, napi-verify PASS"
else
	bad "AVB_NAPI_A_TX_PRIO=71, napi: tx7 $(prio "$(txpid 7)"), rx2 $(prio 602), output: $(out)"
fi
next $BOARD
if run check && grep -q "TX channel 7 (class A): pid $(txpid 7) on CPU 1, policy 1 priority 71, above milan-talker.s 70, want CPU 1 SCHED_FIFO 71: PASS" "$T/out" &&
	grep -q 'RX flow 2 (AVTP): pid 602 on CPU 2, policy 1 priority 68, below milan-listener.s 69, want CPU 2 SCHED_FIFO 68: PASS' "$T/out"; then
	ok "check with AVB_NAPI_A_TX_PRIO=71: the TX thread above milan-talker PASS, the RX thread below milan-listener PASS"
else
	bad "check, AVB_NAPI_A_TX_PRIO=71: exit $?, output: $(out)"
fi
# the boot path (S95avb: napi places and reads back, napi-verify, both fail
# closed): an empty setting is the RX flow's 68; a thread that does not take 71
# is put back and fails; 70, milan-talker's own, or no number fails the layout
envwith "AVB_NAPI_A_TX_PRIO="
tree 1
if run napi && [ "$(prio "$(txpid 7)")" = 1/68/0 ] && [ "$(prio 602)" = 1/68/0 ] && run napi-verify; then
	ok "AVB_NAPI_A_TX_PRIO empty: class A's TX thread at AVB_NAPI_PRIO's 68, napi and napi-verify PASS"
else
	bad "AVB_NAPI_A_TX_PRIO empty: tx7 $(prio "$(txpid 7)"), output: $(out)"
fi
envwith AVB_NAPI_A_TX_PRIO=71
tree 1
before=$(state)
txpid 7 > "$T/chrt-silent"
if ! run napi && [ "$(state)" = "$before" ] && grep -q "(tx 7, NAPI [0-9]*, class A) did not take CPU 1, SCHED_FIFO 71" "$T/out" &&
	grep -q "FAIL CLOSED" "$T/out"; then
	ok "AVB_NAPI_A_TX_PRIO=71, class A's TX thread not taking it: read back, FAIL CLOSED, all back as they were"
else
	bad "AVB_NAPI_A_TX_PRIO=71, chrt-silent: state $(state) (before $before), output: $(out)"
fi
tree 0
layout_fails "class A's TX channel at milan-talker's priority (AVB_NAPI_A_TX_PRIO=70)" \
	"tx class A: priority 70 (AVB_NAPI_A_TX_PRIO), milan-talker's own (AVB_MEDIAD_PRIO) on its CPU: never at it" AVB_NAPI_A_TX_PRIO=70
tree 0
layout_fails "class A's TX channel at AVB_MEDIAD_PRIO=72's own" \
	"tx class A: priority 72 (AVB_NAPI_A_TX_PRIO), milan-talker's own" AVB_MEDIAD_PRIO=72 AVB_NAPI_A_TX_PRIO=72
tree 0
layout_fails "AVB_NAPI_A_TX_PRIO no number" 'tx class A: priority "7x" is not SCHED_FIFO 1-99' AVB_NAPI_A_TX_PRIO=7x
envwith
tree 1
run napi
"$T/chrt" -f -p 71 "$(txpid 7)"
next $BOARD
run check
rc=$?
if [ "$rc" = 1 ] && grep -q "TX channel 7 (class A): pid $(txpid 7) on CPU 1, policy 1 priority 71, above milan-talker.s 70 (want it below), want CPU 1 SCHED_FIFO 68: FAIL" "$T/out"; then
	ok "check without AVB_NAPI_A_TX_PRIO: the TX thread moved above milan-talker fails"
else
	bad "check, TX thread above the talker by hand: exit $rc, output: $(out)"
fi

# --- check: the running talker's side of class A's TX thread, as configured ---
side() { # <running talker's priority> <PASS|FAIL> <TX thread's line> <VAR=value> ...: no class A traffic
	talker=$1 verdict=$2 line=$3
	shift 3
	envwith "$@"
	tree 1
	run napi || bad "check's layout ($*): napi: $(out)"
	"$T/chrt" -f -p "$talker" 11020
	run check 0
	rc=$?
	want=0
	[ "$verdict" = PASS ] || want=1
	if [ "$rc" = "$want" ] && grep -q "TX channel 7 (class A): pid $(txpid 7) on CPU 1, policy 1 $line: $verdict" "$T/out" &&
		grep -q "RX flow 2 (AVTP): .* below milan-listener.s 69, want CPU 2 SCHED_FIFO 68: PASS" "$T/out"; then
		ok "check ${*:-without settings}, milan-talker running at $talker: $verdict"
	else
		bad "check ($*), milan-talker at $talker: exit $rc, want $want, output: $(out)"
	fi
	envwith
}
side 70 PASS "priority 71, above milan-talker.s 70, want CPU 1 SCHED_FIFO 71" AVB_NAPI_A_TX_PRIO=71
side 71 FAIL "priority 71, at milan-talker.s 71 (want it above), want CPU 1 SCHED_FIFO 71" AVB_NAPI_A_TX_PRIO=71
side 72 FAIL "priority 71, below milan-talker.s 72 (want it above), want CPU 1 SCHED_FIFO 71" AVB_NAPI_A_TX_PRIO=71
side 70 PASS "priority 68, below milan-talker.s 70, want CPU 1 SCHED_FIFO 68" AVB_NAPI_A_TX_PRIO=
side 68 FAIL "priority 68, at milan-talker.s 68 (want it below), want CPU 1 SCHED_FIFO 68" AVB_NAPI_A_TX_PRIO=
side 67 FAIL "priority 68, above milan-talker.s 67 (want it below), want CPU 1 SCHED_FIFO 68" AVB_NAPI_A_TX_PRIO=
side 72 PASS "priority 71, below milan-talker.s 72, want CPU 1 SCHED_FIFO 71" AVB_NAPI_A_TX_PRIO=71 AVB_MEDIAD_PRIO=72
side 70 FAIL "priority 71, above milan-talker.s 70 (want it below), want CPU 1 SCHED_FIFO 71" AVB_NAPI_A_TX_PRIO=71 AVB_MEDIAD_PRIO=72
side 0 PASS "priority 71, above milan-talker.s 0, want CPU 1 SCHED_FIFO 71" AVB_NAPI_A_TX_PRIO=71 AVB_MEDIAD_PRIO=0

# --- AVB_MEDIAD_PRIO: the spellings milan-mediad's -P takes, and no other ---
# a spelling only the daemon read as 71 would put the talker at class A's TX
# thread's priority with the rule against it unchecked
SPELLINGS=$HERE/../../milan-linux/tests/fifo-prio.txt
taken=0 refused=0
while IFS='|' read -r verdict value _; do
	case "$verdict" in ok | no) ;; *) continue ;; esac
	envwith AVB_NAPI_A_TX_PRIO=71 "AVB_MEDIAD_PRIO='$value'"
	tree 0
	before=$(state)
	run napi
	rc=$?
	cp "$T/out" "$T/out.napi"
	if [ "$verdict" = ok ]; then
		if [ "$rc" = 0 ] && run napi-verify && grep -q "class A's TX thread wanted at 71, .* milan-talker's $value (AVB_MEDIAD_PRIO)" "$T/out"; then
			taken=$((taken + 1))
		else
			bad "AVB_MEDIAD_PRIO='$value': napi exit $rc, $(tr '\n' ' ' < "$T/out.napi"), napi-verify: $(out)"
		fi
		continue
	fi
	if [ "$rc" != 0 ] && [ "$(state)" = "$before" ] && [ "$(cat "$T/sys/class/net/eth0/threaded")" = 0 ] &&
		grep -q "FAIL CLOSED.*AVB_MEDIAD_PRIO=.* is not 0-99 in plain digits" "$T/out.napi" &&
		! run napi-verify && grep -q "FAIL  layout: AVB_MEDIAD_PRIO=" "$T/out" &&
		! run readback && grep -q "^unresolved: .*AVB_MEDIAD_PRIO=" "$T/out"; then
		refused=$((refused + 1))
	else
		bad "AVB_MEDIAD_PRIO='$value' not refused: napi exit $rc, $(tr '\n' ' ' < "$T/out.napi"), last output: $(out)"
	fi
done < "$SPELLINGS"
if [ "$taken" = "$(grep -c '^ok|' "$SPELLINGS")" ] && [ "$refused" = "$(grep -c '^no|' "$SPELLINGS")" ] && [ "$taken" -gt 0 ] && [ "$refused" -gt 0 ]; then
	ok "AVB_MEDIAD_PRIO: $taken spellings taken as their number; $refused refused by napi (no thread changed, threaded NAPI left off), napi-verify and readback"
else
	bad "AVB_MEDIAD_PRIO: $taken taken, $refused refused of $SPELLINGS"
fi
envwith
tree 0
layout_fails "class A's TX channel at 71 with AVB_MEDIAD_PRIO=71" \
	"tx class A: priority 71 (AVB_NAPI_A_TX_PRIO), milan-talker's own" AVB_MEDIAD_PRIO=71 AVB_NAPI_A_TX_PRIO=71
envwith AVB_NAPI_A_TX_PRIO=71 AVB_MEDIAD_PRIO=
tree 0
if run napi && run napi-verify && grep -q "wanted at 71, above milan-talker's 70" "$T/out"; then
	ok "AVB_MEDIAD_PRIO empty: 70, as milan-bridge.sh takes it"
else
	bad "AVB_MEDIAD_PRIO empty: $(out)"
fi
# the other priorities of the layout take the same spellings
tree 0
layout_fails "AVB_NAPI_A_TX_PRIO=071" 'tx class A: priority "071" is not SCHED_FIFO 1-99' AVB_NAPI_A_TX_PRIO=071
tree 0
layout_fails "AVB_GPTP_PRIO=+60" 'AVB_GPTP_PRIO="+60" is not SCHED_FIFO 1-99' AVB_GPTP_PRIO=+60
tree 0
layout_fails "AVB_NAPI_BE_PRIO=00" 'AVB_NAPI_BE_PRIO="00" is not 0-99' AVB_NAPI_BE_PRIO=00

# --- readback ---
tree 1
run napi
run readback
if [ "$(grep -c '^[rt]x [0-7] pid ' "$T/out")" = 16 ] && grep -q "^tx 3 pid $(txpid 3) policy 0 prio 0 cpu 0 nice 19$" "$T/out" &&
	grep -q "^tx 7 pid $(txpid 7) policy 1 prio 68 cpu 1 nice 0$" "$T/out"; then
	ok "readback: 16 rows by milan-napi's queues, with the nice value"
else
	bad "readback: output: $(out)"
fi
if grep -q "^relay napi/usb0-535 pid 700 policy 1 prio 20 cpu 0 nice 0$" "$T/out" && grep -q "^relay backlog_napi/0 pid 15 policy 1 prio 20 cpu 0 nice 0$" "$T/out"; then
	ok "readback: the relay's two threads"
else
	bad "readback, relay: output: $(out)"
fi
tree_3961 new
if ! run readback && [ "$(grep -c '^tx [0-7] unresolved (no NAPI ID)$' "$T/out")" = 8 ] && [ "$(grep -c '^rx [0-7] pid ' "$T/out")" = 8 ]; then
	ok "readback on 3.96.11's kernel: 8 RX rows, 8 TX rows unresolved, exit 1"
else
	bad "readback, unresolved: exit $?, output: $(out)"
fi
tree 1
touch "$T/napi-fails"
if ! run readback && grep -q "readback: milan-napi eth0 failed (exit 1)" "$T/out"; then
	ok "readback with milan-napi failing: said, exit 1"
else
	bad "readback, milan-napi failing: output: $(out)"
fi
# every queue, thread and relay thread, as napi-verify: each missing one fails
# readback (rows still printed) and avb-management.sh check's napi-verify
readback_fails() { # <label> <pattern>
	if ! run readback && grep -q -- "^unresolved: $2" "$T/out" && cp "$T/out" "$T/rb.out" && ! run napi-verify; then
		ok "readback and napi-verify fail: $1 ($(grep -c '^[rt]x [0-9]* ' "$T/rb.out") queue rows kept, $(grep -m1 -o -- "unresolved: $2" "$T/rb.out"))"
	else
		bad "readback, $1: output: $(out)"
	fi
}
for miss in poll backlog both omitted empty stale; do
	tree 1
	run napi
	case "$miss" in
	poll) rm -rf "$T/proc/700" ;;
	backlog) rm -rf "$T/proc/15" ;;
	both) rm -rf "$T/proc/700" "$T/proc/15" ;;
	omitted) sed -i '/^tx 6 /d' "$T/napi-rows" ;;
	empty) : > "$T/napi-rows" ;;
	stale) sed -i "s/^tx 6 .*/tx 6 napi 533 pid 700/" "$T/napi-rows" ;;
	esac
	case "$miss" in
	poll) readback_fails "usb0 up, no napi/usb0-* thread" "no napi/usb0-\\* thread" ;;
	backlog) readback_fails "usb0 up, no backlog_napi/0 thread" "no backlog_napi/0 thread" ;;
	both) readback_fails "usb0 up, neither relay thread" "no napi/usb0-\\* thread"
		grep -q "^unresolved: no backlog_napi/0 thread" "$T/rb.out" && ok "readback, neither relay thread: both named" ||
			bad "readback, neither relay thread: output: $(out)" ;;
	omitted) readback_fails "milan-napi leaving TX 6 out (15 rows)" "tx 6: milan-napi names no NAPI for it" ;;
	empty) readback_fails "milan-napi naming no queue (0 rows)" "rx 0: milan-napi names no NAPI for it" ;;
	stale) readback_fails "TX 6 named with the usb0 poll's pid" "tx 6: NAPI 533's thread, pid 700, is no napi/eth0-\\* thread" ;;
	esac
done
tree 1
run napi
rm -rf "$T/sys/class/net/usb0"
readback_fails "no usb0 with AVB_CONTROL_RELAY=yes" "no usb0: the control relay's gadget is not up"
echo AVB_CONTROL_RELAY=no >> "$T/avb.env"
if run readback && ! grep -q unresolved "$T/out"; then ok "readback, no usb0 and AVB_CONTROL_RELAY=no: exit 0"
else bad "readback, no usb0, relay not configured: output: $(out)"; fi
envwith

# --- a value holding spaces (avb.env quoted), and flexptpd in the order ---
# each would otherwise be read into the fields after it: class A's flow as
# no queue at nice 19, TX gPTP at 55 under RX MRP's 58, interactive on class
# A's CPU 2
tree 0
layout_fails "AVB_NAPI_RX_FLOW=\"- 68 2 0\" (several words)" "rx class A: AVB_NAPI_RX_FLOW or a value placed with it" \
	'AVB_NAPI_RX_FLOW="- 68 2 0"'
tree 0
layout_fails "AVB_NAPI_NETCTL_TX_CHANNEL=\"6 55 0\" with TX MRP 50" "tx gPTP: AVB_NAPI_NETCTL_TX_CHANNEL or a value placed with it" \
	'AVB_NAPI_NETCTL_TX_CHANNEL="6 55 0"' AVB_NAPI_MRP_TX_PRIO=50
tree 0
layout_fails "AVB_INTERACTIVE_RX_FLOW=\"7 1\"" "rx interactive: AVB_INTERACTIVE_RX_FLOW or a value placed with it" \
	'AVB_INTERACTIVE_RX_FLOW="7 1"'
tree 0
layout_fails "AVB_RELAY_PRIO=\"20 1\"" "relay: AVB_RELAY_PRIO or AVB_USB_NET_CPU holds a space" 'AVB_RELAY_PRIO="20 1"'
# flexptpd (gPTP) on CPU 0 above every tier below gPTP's: 3.96.11's 53 under MRP's 58 is refused
tree 0
layout_fails "flexptpd at 53 (3.96.11's AVB_GPTP_PRIO) under RX MRP's 58" \
	"flexptpd at 53 (AVB_GPTP_PRIO), not above MRP's 58 (its highest): both on CPU 0" AVB_GPTP_PRIO=53
NTX=4 tree 0
# shellcheck disable=SC2086 # one VAR=value each
envwith $STRICT4 AVB_GPTP_PRIO=56
fail_closed "STRICT-PRIO's four TX channels with flexptpd at 56, under TX MRP's 57" \
	"flexptpd at 56 (AVB_GPTP_PRIO), not above MRP's 58 (its highest)"
envwith
tree 0
layout_fails "AVB_GPTP_PRIO=\"x\"" "AVB_GPTP_PRIO=\"x\" is not SCHED_FIFO 1-99" AVB_GPTP_PRIO=x
# the shipped avb.env: flexptpd above MRP, and napi holds
g=$(sed -n 's/^AVB_GPTP_PRIO=//p' "$OVL/etc/avb/avb.env")
m=$(sed -n 's/^AVB_NAPI_MRP_PRIO=//p' "$OVL/etc/avb/avb.env")
# its TX queues: 8, or STRICT-PRIO's 4 once it composes
ntx=$(sed -n 's/^AVB_NAPI_TX_QUEUES=//p' "$OVL/etc/avb/avb.env")
NTX=${ntx:-8} tree 1
{ cat "$OVL/etc/avb/avb.env"; echo "AVB_IRQ_MATCH='8000000\\.ethernet\$'"; } > "$T/avb.env"
if [ "$g" -gt "$m" ] && run napi && run napi-verify; then
	ok "the shipped avb.env: flexptpd at $g above MRP's $m, napi and napi-verify hold"
else
	bad "the shipped avb.env: AVB_GPTP_PRIO $g, AVB_NAPI_MRP_PRIO $m; output: $(out)"
fi
envwith

# --- readback: the rows it prints are the rows it judges, in the owner's order ---
# milan-napi answering one way, then another (a netdev reconfiguration between
# two asks): readback asks once and judges what it printed
cp "$T/milan-napi" "$T/milan-napi.real"
cat > "$T/milan-napi" << EOF
#!/bin/sh
n=\$((\$(cat "$T/napi-calls" 2>/dev/null || echo 0) + 1)); echo "\$n" > "$T/napi-calls"
if [ "\$n" = 1 ] && [ -e "$T/napi-first" ]; then cat "$T/napi-first"; else exec "$T/milan-napi.real" "\$@"; fi
EOF
chmod +x "$T/milan-napi"
first() { # <label> <unresolved pattern> <sed on the rows of the first reply>
	tree 1
	run napi
	sed "$3" "$T/napi-rows" > "$T/napi-first"
	echo 0 > "$T/napi-calls"
	if ! run readback && [ "$(cat "$T/napi-calls")" = 1 ] && grep -q -- "^unresolved: $2" "$T/out"; then
		ok "readback, milan-napi's first reply $1, its second whole: asked once, the printed rows judged, exit 1 ($(grep -m1 -o -- "unresolved: $2" "$T/out"))"
	else
		bad "readback, milan-napi's first reply $1: exit, asked $(cat "$T/napi-calls") times, output: $(out)"
	fi
	rm -f "$T/napi-first"
}
first "without TX 6" "tx 6: milan-napi names no NAPI for it" '/^tx 6 /d'
first "naming pid 600 for RX 0 and RX 1" "pid 600 serves both rx 0 and rx 1" 's/^rx 1 napi \([0-9]*\) pid 601$/rx 1 napi \1 pid 600/'
mv "$T/milan-napi.real" "$T/milan-napi"
# the priorities the rows show, against the owner's order, whatever avb.env says
tree 1
run napi
"$T/chrt" -f -p 67 606
if ! run readback && grep -q "^unresolved: order: rx 5 (gPTP) at 66, not above rx 6 (MRP) at 67 (gPTP over MRP" "$T/out" &&
	[ "$(grep -c '^[rt]x [0-7] pid ' "$T/out")" = 16 ]; then
	ok "readback, RX MRP's thread moved to FIFO 67 over gPTP's 66: 16 rows kept, unresolved, exit 1"
else
	bad "readback, MRP over gPTP: output: $(out)"
fi
tree 1
run napi
thread 900 flexptpd 0 1 53 5
if ! run readback && grep -q "^unresolved: order: flexptpd (pid 900) at 53, not above rx 6 (MRP) at 58" "$T/out"; then
	ok "readback, flexptpd running at 53 under MRP's 58 on CPU 0: unresolved, exit 1"
else
	bad "readback, flexptpd under MRP: output: $(out)"
fi
"$T/chrt" -f -p 60 900
if run readback && ! grep -q unresolved "$T/out"; then
	ok "readback, flexptpd at 60: exit 0"
else
	bad "readback, flexptpd at 60: output: $(out)"
fi
# gPTP at 55 by avb.env and by the thread, MRP at 58: the layout does not hold
tree 1
run napi
"$T/chrt" -f -p 55 605
envwith AVB_NAPI_NETCTL_PRIO=55
if ! run readback && grep -q "^unresolved: layout: rx: MRP at 58, not below gPTP's 55" "$T/out"; then
	ok "readback, gPTP at 55 in avb.env and in its thread, MRP at 58: unresolved (the layout), exit 1"
else
	bad "readback, gPTP 55 profile: output: $(out)"
fi
envwith

# --- AVB_LOOPS: the talker loop's RX flow at class A's priority, one owner ---
# class A on TX3 (the shipped avb.env's), the talker's socket on RX flow 3
# (AVB_XSK 3,2): with the loops both class A threads and the talker's flow on
# CPU 0 at 68; TX7 the best effort's
LOOPS_WANT="600=0/0/19@0 601=0/0/19@0 602=1/68/0@0 603=1/68/0@0 604=1/39/0@0 605=1/66/0@0 606=1/58/0@0 607=1/2/0@0 "
LOOPS_WANT="$LOOPS_WANT$(txpid 0)=0/0/19@0 $(txpid 1)=1/2/0@0 $(txpid 2)=0/0/19@0 $(txpid 3)=1/68/0@0 "
LOOPS_WANT="$LOOPS_WANT$(txpid 4)=1/39/0@0 $(txpid 5)=1/58/0@0 $(txpid 6)=1/66/0@0 $(txpid 7)=0/0/19@0 "
MAPF=$T/sys/module/ti_am65_cpsw_nuss/parameters/combined_napi_flows
loops_tree() { # [combined-napi flag] [map]: the tree, the driver's flag and map as found at boot
	tree 1
	mkdir -p "${MAPF%/*}"
	echo "${2:-4,6,5,2,-1,-1,-1,-1}" > "$MAPF"
	echo "${1:-off}" > "$T/combined-napi"
}
loops_tree
envwith AVB_LOOPS=1 AVB_XSK=3,2 AVB_NAPI_TX_CHANNEL=3
if run napi && [ "$(state)" = "$LOOPS_WANT" ] &&
	grep -q "NAPI thread 603 (rx 3, NAPI 522, class A talker loop) on CPU 0, SCHED_FIFO 68" "$T/out"; then
	ok "AVB_LOOPS napi: the talker loop's RX flow 3 at class A's 68 on CPU 0, beside RX2 and TX3 (68, CPU 0)"
else
	bad "AVB_LOOPS napi: exit $?, state $(state), want $LOOPS_WANT, output: $(out)"
fi
if run napi-verify && grep -q 'napi-verify: PASS' "$T/out" &&
	grep -q "ok    eth0 rx 3 NAPI 522 (class A talker loop) pid 603: SCHED_FIFO prio 68 nice 0 CPU 0 cgroup /; want SCHED_FIFO 68 CPU 0 cgroup /" "$T/out" &&
	grep -q "info  combined-napi off: each TX channel by its own NAPI" "$T/out"; then
	ok "AVB_LOOPS napi-verify after napi, combined-napi off (before milan-mediad -Z): PASS, RX flow 3 wanted at 68"
else
	bad "AVB_LOOPS napi-verify, combined-napi off: exit $?, output: $(out)"
fi
echo on > "$T/combined-napi"
echo "-1,-1,-1,3,-1,-1,-1,-1" > "$MAPF"
if run napi-verify && grep -q 'napi-verify: PASS' "$T/out" &&
	grep -q "ok    combined-napi -1,-1,-1,3,-1,-1,-1,-1: tx 3 served by rx 3's NAPI, the talker loop's (above)" "$T/out"; then
	ok "AVB_LOOPS napi-verify, combined-napi on as milan-mediad -Z sets it (TX3 by RX flow 3's NAPI): PASS"
else
	bad "AVB_LOOPS napi-verify, combined-napi on, map -1,-1,-1,3: exit $?, output: $(out)"
fi
if run readback && ! grep -q 'unresolved\|order:' "$T/out" &&
	grep -q "^rx 3 pid 603 policy 1 prio 68 cpu 0 nice 0$" "$T/out"; then
	ok "AVB_LOOPS readback: RX flow 3's row at 68 in class A's tier, nothing out of the owner's order"
else
	bad "AVB_LOOPS readback: exit $?, output: $(out)"
fi
echo "4,6,5,2,-1,-1,-1,-1" > "$MAPF"
verify_fails "combined-napi on with a map other than the talker loop's (TX0 by RX flow 4, ...)" \
	"combined-napi 4,6,5,2,-1,-1,-1,-1: tx 0 served by rx 4's NAPI, not class A's tx 3 by the talker loop's rx 3 (AVB_XSK)"
echo off > "$T/combined-napi"
# fix2's boot loop, both ways: its milan-mediad put the talker's NAPI thread
# back to SCHED_OTHER at its stop, and raised it to 68 while the plan wanted
# the best effort there
"$T/chrt" -o -p 0 603
"$T/renice" 19 -p 603
verify_fails "AVB_LOOPS, the talker loop's RX flow left SCHED_OTHER nice 19" \
	"FAIL  eth0 rx 3 NAPI 522 (class A talker loop) pid 603: SCHED_OTHER prio 0 nice 19 CPU 0 cgroup /; want SCHED_FIFO 68 CPU 0"
envwith AVB_XSK=3,2 AVB_NAPI_TX_CHANNEL=3
run napi
"$T/chrt" -f -p 68 603
verify_fails "no AVB_LOOPS, RX flow 3 raised to FIFO 68 by another owner (fix2's late port check)" \
	"FAIL  eth0 rx 3 NAPI 522 (best effort) pid 603: SCHED_FIFO prio 68 nice 19 CPU 0 cgroup /; want SCHED_OTHER nice 19 CPU 0"
# AVB_XSK alone (no AVB_LOOPS): the layout as without it
loops_tree
envwith AVB_NAPI_TX_CHANNEL=3
run napi
plain=$(state)
loops_tree
envwith AVB_XSK=3,2 AVB_NAPI_TX_CHANNEL=3
if run napi && [ "$(state)" = "$plain" ] && run napi-verify && ! grep -q 'combined-napi\|talker loop' "$T/out"; then
	ok "AVB_XSK without AVB_LOOPS: the same placement as without it, RX flow 3 the best effort's, no combined-napi line"
else
	bad "AVB_XSK without AVB_LOOPS: state $(state), want $plain, output: $(out)"
fi
# AVB_XSK unset: milan-bridge.sh's 3,2
loops_tree
envwith AVB_LOOPS=1 AVB_NAPI_TX_CHANNEL=3
if run napi && [ "$(state)" = "$LOOPS_WANT" ]; then
	ok "AVB_LOOPS with AVB_XSK unset: milan-bridge.sh's 3,2, RX flow 3 at 68"
else
	bad "AVB_LOOPS, AVB_XSK unset: exit $?, state $(state), output: $(out)"
fi
loops_tree
layout_fails "AVB_LOOPS with AVB_XSK empty" "rx talker loop: no queue (AVB_XSK empty), a role AVB_LOOPS needs" \
	AVB_LOOPS=1 AVB_XSK= AVB_NAPI_TX_CHANNEL=3
layout_fails "AVB_LOOPS, AVB_XSK not a number" 'rx talker loop: AVB_XSK="x,..." is no queue number' \
	AVB_LOOPS=1 AVB_XSK=x,2 AVB_NAPI_TX_CHANNEL=3
layout_fails "AVB_LOOPS, AVB_XSK past the RX flows" "rx talker loop: AVB_XSK=9,..., but eth0 has 8 rx queues" \
	AVB_LOOPS=1 AVB_XSK=9,2 AVB_NAPI_TX_CHANNEL=3
layout_fails "AVB_LOOPS, AVB_XSK on interactive's RX flow 7" "rx 7: named by two roles, interactive and the talker loop (AVB_XSK)" \
	AVB_LOOPS=1 AVB_XSK=7,2
rm -f "$T/combined-napi"
envwith

# --- S95avb: no stack when napi fails ---
mkdir -p "$T/sbin"
echo 1 > "$T/sys/class/net/eth0/avb_open_id"
for s in ip avb-cgroup.sh avb-shaper.sh avb-prio.sh avb-link.sh avb-gptp.sh; do
	printf '#!/bin/sh\necho "%s $*" >> "%s/s95.log"\n' "$s" "$T" > "$T/sbin/$s"
done
printf '#!/bin/sh\necho "avb-irq.sh $*" >> "%s/s95.log"\n[ "$1" != napi ] || exit "$(cat %s/napi-rc)"\n[ "$1" != pin ] || exit "$(cat %s/pin-rc)"\n' "$T" "$T" "$T" > "$T/sbin/avb-irq.sh"
echo 0 > "$T/pin-rc"
chmod +x "$T/sbin"/*
printf '%s\n' AVB_INTERFACE=eth0 AVB_STACK=none AVB_ALLMULTI=no AVB_PRIO=yes > "$T/s95.env"
sed -e "s|/sys/class/net/|$T/sys/class/net/|g" -e "s|/run/avb.boot|$T/avb.boot|g" -e "s|/usr/sbin/|$T/sbin/|g" -e "s|^ENV_FILE=/etc/avb/avb.env|ENV_FILE=$T/s95.env|" "$OVL/etc/init.d/S95avb" > "$T/S95avb"
echo 1 > "$T/napi-rc"
: > "$T/s95.log"
if ! env PATH="$T/sbin:$PATH" sh "$T/S95avb" start > "$T/out" 2>&1 && grep -q '^avb-irq.sh napi$' "$T/s95.log" && ! grep -q '^avb-gptp.sh' "$T/s95.log" &&
	grep -q 'NAPI threads not placed' "$T/out"; then
	ok "S95avb start: napi fails, no gPTP and no stack, exit non-zero"
else
	bad "S95avb start with napi failing: log $(tr '\n' ';' < "$T/s95.log"), output: $(out)"
fi
echo 0 > "$T/napi-rc"
rm -f "$T/avb.boot"
: > "$T/s95.log"
if env PATH="$T/sbin:$PATH" sh "$T/S95avb" start > "$T/out" 2>&1 && grep -q '^avb-gptp.sh start$' "$T/s95.log"; then
	ok "S95avb start: napi holds, gPTP starts"
else
	bad "S95avb start with napi holding: log $(tr '\n' ';' < "$T/s95.log"), output: $(out)"
fi
echo 1 > "$T/pin-rc"
: > "$T/s95.log"
if ! env PATH="$T/sbin:$PATH" sh "$T/S95avb" start > "$T/out" 2>&1 && grep -q '^avb-irq.sh pin$' "$T/s95.log" && ! grep -q '^avb-shaper.sh\|^avb-gptp.sh\|^avb-irq.sh napi' "$T/s95.log" &&
	grep -q "usb0's control relay not placed (avb-irq.sh pin): no AVB stack" "$T/out"; then
	ok "S95avb start: pin fails (usb0's relay not placed), no shaper, no gPTP and no stack, exit non-zero"
else
	bad "S95avb start with pin failing: log $(tr '\n' ';' < "$T/s95.log"), output: $(out)"
fi
echo 0 > "$T/pin-rc"

# KEEP_OUT=<prefix>: keep the outputs a reader would see (napi failing closed
# on 3.96.11's tree and its log line, napi and napi-verify with the TX NAPI ID patch)
if [ -n "${KEEP_OUT:-}" ]; then
	tree_3961 old
	run napi
	cp "$T/out" "$KEEP_OUT.failclosed"
	cp "$T/syslog" "$KEEP_OUT.syslog"
	tree 1 zero
	run napi
	cp "$T/out" "$KEEP_OUT.napi"
	run napi-verify
	cp "$T/out" "$KEEP_OUT.verify"
fi
[ "$FAILS" -eq 0 ] && exit 0 || exit 1
