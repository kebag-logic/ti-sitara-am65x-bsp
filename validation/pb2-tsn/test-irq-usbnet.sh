#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Host test of avb-irq.sh's usbnet step (check F5.6), on sysfs and procfs trees
# of its own: the gadget's network interface, usb0 with two RX queues
# unsteered as the kernel creates them, is received on AVB_USB_NET_CPU, every
# queue's rps_cpus that CPU's mask alone, and its NAPI poll's thread
# (napi/usb0-0, ncm-patches/0003, made on CPUs 0-3) is placed on that CPU,
# eth0's NAPI thread left as it is; "pin", as S99usb_gadgets runs it once the
# gadget is up, does it too; threaded NAPI found off is turned on; a kernel
# without the poll (threaded NAPI refused) fails the step, its receive still
# steered; threaded NAPI with no thread fails it; and "pin" before the gadget
# is up (S95avb) has nothing to steer and does not fail. The interrupt
# patterns match none of the tree's interrupts, so it changes none. The
# relay's threads, usb0's poll and the backlog thread of AVB_USB_NET_CPU (not
# another CPU's, not eth0's), go to SCHED_FIFO AVB_RELAY_PRIO (20; chrt
# faked); AVB_RELAY_PRIO=0 puts them at SCHED_OTHER (chrt -o), as it says,
# instead of leaving them at the priority they have. Once the gadget is up,
# usbnet is all or nothing: without the backlog thread it changes nothing; on
# any refusal later (rps_cpus, threaded NAPI, a thread's CPU or priority) the
# RX queues' rps_cpus, threaded NAPI and the threads there before go back as
# they were (read back), daemon.err says so, and usbnet and pin exit 1.
# Each outcome is recorded for S99bootgood (AVB_RUN_DIR/relay): placed, or
# deferred before the gadget is up; a refusal is recorded "refused" and calls
# S95avb nostack (AVB_S95, a stand-in here) once, so a late one, at
# S99usb_gadgets, still stops gPTP and the bridge (test-relay-late.sh).
#
# usage: test-irq-usbnet.sh [path to avb-irq.sh]
# Exit 0 = pass, 1 = fail.

set -u

HERE=$(cd "$(dirname "$0")" && pwd)
IRQ=${1:-$HERE/../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-irq.sh}
T=$(mktemp -d) && [ -n "$T" ] && [ -d "$T" ] || { echo "$0: no temporary directory (mktemp): not run" >&2; exit 1; }
trap 'rm -rf "$T"' EXIT INT TERM
FAILS=0

ok()  { echo "  ok    $*"; }
bad() { echo "  FAIL  $*"; FAILS=$((FAILS + 1)); }

