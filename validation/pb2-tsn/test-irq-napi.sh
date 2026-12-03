#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Host test of avb-irq.sh's napi and check steps, on procfs and sysfs trees of
# their own laid out as the bridge's with its streams up: six RX flows' NAPI
# threads (napi/eth0-519 .. -524, flow 2's on CPU 2), the four TX channels'
# (all napi/eth0-0, channel 3's the lowest pid, as threaded NAPI makes them),
# milan-talker at SCHED_FIFO 70 and milan-listener at 69. taskset and chrt
# write the tree; milan-napi prints the board's lines; the check's sleep moves
# the tree on by one 5 s sample of the board (12-02 06:59, bundle 6z, its
# class A channel's counts moved to channel 3, avb-shaper.sh's in the traffic order).
#
# - napi: channel 3's thread on CPU 1 and flow 2's on CPU 2, every other NAPI
#   thread on CPU 0; each at its traffic's priority (docs/traffic-priority.md):
#   class A's two and gPTP/MRP's (flow 5, channel 2) at SCHED_FIFO 59,
#   ATDECC's (flow 4, channel 1) at 39, the best effort's (flows 0, 1, 3,
#   channel 0) at 1; found on, threaded NAPI goes off and on again first.
# - check after napi: PASS, exit 0.
# - check fails (exit 1) on each misplacement: the class A thread on CPU 0;
#   the busy TX thread not the one napi takes for channel 1 (the pid order
#   flipped); flow 2's thread off CPU 2; the NAPI priority above the talker's.
# - check with no class A interrupt in the window: exit 2.
#
# usage: test-irq-napi.sh [path to avb-irq.sh]
# Exit 0 = pass, 1 = fail.

set -u

HERE=$(cd "$(dirname "$0")" && pwd)
IRQ=${1:-$HERE/../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-irq.sh}
T=$(mktemp -d) && [ -n "$T" ] && [ -d "$T" ] || { echo "$0: no temporary directory (mktemp): not run" >&2; exit 1; }
trap 'rm -rf "$T"' EXIT INT TERM
FAILS=0

ok()  { echo "  ok    $*"; }
bad() { echo "  FAIL  $*"; FAILS=$((FAILS + 1)); }

# <tid> <comm> <cpus> <policy> <priority> <voluntary switches> [process pid]
thread() {
	d=$T/proc/${7:-$1}
	mkdir -p "$d/task/$1"
	[ -e "$d/comm" ] || echo "$2" > "$d/comm"
	echo "$2" > "$d/task/$1/comm"
	z="0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0"
	# fields 4 .. 38, then 39 the CPU, 40 the real-time priority, 41 the policy
	echo "$1 ($2) S $z 0 $5 $4 0 0 0 0 0 0 0 0 0 0 0" > "$d/task/$1/stat"
	printf 'Name:\t%s\nCpus_allowed_list:\t%s\nvoluntary_ctxt_switches:\t%s\n' "$2" "$3" "$6" > "$d/task/$1/status"
}

# <tx0> <tx1> <tx2> <tx3> <rx1> <rx2>: the DMA channels' interrupt counts, on CPU 0
irqs() {
	{
		echo "           CPU0       CPU1       CPU2       CPU3"
		echo " 289:      43977          0     839613          0    GICv3 134 Level     8000000.ethernet"
		echo " 333: $1 0 0 0 MSI-INTA 1970707 Level 8000000.ethernet-tx0"
		echo " 341: $2 0 0 0 MSI-INTA 1970715 Level 8000000.ethernet-tx1"
		echo " 349: $3 0 0 0 MSI-INTA 1970723 Level 8000000.ethernet-tx2"
		echo " 357: $4 0 0 0 MSI-INTA 1970731 Level 8000000.ethernet-tx3"
		echo " 423: 4 0 0 0 MSI-INTA 1971731 Level 8000000.ethernet-rx0"
		echo " 424: $5 0 0 0 MSI-INTA 1971732 Level 8000000.ethernet-rx1"
		echo " 425: $6 0 0 0 MSI-INTA 1971733 Level 8000000.ethernet-rx2"
		echo " 291:          0          0          0     812345     GICv3 258 Level     dwc3"
	} > "$T/proc/interrupts"
}

