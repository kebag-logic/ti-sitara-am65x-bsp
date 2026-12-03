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
# faked); AVB_RELAY_PRIO=0 leaves them as they are.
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

# <pid> <comm>: a kernel thread on CPUs 0-3
thread() {
	mkdir -p "$T/proc/$1"
	echo "$2" > "$T/proc/$1/comm"
	printf 'Name:\t%s\nCpus_allowed_list:\t0-3\n' "$2" > "$T/proc/$1/status"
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
	thread 702 backlog_napi/0
	thread 703 backlog_napi/2
	: > "$T/chrt.log"
}
cat > "$T/taskset" << EOF
#!/bin/sh
# taskset -pc CPU PID
sed -i "s/^Cpus_allowed_list:.*/Cpus_allowed_list:\t\$2/" "$T/proc/\$3/status"
EOF
cat > "$T/chrt" << EOF
#!/bin/sh
# chrt -f -p PRIO PID
echo "\$3 \$4" >> "$T/chrt.log"
EOF
chmod +x "$T/taskset" "$T/chrt"
raised() { sort "$T/chrt.log" | tr '\n' ' ' | sed 's/ $//'; }
rps() { echo "$(cat "$T/sys/class/net/usb0/queues/rx-0/rps_cpus") $(cat "$T/sys/class/net/usb0/queues/rx-1/rps_cpus")"; }
allowed() { sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' "$T/proc/$1/status"; }
threaded() { cat "$T/sys/class/net/usb0/threaded" 2>/dev/null; }
run() { # <env file> <step>: its exit code, its output in $T/out
	AVB_ENV="$1" AVB_SYSFS="$T/sys" AVB_PROC="$T/proc" AVB_TASKSET="$T/taskset" AVB_CHRT="$T/chrt" \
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
if [ "$r" -eq 0 ] && [ -z "$(raised)" ] && grep -q "relay threads time-shared" "$T/out"; then
	ok "usbnet, AVB_RELAY_PRIO=0: the relay's threads left time-shared"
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
if [ "$r" -eq 1 ] && [ "$(rps)" = "1 1" ] && grep -q "no NAPI poll (u_ether without ncm-patches/0003)" "$T/out"; then
	ok "usbnet, a kernel without the poll: exit 1, named, receive still steered (rps_cpus 1 1)"
else bad "usbnet, a kernel without the poll: exit $r, rps_cpus $(rps); want 1, 1 1 and the message"; show; fi

tree 1 x
run "$T/avb.env" usbnet; r=$?
if [ "$r" -eq 1 ] && grep -q "no napi/usb0-\* thread" "$T/out"; then ok "usbnet, threaded NAPI with no thread: exit 1, named"
else bad "usbnet, threaded NAPI with no thread: exit $r; want 1 and the message"; show; fi

rm -rf "$T/sys"
run "$T/avb.env" pin; r=$?
if [ "$r" -eq 0 ]; then ok "pin before the gadget is up: nothing to steer, exit 0"
else bad "pin before the gadget is up: exit $r, want 0"; show; fi

if [ "$FAILS" -eq 0 ]; then echo "test-irq-usbnet: PASS"; exit 0; fi
echo "test-irq-usbnet: FAIL ($FAILS)"
exit 1