# <pid> <comm> [policy] [priority]: a kernel thread on CPUs 0-3 (stat: the
# policy in field 41, the real-time priority in 40, the nice in 19)
thread() {
	mkdir -p "$T/proc/$1"
	echo "$2" > "$T/proc/$1/comm"
	printf 'Name:\t%s\nCpus_allowed_list:\t0-3\n' "$2" > "$T/proc/$1/status"
	printf '%s (%s) S' "$1" "$2" > "$T/proc/$1/stat"
	for f in $(seq 4 52); do
		case $f in 40) printf ' %s' "${4:-0}" ;; 41) printf ' %s' "${3:-0}" ;; *) printf ' 0' ;; esac
	done >> "$T/proc/$1/stat"
	echo >> "$T/proc/$1/stat"
}
# [threaded: 0, 1, or "refused" for a kernel without the poll] [no thread]
tree() {
	rm -rf "$T/sys" "$T/proc"
	for q in rx-0 rx-1; do
		mkdir -p "$T/sys/class/net/usb0/queues/$q" && echo 0 > "$T/sys/class/net/usb0/queues/$q/rps_cpus"
	done
	case "${1:-1}" in
	refused) mkdir "$T/sys/class/net/usb0/threaded" ;;
	*) echo "${1:-1}" > "$T/sys/class/net/usb0/threaded" ;;
	esac
	mkdir -p "$T/proc"
	echo "           CPU0       CPU1       CPU2       CPU3" > "$T/proc/interrupts"
	[ -n "${2:-}" ] || thread 700 napi/usb0-0
	thread 701 napi/eth0-0
	thread 702 backlog_napi/0 1 50
	thread 703 backlog_napi/2 1 50
	: > "$T/chrt.log"
	rm -f "$T/taskset-refuses" "$T/chrt-refuses" "$T/run/relay" "$T/s95.log"
}
# "<policy>/<priority>/<nice> <cpus>" of a pid
state() { echo "$(awk '{ print $41 "/" $40 "/" $19 }' "$T/proc/$1/stat") $(allowed "$1")"; }
cat > "$T/taskset" << EOF
#!/bin/sh
# taskset -pc CPU PID; refuses CPU for a "CPU PID" line in taskset-refuses
grep -qx "\$2 \$3" "$T/taskset-refuses" 2>/dev/null && exit 1
sed -i "s/^Cpus_allowed_list:.*/Cpus_allowed_list:\t\$2/" "$T/proc/\$3/status"
EOF
cat > "$T/chrt" << EOF
#!/bin/sh
# chrt -f|-r|-o|-b|-i -p PRIO PID, into stat's fields 41 and 40; refuses a pid
# in chrt-refuses
grep -qx "\$4" "$T/chrt-refuses" 2>/dev/null && exit 1
echo "\$3 \$4" >> "$T/chrt.log"
case "\$1" in -f) pol=1 ;; -r) pol=2 ;; -o) pol=0 ;; -b) pol=3 ;; -i) pol=5 ;; *) exit 2 ;; esac
s=\$(awk -v pr="\$3" -v pol="\$pol" '{ \$40 = pr; \$41 = pol; print }' "$T/proc/\$4/stat")
echo "\$s" > "$T/proc/\$4/stat"
EOF
cat > "$T/renice" << EOF
#!/bin/sh
# renice NICE -p PID, absolute, into stat's field 19
s=\$(awk -v n="\$1" '{ \$19 = n; print }' "$T/proc/\$3/stat")
echo "\$s" > "$T/proc/\$3/stat"
EOF
cat > "$T/logger" << EOF
#!/bin/sh
echo "\$*" >> "$T/syslog"
EOF
cat > "$T/S95avb" << EOF
#!/bin/sh
echo "\$*" >> "$T/s95.log"
EOF
chmod +x "$T/taskset" "$T/chrt" "$T/renice" "$T/logger" "$T/S95avb"
relay() { cat "$T/run/relay" 2>/dev/null; }
s95() { tr '\n' '|' 2>/dev/null < "$T/s95.log"; }
raised() { sort "$T/chrt.log" | tr '\n' ' ' | sed 's/ $//'; }
rps() { echo "$(cat "$T/sys/class/net/usb0/queues/rx-0/rps_cpus") $(cat "$T/sys/class/net/usb0/queues/rx-1/rps_cpus")"; }
allowed() { sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' "$T/proc/$1/status"; }
threaded() { cat "$T/sys/class/net/usb0/threaded" 2>/dev/null; }
run() { # <env file> <step>: its exit code, its output in $T/out
	: > "$T/syslog"
	AVB_ENV="$1" AVB_SYSFS="$T/sys" AVB_PROC="$T/proc" AVB_TASKSET="$T/taskset" AVB_CHRT="$T/chrt" \
		AVB_RENICE="$T/renice" AVB_LOGGER="$T/logger" AVB_RUN_DIR="$T/run" AVB_S95="$T/S95avb" \
		sh "$IRQ" "$2" > "$T/out" 2>&1
}
show() { sed 's/^/        /' "$T/out"; }
printf '%s\n' "AVB_IRQ_MATCH='^no interrupt of this test\$'" "AVB_USB_IRQ_MATCH='^no interrupt of this test\$'" \
	"AVB_USB_IRQ_PRIO_MATCH='^no interrupt of this test\$'" "AVB_MMC_IRQ_MATCH='^no interrupt of this test\$'" \
	AVB_USB_NET=usb0 AVB_USB_NET_CPU=0 > "$T/avb.env"
sed 's/^AVB_USB_NET_CPU=0$/AVB_USB_NET_CPU=2/' "$T/avb.env" > "$T/avb2.env"
{ cat "$T/avb.env"; echo AVB_RELAY_PRIO=0; } > "$T/avb0.env"

tree
run "$T/avb.env" usbnet; r=$?
if [ "$r" -eq 0 ] && [ "$(raised)" = "20 700 20 702" ]; then
	ok "usbnet: napi/usb0-0 and backlog_napi/0 at SCHED_FIFO 20, eth0's and CPU 2's backlog left"
else bad "usbnet, relay threads: exit $r, chrt calls '$(raised)', want '20 700 20 702'"; show; fi

tree
run "$T/avb2.env" usbnet; r=$?
if [ "$r" -eq 0 ] && [ "$(raised)" = "20 700 20 703" ]; then
	ok "usbnet, AVB_USB_NET_CPU=2: napi/usb0-0 and backlog_napi/2 at SCHED_FIFO 20"
else bad "usbnet, AVB_USB_NET_CPU=2, relay threads: exit $r, chrt calls '$(raised)', want '20 700 20 703'"; show; fi

tree
run "$T/avb0.env" usbnet; r=$?
if [ "$r" -eq 0 ] && [ "$(raised)" = "0 700 0 702" ] && grep -q "napi/usb0-0 (700) at SCHED_OTHER, time-shared" "$T/out"; then
	ok "usbnet, AVB_RELAY_PRIO=0: napi/usb0-0 and backlog_napi/0 put at SCHED_OTHER (chrt -o), not left as they were"
else bad "usbnet, AVB_RELAY_PRIO=0: exit $r, chrt calls '$(raised)'"; show; fi

tree
run "$T/avb.env" usbnet; r=$?
if [ "$r" -eq 0 ] && [ "$(rps)" = "1 1" ] && [ "$(allowed 700)" = 0 ] && [ "$(allowed 701)" = 0-3 ]; then
	ok "usbnet: rx-0 and rx-1 rps_cpus 1 (CPU 0), napi/usb0-0 on CPU 0, napi/eth0-0 left on 0-3"
else bad "usbnet: exit $r, rps_cpus $(rps), napi/usb0-0 on $(allowed 700), napi/eth0-0 on $(allowed 701);" \
	"want 0, 1 1, 0, 0-3"; show; fi

tree
run "$T/avb.env" pin; r=$?
if [ "$r" -eq 0 ] && [ "$(rps)" = "1 1" ] && [ "$(allowed 700)" = 0 ]; then ok "pin, once the gadget is up: rps_cpus 1 1, napi/usb0-0 on CPU 0"
else bad "pin: exit $r, rps_cpus $(rps), napi/usb0-0 on $(allowed 700); want 0, 1 1, 0"; show; fi
if [ "$r" -eq 0 ] && [ "$(relay)" = placed ] && [ "$(s95)" = "" ]; then ok "pin, the relay placed: recorded placed, S95avb not called"
else bad "pin, the relay placed: exit $r, recorded '$(relay)', S95avb called '$(s95)'; want 0, placed, none"; fi

tree
run "$T/avb2.env" usbnet; r=$?
if [ "$r" -eq 0 ] && [ "$(rps)" = "4 4" ] && [ "$(allowed 700)" = 2 ]; then ok "usbnet, AVB_USB_NET_CPU=2: rps_cpus 4 4, napi/usb0-0 on CPU 2"
else bad "usbnet, AVB_USB_NET_CPU=2: exit $r, rps_cpus $(rps), napi/usb0-0 on $(allowed 700); want 0, 4 4, 2"; show; fi

tree 0
run "$T/avb.env" usbnet; r=$?
if [ "$r" -eq 0 ] && [ "$(threaded)" = 1 ] && [ "$(allowed 700)" = 0 ] && grep -q "threaded NAPI on" "$T/out"; then
	ok "usbnet, threaded NAPI found off: turned on, napi/usb0-0 on CPU 0"
else bad "usbnet, threaded NAPI found off: exit $r, threaded $(threaded), napi/usb0-0 on $(allowed 700); want 0, 1, 0"; show; fi

tree refused x
run "$T/avb.env" usbnet; r=$?
if [ "$r" -eq 1 ] && [ "$(rps)" = "0 0" ] && grep -q "no NAPI poll (u_ether without ncm-patches/0003)" "$T/out" &&
	grep -q "daemon.err usbnet: FAIL: usb0's relay not placed (above): rps_cpus, threaded NAPI and the threads there before put back as they were (read back)" "$T/syslog"; then
	ok "usbnet, a kernel without the poll: exit 1, named, rps_cpus back to 0 0, logged"
else bad "usbnet, a kernel without the poll: exit $r, rps_cpus $(rps); want 1, 0 0 and the messages"; show; fi

tree 1 x
run "$T/avb.env" usbnet; r=$?
if [ "$r" -eq 1 ] && grep -q "no napi/usb0-\* thread" "$T/out"; then ok "usbnet, threaded NAPI with no thread: exit 1, named"
else bad "usbnet, threaded NAPI with no thread: exit $r; want 1 and the message"; show; fi

tree 0
rm -rf "$T/proc/702"
before=$(state 700)
run "$T/avb.env" usbnet; r=$?
if [ "$r" -eq 1 ] && [ "$(raised)" = "" ] && [ "$(rps)" = "0 0" ] && [ "$(threaded)" = 0 ] && [ "$(state 700)" = "$before" ] &&
	grep -q "usbnet: FAIL: no backlog_napi/0 thread, where usb0's frames are steered: nothing changed" "$T/out"; then
	ok "usbnet, no backlog_napi/0: nothing changed (rps_cpus 0 0, threaded NAPI off, no chrt), named, exit 1"
else bad "usbnet, no backlog thread: exit $r, chrt calls '$(raised)', rps_cpus $(rps), threaded $(threaded); want 1, none, 0 0, 0"; show; fi

tree
rm -rf "$T/proc/702"
run "$T/avb.env" pin; r=$?
if [ "$r" -eq 1 ] && grep -q "no backlog_napi/0 thread" "$T/out"; then ok "pin, no backlog_napi/0: named, exit 1 (usbnet's, which S95avb stops on)"
else bad "pin, no backlog thread: exit $r"; show; fi
if [ "$r" -eq 1 ] && [ "$(relay)" = refused ] &&
	[ "$(s95)" = "nostack usb0's control relay not placed (avb-irq.sh usbnet)|" ]; then
	ok "pin, the relay refused: recorded refused, S95avb nostack called once (gPTP and the bridge stopped, also late)"
else bad "pin, the relay refused: exit $r, recorded '$(relay)', S95avb called '$(s95)'; want 1, refused, nostack once"; show; fi

# a refusal after the first writes: everything back, read back
tree 0
echo "0 700" > "$T/taskset-refuses"
b702=$(state 702)
run "$T/avb.env" usbnet; r=$?
if [ "$r" -eq 1 ] && [ "$(rps)" = "0 0" ] && [ "$(threaded)" = 0 ] && [ "$(state 702)" = "$b702" ] &&
	grep -q "napi/usb0-0 refuses\|NAPI thread 700 refuses CPU 0" "$T/out" &&
	grep -q "daemon.err usbnet: FAIL: usb0's relay not placed (above): rps_cpus, threaded NAPI (off again) and the threads there before put back as they were (read back)" "$T/syslog"; then
	ok "usbnet from threaded NAPI off, napi/usb0-0 refusing CPU 0: rps_cpus 0 0 and threaded NAPI off again (no poller left), logged, exit 1"
else bad "usbnet, poller refusing its CPU from off: exit $r, rps_cpus $(rps), threaded $(threaded), backlog $(state 702) (was $b702)"; show; cat "$T/syslog"; fi

tree 1
echo 702 > "$T/chrt-refuses"
b700=$(state 700); b702=$(state 702)
run "$T/avb.env" usbnet; r=$?
if [ "$r" -eq 1 ] && [ "$(rps)" = "0 0" ] && [ "$(threaded)" = 1 ] && [ "$(state 700)" = "$b700" ] && [ "$(state 702)" = "$b702" ] &&
	grep -q "put back as they were (read back)" "$T/syslog"; then
	ok "usbnet with threaded NAPI on, backlog_napi/0 refusing FIFO 20: napi/usb0-0 back to $b700, rps_cpus 0 0, threaded left on, exit 1"
else bad "usbnet, backlog refusing from on: exit $r, rps_cpus $(rps), threaded $(threaded), poller $(state 700) (was $b700)"; show; cat "$T/syslog"; fi

tree 1
echo 702 > "$T/chrt-refuses"
echo "0-3 700" > "$T/taskset-refuses"
run "$T/avb.env" usbnet; r=$?
if [ "$r" -eq 1 ] && grep -q "thread 700 not put back: .* CPU 0, was .* CPU 0-3" "$T/out" &&
	grep -q "daemon.err usbnet: FAIL: usb0's relay not placed (above), and NOT all put back: pid 700" "$T/syslog"; then
	ok "usbnet, napi/usb0-0 refusing to go back to CPUs 0-3: said, not claimed put back, exit 1"
else bad "usbnet, restore refused: exit $r"; show; cat "$T/syslog"; fi

rm -rf "$T/sys" "$T/s95.log"
run "$T/avb.env" pin; r=$?
if [ "$r" -eq 0 ]; then ok "pin before the gadget is up: nothing to steer, exit 0"
else bad "pin before the gadget is up: exit $r, want 0"; show; fi
if [ "$(relay)" = deferred ] && [ "$(s95)" = "" ]; then ok "pin before the gadget is up: recorded deferred (not placed), S95avb not called"
else bad "pin before the gadget is up: recorded '$(relay)', S95avb called '$(s95)'; want deferred, none"; fi

if [ "$FAILS" -eq 0 ]; then echo "test-irq-usbnet: PASS"; exit 0; fi
echo "test-irq-usbnet: FAIL ($FAILS)"
exit 1
