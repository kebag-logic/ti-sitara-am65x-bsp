#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Host test of avb-irq.sh's usbprio step, on a procfs tree of its own and a
# chrt that only records: the USB device controller's interrupt threads
# (irq/291-dwc3, irq/291-s-dwc3, as on the board) at SCHED_FIFO 62 and 61, the
# host controller's (irq/292-xhci-hcd:usb1) and every other thread left alone;
# "pin" does it too; AVB_USB_IRQ_PRIO=0 leaves the kernel's priorities; with no
# controller interrupt yet there is nothing to set, and no failure.
#
# usage: test-irq-usbprio.sh [path to avb-irq.sh]
# Exit 0 = pass, 1 = fail.

set -u

HERE=$(cd "$(dirname "$0")" && pwd)
IRQ=${1:-$HERE/../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-irq.sh}
T=$(mktemp -d) && [ -n "$T" ] && [ -d "$T" ] || { echo "$0: no temporary directory (mktemp): not run" >&2; exit 1; }
trap 'rm -rf "$T"' EXIT INT TERM
FAILS=0

ok()  { echo "  ok    $*"; }
bad() { echo "  FAIL  $*"; FAILS=$((FAILS + 1)); }

tree() { # [with the controller's interrupt: 1]
	rm -rf "$T/proc"
	mkdir -p "$T/proc"
	{
		echo "           CPU0       CPU1       CPU2       CPU3"
		[ "${1:-1}" = 1 ] && echo " 291:          0          0          0     812345     GICv3 258 Level     dwc3"
		echo " 292:          0          0          0          0     GICv3 261 Level     xhci-hcd:usb1"
		echo " 289:     123456          0          0          0     GICv3 134 Level     8000000.ethernet"
	} > "$T/proc/interrupts"
	for n in 289 291 292; do mkdir -p "$T/proc/irq/$n" && echo 0-3 > "$T/proc/irq/$n/smp_affinity_list"; done
	for t in "1395 irq/291-dwc3" "1396 irq/291-s-dwc3" "1500 irq/292-xhci-hcd:usb1" "1601 napi/eth0-0"; do
		mkdir -p "$T/proc/${t%% *}" && echo "${t#* }" > "$T/proc/${t%% *}/comm"
	done
	: > "$T/chrt.log"
}
printf '#!/bin/sh\necho "$*" >> "%s/chrt.log"\n' "$T" > "$T/chrt" && chmod +x "$T/chrt"
run() { # <env file> <step>: its exit code, its output in $T/out
	AVB_ENV="$1" AVB_PROC="$T/proc" AVB_CHRT="$T/chrt" AVB_SYSFS="$T/sys" AVB_RUN_DIR="$T/run" AVB_S95="$T/no-S95avb" \
		sh "$IRQ" "$2" > "$T/out" 2>&1
}
printf '%s\n' "AVB_IRQ_MATCH='8000000\\.ethernet\$'" "AVB_USB_IRQ_MATCH='dwc3|xhci-hcd'" AVB_USB_IRQ_CPU=3 \
	AVB_USB_NET=usb0 > "$T/avb.env"
printf '%s\n' "AVB_USB_IRQ_PRIO=0" >> "$T/avb0.env"
cat "$T/avb.env" >> "$T/avb0.env"
LOG=$T/chrt.log

tree
if run "$T/avb.env" usbprio && [ "$(cat "$LOG")" = "$(printf '%s\n' '-f -p 62 1395' '-f -p 61 1396')" ]; then
	ok "usbprio: irq/291-dwc3 at SCHED_FIFO 62, irq/291-s-dwc3 at 61, nothing else"
else
	bad "usbprio: exit $?, chrt calls: $(tr '\n' ';' < "$LOG") output: $(tr '\n' ' ' < "$T/out")"
fi

tree
if run "$T/avb.env" pin && grep -qx -- '-f -p 62 1395' "$LOG" && grep -qx -- '-f -p 61 1396' "$LOG" &&
	[ "$(wc -l < "$LOG")" = 2 ] && [ "$(cat "$T/proc/irq/291/smp_affinity_list")" = 3 ]; then
	ok "pin: the controller's interrupt on CPU 3 and its threads at 62 and 61"
else
	bad "pin: chrt calls: $(tr '\n' ';' < "$LOG") affinity $(cat "$T/proc/irq/291/smp_affinity_list") output: $(tr '\n' ' ' < "$T/out")"
fi

tree
if run "$T/avb0.env" usbprio && [ ! -s "$LOG" ]; then
	ok "AVB_USB_IRQ_PRIO=0: the kernel's priorities kept"
else
	bad "AVB_USB_IRQ_PRIO=0: exit $?, chrt calls: $(tr '\n' ';' < "$LOG")"
fi

tree 0
if run "$T/avb.env" usbprio && [ ! -s "$LOG" ]; then
	ok "no controller interrupt yet: nothing set, no failure"
else
	bad "no controller interrupt yet: exit $?, chrt calls: $(tr '\n' ';' < "$LOG")"
fi

[ "$FAILS" -eq 0 ] && exit 0 || exit 1
