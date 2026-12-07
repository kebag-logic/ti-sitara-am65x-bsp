#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Host test of avb-irq.sh's mmcprio step, on a procfs tree of its own and a
# chrt that only records: the SD card's interrupt threads (irq/473-mmc1,
# irq/473-s-mmc1, as on the board) at SCHED_FIFO 30 and 29, below milan-ctrld;
# the card-detect GPIO's (469, "fa00000.mmc cd") and every other thread left
# alone; "pin" does it too and puts the card's interrupt on CPU 0;
# AVB_MMC_IRQ_PRIO=0 leaves the kernel's priorities; with no card interrupt
# there is nothing to set, and no failure.
#
# usage: test-irq-mmcprio.sh [path to avb-irq.sh]
# Exit 0 = pass, 1 = fail.

set -u

HERE=$(cd "$(dirname "$0")" && pwd)
IRQ=${1:-$HERE/../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-irq.sh}
T=$(mktemp -d) && [ -n "$T" ] && [ -d "$T" ] || { echo "$0: no temporary directory (mktemp): not run" >&2; exit 1; }
trap 'rm -rf "$T"' EXIT INT TERM
FAILS=0

ok()  { echo "  ok    $*"; }
bad() { echo "  FAIL  $*"; FAILS=$((FAILS + 1)); }

tree() { # [with the card's interrupt: 1]
	rm -rf "$T/proc"
	mkdir -p "$T/proc"
	{
		echo "           CPU0       CPU1       CPU2       CPU3"
		echo " 469:          0          0          0          0     GPIO  48 Edge    -davinci_gpio  fa00000.mmc cd"
		[ "${1:-1}" = 1 ] && echo " 473:      28994          0          0          0     GICv3 115 Level     mmc1"
		echo " 291:          0          0          0     812345     GICv3 258 Level     dwc3"
	} > "$T/proc/interrupts"
	for n in 469 473 291; do mkdir -p "$T/proc/irq/$n" && echo 0-3 > "$T/proc/irq/$n/smp_affinity_list"; done
	for t in "1210 irq/473-mmc1" "1211 irq/473-s-mmc1" "1190 irq/469-fa00000" "1395 irq/291-dwc3"; do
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
	AVB_USB_IRQ_PRIO=0 AVB_USB_NET=usb0 > "$T/avb.env"
printf '%s\n' "AVB_MMC_IRQ_PRIO=0" >> "$T/avb0.env"
cat "$T/avb.env" >> "$T/avb0.env"
LOG=$T/chrt.log

tree
if run "$T/avb.env" mmcprio && [ "$(cat "$LOG")" = "$(printf '%s\n' '-f -p 30 1210' '-f -p 29 1211')" ]; then
	ok "mmcprio: irq/473-mmc1 at SCHED_FIFO 30, irq/473-s-mmc1 at 29, nothing else"
else
	bad "mmcprio: exit $?, chrt calls: $(tr '\n' ';' < "$LOG") output: $(tr '\n' ' ' < "$T/out")"
fi

tree
if run "$T/avb.env" pin && grep -qx -- '-f -p 30 1210' "$LOG" && grep -qx -- '-f -p 29 1211' "$LOG" &&
	[ "$(wc -l < "$LOG")" = 2 ] && [ "$(cat "$T/proc/irq/473/smp_affinity_list")" = 0 ] &&
	[ "$(cat "$T/proc/irq/469/smp_affinity_list")" = 0-3 ]; then
	ok "pin: the card's interrupt on CPU 0 and its threads at 30 and 29, the card-detect GPIO's left alone"
else
	bad "pin: chrt calls: $(tr '\n' ';' < "$LOG") affinity 473 $(cat "$T/proc/irq/473/smp_affinity_list")," \
	    "469 $(cat "$T/proc/irq/469/smp_affinity_list") output: $(tr '\n' ' ' < "$T/out")"
fi

tree
if run "$T/avb0.env" mmcprio && [ ! -s "$LOG" ]; then
	ok "AVB_MMC_IRQ_PRIO=0: the kernel's priorities kept"
else
	bad "AVB_MMC_IRQ_PRIO=0: exit $?, chrt calls: $(tr '\n' ';' < "$LOG")"
fi

tree 0
if run "$T/avb.env" mmcprio && [ ! -s "$LOG" ]; then
	ok "no card interrupt: nothing set, no failure"
else
	bad "no card interrupt: exit $?, chrt calls: $(tr '\n' ';' < "$LOG")"
fi

[ "$FAILS" -eq 0 ] && exit 0 || exit 1