# the bridge's threads before napi: every NAPI thread as the kernel makes it,
# on any CPU at SCHED_OTHER; [threaded NAPI: 0 or 1]
tree() {
	rm -rf "$T/proc" "$T/sys"
	mkdir -p "$T/proc" "$T/sys/class/net/eth0/queues/tx-0" "$T/sys/class/net/eth0/queues/tx-1" \
		"$T/sys/class/net/eth0/queues/tx-2" "$T/sys/class/net/eth0/queues/tx-3"
	echo "${1:-0}" > "$T/sys/class/net/eth0/threaded"
	n=524
	for p in 589 590 591 592 593 594; do
		thread $p napi/eth0-$n 0-3 0 0 2
		n=$((n - 1))
	done
	for p in 595 596 597 598; do thread $p napi/eth0-0 0-3 0 0 2; done
	thread 11020 milan-talker 1 1 70 4349248 11016
	thread 11023 milan-listener 2 1 69 4986590 11016
	irqs 7229058 3 2 4278972 6800229 10722752
	rm -f "$T/next"
}

# the field of a status or stat line of <tid>
allowed() { sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' "$T"/proc/*/task/"$1"/status; }
prio() { sed 's/^.*) //' "$T"/proc/*/task/"$1"/stat | awk '{ print $39 "/" $38 }'; }

# the next sample's change: <tid> <wakes added> ...; the interrupts as irqs
next() { echo "$*" > "$T/next"; }

cat > "$T/taskset" << EOF
#!/bin/sh
# taskset -pc CPU PID
f=\$(ls "$T"/proc/*/task/"\$3"/status)
sed -i "s/^Cpus_allowed_list:.*/Cpus_allowed_list:\t\$2/" "\$f"
EOF
cat > "$T/chrt" << EOF
#!/bin/sh
# chrt -f -p PRIO PID
f=\$(ls "$T"/proc/*/task/"\$4"/stat)
awk -v p="\$3" '{ \$40 = p; \$41 = 1; print }' "\$f" > "\$f.new" && mv "\$f.new" "\$f"
EOF
cat > "$T/milan-napi" << 'EOF'
#!/bin/sh
echo "rx 0 napi 519 pid 594"
echo "rx 1 napi 520 pid 593"
echo "rx 2 napi 521 pid 592"
echo "rx 3 napi 522 pid 591"
echo "rx 4 napi 523 pid 590"
echo "rx 5 napi 524 pid 589"
EOF
# the check's sleep: the tree moves on by "$T/next" (tid wakes ... | tx0 tx1 tx2 tx3 rx1 rx2)
cat > "$T/sleep" << EOF
#!/bin/sh
[ -r "$T/next" ] || exit 0
set -- \$(cat "$T/next")
while [ "\$1" != "|" ]; do
	f=\$(ls "$T"/proc/*/task/"\$1"/status)
	v=\$(sed -n 's/^voluntary_ctxt_switches:[[:space:]]*//p' "\$f")
	sed -i "s/^voluntary_ctxt_switches:.*/voluntary_ctxt_switches:\t\$((v + \$2))/" "\$f"
	shift 2
done
shift
awk -v a="\$1" -v b="\$2" -v c="\$3" -v d="\$4" -v e="\$5" -v f="\$6" '
	/ethernet-tx0\$/ { \$2 += a } /ethernet-tx1\$/ { \$2 += b } /ethernet-tx2\$/ { \$2 += c }
	/ethernet-tx3\$/ { \$2 += d } /ethernet-rx1\$/ { \$2 += e } /ethernet-rx2\$/ { \$2 += f }
	{ print }' "$T/proc/interrupts" > "$T/proc/interrupts.new" && mv "$T/proc/interrupts.new" "$T/proc/interrupts"
rm -f "$T/next"
EOF
chmod +x "$T/taskset" "$T/chrt" "$T/milan-napi" "$T/sleep"
printf '%s\n' "AVB_IRQ_MATCH='8000000\\.ethernet\$'" AVB_RT_CPU=1 AVB_RX_CPU=2 AVB_NAPI_PRIO=59 \
	AVB_NAPI_TX_CHANNEL=3 AVB_NAPI_RX_FLOW=2 AVB_NAPI_NETCTL_TX_CHANNEL=2 \
	AVB_NAPI_AVDECC_TX_CHANNEL=1 AVB_NAPI_NETCTL_PRIO=59 AVB_NAPI_INTERACTIVE_PRIO=39 > "$T/avb.env"
run() { # <step> [args]: its exit code, its output in $T/out
	AVB_ENV="$T/avb.env" AVB_PROC="$T/proc" AVB_SYSFS="$T/sys" AVB_CHRT="$T/chrt" AVB_TASKSET="$T/taskset" \
		AVB_NAPI_LIST="$T/milan-napi" AVB_SLEEP="$T/sleep" sh "$IRQ" "$@" > "$T/out" 2>&1
}
out() { tr '\n' ' ' < "$T/out"; }
# the board's sample, 12-02 06:59, class A on channel 3: its thread (595) wakes
# with tx3's interrupts, channel 0's (598) with tx0's, flow 2's (592) with rx2's
BOARD="595 40012 598 18 592 39177 11020 39990 11023 39850 | 18 0 0 39000 1 39356"

# "<pid>=<policy>/<priority>" of every NAPI thread: TX channels 3 2 1 0, RX flows 0 .. 5
prios() { for p in 595 596 597 598 594 593 592 591 590 589; do printf '%s=%s ' "$p" "$(prio $p)"; done; }
WANT="595=1/59 596=1/59 597=1/39 598=1/1 594=1/1 593=1/1 592=1/59 591=1/1 590=1/39 589=1/59 "

tree
if run napi && [ "$(allowed 595)" = 1 ] && [ "$(allowed 592)" = 2 ] &&
	[ "$(allowed 596)$(allowed 597)$(allowed 598)$(allowed 589)$(allowed 590)$(allowed 591)$(allowed 593)$(allowed 594)" = 00000000 ] &&
	[ "$(prios)" = "$WANT" ] &&
	[ "$(cat "$T/sys/class/net/eth0/threaded")" = 1 ] && ! grep -q 'off and on' "$T/out"; then
	ok "napi: TX channel 3's thread (595) on CPU 1, RX flow 2's (592) on CPU 2, the rest on CPU 0;" \
		"class A and gPTP/MRP at 59, ATDECC at 39, best effort at 1"
else
	bad "napi: exit $?, 595 $(allowed 595) 592 $(allowed 592), priorities $(prios), want $WANT, output: $(out)"
fi

tree 1
if run napi && grep -q 'threaded NAPI off and on again' "$T/out" && [ "$(cat "$T/sys/class/net/eth0/threaded")" = 1 ] &&
	[ "$(allowed 595)" = 1 ]; then
	ok "napi with threaded NAPI found on: off and on again, so every thread is made anew in the NAPI list's order"
else
	bad "napi with threaded NAPI found on: exit $?, threaded $(cat "$T/sys/class/net/eth0/threaded"), output: $(out)"
fi

tree
run napi
next $BOARD
if run check && grep -q 'TX channel 3 (class A): pid 595 on CPU 1.*below milan-talker.s 70.*PASS' "$T/out" &&
	grep -q 'RX flow 2 (AVTP): pid 592 on CPU 2.*below milan-listener.s 69.*PASS' "$T/out"; then
	ok "check after napi, the board's sample: the class A thread on CPU 1 and flow 2's on CPU 2, below the media threads"
else
	bad "check after napi: exit $?, output: $(out)"
fi

tree
run napi
"$T/taskset" -pc 0 595 && "$T/taskset" -pc 1 596
next $BOARD
run check
rc=$?
if [ "$rc" = 1 ] && grep -q 'TX channel 3 (class A): pid 595 on CPU 0.*FAIL' "$T/out"; then
	ok "check: the class A thread on CPU 0 fails"
else
	bad "check, the class A thread on CPU 0: exit $rc, output: $(out)"
fi

tree
run napi
# the pid order flipped (a TX channel count changed under threaded NAPI): the busy thread is 596
next 595 18 596 40012 592 39177 11020 39990 11023 39850 "|" 18 0 0 39000 1 39356
run check
rc=$?
if [ "$rc" = 1 ] && grep -q "TX channel 3's thread is pid 596, but napi takes pid 595 for it: FAIL" "$T/out"; then
	ok "check: a busy class A thread that is not the one napi pinned fails"
else
	bad "check, the pid order flipped: exit $rc, output: $(out)"
fi

tree
run napi
"$T/taskset" -pc 0 592
next $BOARD
run check
rc=$?
if [ "$rc" = 1 ] && grep -q 'RX flow 2 (AVTP): pid 592 on CPU 0.*FAIL' "$T/out"; then
	ok "check: flow 2's thread off CPU 2 fails"
else
	bad "check, flow 2's thread on CPU 0: exit $rc, output: $(out)"
fi

tree
run napi
"$T/chrt" -f -p 71 595
next $BOARD
run check
rc=$?
if [ "$rc" = 1 ] && grep -q 'TX channel 3 (class A): pid 595 on CPU 1, policy 1 priority 71.*FAIL' "$T/out"; then
	ok "check: the class A thread above the talker's priority fails"
else
	bad "check, the class A thread at 71: exit $rc, output: $(out)"
fi

tree
run napi
next 595 3 598 18 592 39177 "|" 18 0 0 0 1 39356
run check
rc=$?
if [ "$rc" = 2 ] && grep -q 'no interrupt of TX channel 3' "$T/out"; then
	ok "check: no class A interrupt in the window, nothing to tell: exit 2"
else
	bad "check, no class A traffic: exit $rc, output: $(out)"
fi

[ "$FAILS" -eq 0 ] && exit 0 || exit 1
