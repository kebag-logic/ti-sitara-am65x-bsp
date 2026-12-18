#!/bin/sh
# Place interrupt and NAPI work to protect real-time media deadlines.
# Usage: avb-irq.sh [pin|napi|napi-verify|check [seconds]|usbprio|mmcprio|usbnet|status|readback].
# Inputs: AVB_ENV profile and kernel proc/sysfs; default action is pin.
# Root is required for changes. Output: affinity, priority and status receipts.

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# The interrupt and NAPI layout of the USB-to-Milan bridge (issue #3) on the
# "ethcap" label's isolated CPUs 1-3 (avb.env, CPU placement).
#
# pin (the default)
#   The CPSW's common interrupt onto AVB_IRQ_CPU (0) and the USB controller's
#   onto AVB_USB_IRQ_CPU (3, beside the playout). The CPSW's TX/RX channel
#   interrupts come through the K3 interrupt aggregator (MSI-INTA), which
#   refuses an affinity; the kernel's Ethernet Cap patches leave them
#   unthreaded, so each hard IRQ only wakes its NAPI thread, wherever that is
#   pinned. On PREEMPT_RT a threaded handler's irq/<n>-<name> thread follows
#   its IRQ's affinity. The SD card's onto AVB_MMC_IRQ_CPU (0). Then usbprio,
#   mmcprio and usbnet.
#
# usbprio
#   The USB device controller's interrupt threads (AVB_USB_IRQ_PRIO_MATCH,
#   dwc3) at SCHED_FIFO AVB_USB_IRQ_PRIO (62), its threaded half
#   (irq/<n>-s-<name>) one below. Each takes the controller's lock for every
#   event, and the gadget's network transmit (usb0: ssh from the host) takes
#   it too, from CPU 0. Priority inheritance lends a holder only the waiter's
#   priority: at the kernel's 50 a holder on CPU 0 stayed behind eth0's NAPI
#   threads (59) and flexptpd (60) while the isochronous audio requests ran
#   out. 62 lifts it above them and stays below the playout (69) beside the
#   controller on AVB_USB_IRQ_CPU. 0 leaves the kernel's priorities.
#
# mmcprio
#   The SD card's interrupt threads (AVB_MMC_IRQ_MATCH, mmc1: the root file
#   system and the saved-state journal in /data) at SCHED_FIFO
#   AVB_MMC_IRQ_PRIO (30), its threaded half one below: under milan-ctrld
#   (40), flexptpd (60) and CPU 0's NAPI threads (59), over every task of the
#   time-shared class. At the kernel's 50 the completions of a login's card
#   I/O run ahead of milan-ctrld on CPU 0. 0 leaves the kernel's priorities.
#
# usbnet
#   The gadget's network interface (AVB_USB_NET, the NCM link ssh uses)
#   received on AVB_USB_NET_CPU (0) by receive packet steering, each RX queue's
#   rps_cpus. Its frames come in through the USB controller's interrupt,
#   beside the playout; without steering, PREEMPT_RT runs their whole network
#   stack in that CPU's backlog_napi thread, under that CPU's softirq lock,
#   which the controller's own interrupt threads take for every event: a
#   burst of ssh traffic then held the isochronous audio requests past their
#   queue. Its NAPI poll's thread (napi/<usb0>-*, ncm-patches/0003) on that
#   CPU too, threaded NAPI on if it is not: the poll unwraps and delivers what
#   came in, frees what went out and wakes the transmit queue, work the
#   controller's interrupt thread did itself before, so that its softirqs (the
#   qdisc, NCM's wrap, TCP's transmit) ran on the controller's CPU while the
#   audio's 500 us of IN requests waited behind them. Exit 1 on a kernel
#   without the poll. S99usb_gadgets (early, from S06usb_gadgets) runs pin
#   again once the gadget is up.
#   The poll's thread and that CPU's backlog thread (backlog_napi/<cpu>, where
#   receive packet steering lands usb0's frames and the control relay's
#   copies) at SCHED_FIFO AVB_RELAY_PRIO (20): the relayed ATDECC (AECP from
#   a controller on the USB host) above eth0's best effort (AVB_NAPI_BE_PRIO),
#   below every control thread. 0 puts them at SCHED_OTHER (time-shared).
#   All or nothing: the backlog thread must exist and every thread's state be
#   readable before anything is written; when any step is refused (rps_cpus,
#   threaded NAPI, a thread's CPU or priority), each RX queue's rps_cpus,
#   threaded NAPI (off again if this run turned it on) and the threads there
#   before are put back and read back, it is logged (daemon.err) and usbnet
#   exits 1. pin exits 1 with it, and S95avb then starts no stack.
#   Each outcome is recorded in /run/avb/relay (AVB_RUN_DIR): placed,
#   deferred (no gadget yet) or refused; on a refusal usbnet itself calls
#   S95avb nostack (AVB_S95), which stops the bridge and gPTP, so a refusal at
#   S99usb_gadgets, after S95avb started them, fails closed too; S99bootgood
#   marks no slot good without "placed" (AVB_CONTROL_RELAY=yes).
#
# napi
#   Q8 threaded NAPI: class A TX7 CPU1 / RX2 CPU2 at FIFO68; gPTP TX6
#   RX5 CPU0 at 66; MRP TX5 RX6 CPU0 at 58; ATDECC TX4 RX4 at 39;
#   interactive TX1 RX7 at 2; all remaining channels/flows, the best effort,
#   on CPU0 at AVB_NAPI_BE_PRIO, where 0 (the default) is SCHED_OTHER at nice
#   AVB_NAPI_BE_NICE (19): time-shared below every real-time thread and
#   weighed against the logins' and the bulk cgroups' (avb-cgroup.sh), so a
#   best-effort flood cannot starve CPU 0's time-shared work.
#   RX7 is IP/PCP1 only; untagged interactive IP shares bulk RX1.
#   AVB_LOOPS (milan-mediad -Z): class A's two threads on CPU 0, and the
#   talker loop's RX flow (AVB_XSK's first queue, 3) a role of its own at
#   class A's RX priority on CPU 0: its NAPI serves class A's TX channel too
#   (combined-napi) and takes the queue when the loop is away. napi is its
#   one owner; milan-mediad reads it back and never sets it.
#   DMA IRQs use IRQF_NO_THREAD: no IRQ thread priority exists. INTA may
#   refuse affinity; NAPI affinity is independently set and read back.
#   Run after avb-shaper.sh. Each thread is known by its queue from the
#   netdev family (milan-napi: queue -> NAPI ID -> thread pid; a TX channel's
#   NAPI has an ID with the TX NAPI ID patch, ethcap-patches/*-am65-cpsw-tx-
#   napi-id.patch), never by its name, which every TX channel's shared
#   ("napi/IF-0") before that patch and which goes stale when a NAPI is
#   enabled again under a new ID.
#   The layout (roles below) is checked before anything is written: IF has
#   exactly AVB_NAPI_RX_QUEUES RX and AVB_NAPI_TX_QUEUES TX queues in sysfs,
#   every required role names one queue of them, no queue two roles, a queue
#   is a number, and the priorities are in the owner's order (class A > gPTP >
#   MRP > ATDECC > the relay, AVB_RELAY_PRIO > interactive > best effort),
#   within each direction and across both, since one CPU serves both: a tier's
#   lowest anywhere above the next tier's highest. Then every queue must
#   name a NAPI ID of its own (milan-napi), before threaded NAPI is turned
#   on; then a threaded NAPI of its own, every napi/IF-* thread must be one
#   of them, and each one's state must be readable (to put it back). On any
#   problem napi changes no thread (threaded NAPI back off if this run turned
#   it on; a thread that refuses its place, or reads back elsewhere after a
#   tool exits 0, puts every one back as it was and reads each back, naming
#   one that did not go back), names each problem on stderr and in the system
#   log (daemon.err), and exits 1 (S95avb then starts no stack; on an A/B card
#   the slot is not marked good and S04watchdog reboots it,
#   docs/traffic-priority.md).
#
# napi-verify
#   The read-back of napi and usbnet's relay: the same layout check, then for
#   every eth0 NAPI thread (by queue, as napi finds it), every usb0 NAPI
#   thread and USB_NET_CPU's backlog thread, one line with its policy,
#   priority, nice, CPU and cgroup against what it should have, then a
#   verdict; and each direction's priorities in the owner's order (class A >
#   gPTP > MRP > ATDECC > the relay > interactive > best effort, each tier
#   below the one above). With usb0 present, its NAPI thread and the backlog
#   thread must both exist; without usb0, the relay fails unless
#   AVB_CONTROL_RELAY is not yes. With AVB_LOOPS, combined-napi as the driver
#   holds it: off, or on with class A's TX channel alone served by the talker
#   loop's RX flow (milan-napi still names each TX channel's own NAPI).
#   Exit 0 = every line holds, 1 = not.
#
# readback
#   A row per placed thread, for a board check's receipt: each eth0 queue's
#   interrupt and NAPI thread (milan-napi's rows) and usb0's relay threads,
#   with their policy, priority, nice and CPU. milan-napi is asked once: the
#   rows printed are the rows judged. Exit 1, with an "unresolved:" line for
#   each, when a queue names no NAPI or thread, a row is missing or stale,
#   usb0's poll or backlog thread is missing (usb0 absent: only when
#   AVB_CONTROL_RELAY is yes), the layout does not hold, or the priorities
#   the rows show (and flexptpd's, when it runs) are out of the owner's order.
#
# check [seconds]
#   With the streams running, whether the layout napi set holds: the class A
#   TX channel's NAPI thread on AVB_RT_CPU at SCHED_FIFO AVB_NAPI_A_TX_PRIO
#   and the AVTP RX flow's on AVB_RX_CPU at AVB_NAPI_PRIO, the RX thread below
#   milan-listener's priority and the TX thread on the side of milan-talker's
#   that the settings put it: above it when AVB_NAPI_A_TX_PRIO is above
#   AVB_MEDIAD_PRIO (shipped: a talker spinning through a late catch-up cannot
#   keep the thread that takes its PDUs off its CPU), below it otherwise,
#   never at it. A talker running at another priority than AVB_MEDIAD_PRIO
#   fails when that reverses the order. The threads are the ones milan-napi
#   names for the channel and the flow. Over the window (5 s), with class A traffic, the
#   TX threads ranked by wakes must pair with the TX channels ranked by
#   interrupts: the class A channel's thread the busiest, a cross-check of the
#   netdev family's naming by what the threads do. Without class A traffic the
#   cross-check is skipped and said so. Exit 0 = the layout holds, 1 = not.
#
# status
#   Where each interrupt and NAPI thread may run.
#
# usage: avb-irq.sh [pin|napi|napi-verify|check [seconds]|usbprio|mmcprio|usbnet|status|readback]

ENV_FILE=${AVB_ENV:-/etc/avb/avb.env}
if [ -r "$ENV_FILE" ]; then . "$ENV_FILE"; fi

# sysfs and procfs, chrt, taskset, renice, logger, milan-napi and the check's
# sleep (tests run napi, check, usbnet and usbprio on trees of their own)
SYS=${AVB_SYSFS:-/sys}
PROC=${AVB_PROC:-/proc}
CHRT=${AVB_CHRT:-chrt}
TASKSET=${AVB_TASKSET:-taskset}
RENICE=${AVB_RENICE:-renice}
LOGGER=${AVB_LOGGER:-logger}
NAPI_LIST=${AVB_NAPI_LIST:-milan-napi}
SLEEP=${AVB_SLEEP:-sleep}
ETHTOOL=${AVB_ETHTOOL:-ethtool}
IF=${AVB_INTERFACE:-eth0}
CPU=${AVB_IRQ_CPU:-0}
MATCH=${AVB_IRQ_MATCH:-'8000000\.ethernet$'}
USB_CPU=${AVB_USB_IRQ_CPU:-3}
USB_MATCH=${AVB_USB_IRQ_MATCH:-'dwc3|xhci-hcd'}
NAPI_PRIO=${AVB_NAPI_PRIO:-68}
# class A's TX channel alone, when it differs from the RX flow's (empty: the
# RX flow's); never milan-talker's own (AVB_MEDIAD_PRIO), on the same CPU
A_TX_PRIO=${AVB_NAPI_A_TX_PRIO:-$NAPI_PRIO}
MEDIAD_PRIO=${AVB_MEDIAD_PRIO:-70}
NETCTL_NAPI_PRIO=${AVB_NAPI_NETCTL_PRIO:-66}
MRP_NAPI_PRIO=${AVB_NAPI_MRP_PRIO:-58}
MRP_RX=${AVB_MRP_RX_FLOW:-6}
MRP_TX=${AVB_NAPI_MRP_TX_CHANNEL:-5}
INTERACTIVE_RX=${AVB_INTERACTIVE_RX_FLOW:-7}
INTERACTIVE_PRIO=${AVB_NAPI_INTERACTIVE_PRIO:-2}
TX_CHANNEL=${AVB_NAPI_TX_CHANNEL:-7}
RX_FLOW=${AVB_NAPI_RX_FLOW:-2}
NETCTL_TX=${AVB_NAPI_NETCTL_TX_CHANNEL:-6}
NETCTL_RX=${AVB_NETCTL_RX_FLOW:-5}
AVDECC_TX=${AVB_NAPI_AVDECC_TX_CHANNEL:-4}
AVDECC_RX=${AVB_AVDECC_RX_FLOW:-4}
AVDECC_NAPI_PRIO=${AVB_NAPI_AVDECC_PRIO:-39}
# a TX role's priority, when it differs from the RX one's (a layout with
# fewer TX channels); "-" for the interactive TX channel: none
NETCTL_TX_PRIO=${AVB_NAPI_NETCTL_TX_PRIO:-$NETCTL_NAPI_PRIO}
MRP_TX_PRIO=${AVB_NAPI_MRP_TX_PRIO:-$MRP_NAPI_PRIO}
AVDECC_TX_PRIO=${AVB_NAPI_AVDECC_TX_PRIO:-$AVDECC_NAPI_PRIO}
INTERACTIVE_TX=${AVB_NAPI_INTERACTIVE_TX_CHANNEL:-1}
# the queue counts the layout is for (Q8: rx_flows=8, eight TX channels)
WANT_RXQ=${AVB_NAPI_RX_QUEUES:-8}
WANT_TXQ=${AVB_NAPI_TX_QUEUES:-8}
CONTROL_RELAY=${AVB_CONTROL_RELAY:-yes}
# 0: SCHED_OTHER at BE_NICE
BE_NAPI_PRIO=${AVB_NAPI_BE_PRIO:-0}
BE_NICE=${AVB_NAPI_BE_NICE:-19}
RELAY_PRIO=${AVB_RELAY_PRIO:-20}
# flexptpd's SCHED_FIFO priority (avb-gptp.sh's -P, every thread of it, on the
# housekeeping CPU 0 beside the NAPI threads): of gPTP's tier in the order
GPTP_PRIO=${AVB_GPTP_PRIO:-60}
# where usbnet records the control relay's state (placed, deferred, refused)
# for S99bootgood, and the script that stops the AVB stack when it is refused
RUN=${AVB_RUN_DIR:-/run/avb}
S95=${AVB_S95:-/etc/init.d/S95avb}
TX_CPU=${AVB_RT_CPU:-1}
RX_CPU=${AVB_RX_CPU:-2}
# AVB_LOOPS (milan-mediad -Z): the talker and listener loops poll the class A
# queues themselves on those CPUs; the two NAPI threads, their fallback when a
# loop is away 2 ms (rtc_poll.h RTC_POLL_SOCKET_HOLDOFF_NS), stay on CPU 0,
# where they cannot wait behind the loop. The talker's socket polls RX flow
# LOOP_RX (AVB_XSK's first queue, as milan-bridge.sh gives it to -x), whose
# NAPI also serves class A's TX channel once milan-mediad sets combined-napi:
# that flow's thread is class A's, at the listener's NAPI priority
# (AVB_NAPI_PRIO) beside it. napi places it and napi-verify checks it; mediad
# only reads it back, so no two owners undo each other.
LOOP_RX=
if [ -n "${AVB_LOOPS:-}" ]; then
	TX_CPU=0
	RX_CPU=0
	LOOP_RX=${AVB_XSK-3,2}
	LOOP_RX=${LOOP_RX%%,*}
fi
USB_NET=${AVB_USB_NET:-usb0}
USB_NET_CPU=${AVB_USB_NET_CPU:-0}
USB_PRIO=${AVB_USB_IRQ_PRIO:-62}
USB_PRIO_MATCH=${AVB_USB_IRQ_PRIO_MATCH:-dwc3}
MMC_CPU=${AVB_MMC_IRQ_CPU:-0}
MMC_MATCH=${AVB_MMC_IRQ_MATCH:-'^mmc[0-9]+$'}
MMC_PRIO=${AVB_MMC_IRQ_PRIO:-30}

# "<irq> <name>" for every numbered line of /proc/interrupts whose name matches
# $1; the pattern goes through the environment, since awk -v would eat its
# backslashes
irqs() {
	MATCH="$1" awk '
		BEGIN { re = ENVIRON["MATCH"] }
		$1 ~ /^[0-9]+:$/ {
			n = $1; sub(/:$/, "", n)
			if ($NF ~ re) print n, $NF
		}' "$PROC/interrupts"
}

# the PIDs of IRQ n's irq/<n>-... threads (the handler's, and a secondary one's)
pidof_irq() {
	for c in "$PROC"/[0-9]*/comm; do
		comm_of "$c" || continue

		case "$name" in
		irq/"$1"-*)
			p=${c#"$PROC"/}
			echo "${p%/comm}"
			;;
		esac
	done
}

pin() { # <pattern> <cpu>
	found=0
	irqs "$1" | {
		while read -r n name; do
			found=1
			if echo "$2" > "$PROC/irq/$n/smp_affinity_list" 2>/dev/null; then
				echo "avb-irq: $n $name -> CPU $2"
			else
				echo "avb-irq: $n $name refuses an affinity (interrupt aggregator), left as it is"
			fi
		done
		[ "$found" -eq 1 ] || echo "avb-irq: no interrupt matches '$1'"
	}
}

# a process's name from its comm file, read by the shell itself: empty if it
# has gone
comm_of() { # <comm file>
	name=
	{ IFS= read -r name < "$1"; } 2>/dev/null
}

# "T <pid> <name>" for every napi/IF-* thread
napi_threads() {
	for d in "$PROC"/[0-9]*; do
		comm_of "$d/comm"
		case "$name" in
		napi/"$IF"-*) echo "T ${d#"$PROC"/} $name" ;;
		esac
	done
}

# IF's NAPI threads by queue, from milan-napi alone: "M <rx|tx> <queue> <NAPI
# ID> <pid>" for each RX and TX queue in sysfs, when every one names a
# threaded NAPI of its own (no NAPI ID twice, no pid twice) and every
# napi/IF-* thread is one of them; otherwise "E <problem>" lines. "ids": the
# NAPI IDs alone, before threaded NAPI is on (no thread asked for). A thread's
# name is never its identity: before the TX NAPI ID patch every TX channel's
# was "napi/IF-0", and a NAPI enabled again gets a new ID while its thread
# keeps the name it was made with. "given": the rows milan-napi gave the caller
# already, in $rows (readback judges the rows it printed, not a second reply).
napi_map() { # [ids] [given]
	if [ "${2:-}" != given ]; then
		rows=$($NAPI_LIST "$IF") || { echo "E milan-napi $IF failed (exit $?)"; return 0; }
	fi
	nrx=$(ls -d "$SYS/class/net/$IF"/queues/rx-* 2>/dev/null | wc -l)
	ntx=$(ls -d "$SYS/class/net/$IF"/queues/tx-* 2>/dev/null | wc -l)
	if [ "${1:-}" = ids ]; then threads=; else threads=$(napi_threads); fi
	printf '%s\n%s\n' "$rows" "$threads" | awk -v ifc="$IF" -v nrx="$nrx" -v ntx="$ntx" -v ids="${1:-}" '
		function bad(m) { err[++ne] = m }
		$1 == "T" { comm[$2] = $3; next }
		($1 == "rx" || $1 == "tx") && $3 == "napi" && $5 == "pid" && NF == 6 {
			k = $1; q = $2; id = $4; pid = $6
			if (q !~ /^[0-9]+$/ || id !~ /^[0-9]+$/ || pid !~ /^[0-9]+$/) { bad("milan-napi line \"" $0 "\" not understood"); next }
			if (q + 0 >= (k == "rx" ? nrx + 0 : ntx + 0)) { bad(k " " q ": milan-napi names a queue " ifc " does not have (" nrx " RX, " ntx " TX in sysfs)"); next }
			if (seen[k, q]++) { bad(k " " q ": named twice by milan-napi"); next }
			if (id == 0) {
				bad(k " " q ": no NAPI ID" (k == "tx" ? " (a TX channel'"'"'s NAPI has one with the TX NAPI ID patch)" : ""))
				next
			}
			if (id in idq) { bad("NAPI " id " named for both " idq[id] " and " k " " q); next }
			idq[id] = k " " q
			if (ids == "") {
				if (pid == 0) { bad(k " " q ": NAPI " id " has no thread (threaded NAPI off?)"); next }
				if (pid in owner) { bad("pid " pid " serves both " owner[pid] " and " k " " q); next }
				owner[pid] = k " " q
			}
			line[++n] = "M " k " " q " " id " " pid
			next
		}
		NF { bad("milan-napi line \"" $0 "\" not understood") }
		END {
			if (nrx + ntx == 0) bad(ifc " has no RX or TX queue in sysfs")
			for (q = 0; q < nrx + 0; q++) if (!(("rx" SUBSEP q) in seen)) bad("rx " q ": milan-napi names no NAPI for it")
			for (q = 0; q < ntx + 0; q++) if (!(("tx" SUBSEP q) in seen)) bad("tx " q ": milan-napi names no NAPI for it")
			if (ids == "") {
				for (i = 1; i <= n; i++) {
					split(line[i], f, " ")
					if (!(f[5] in comm)) bad(f[2] " " f[3] ": NAPI " f[4] "'"'"'s thread, pid " f[5] ", is no napi/" ifc "-* thread")
				}
				for (p in comm) if (!(p in owner)) bad("thread " p " (" comm[p] ") serves no queue milan-napi names: its traffic is unknown")
			}
			if (ne) { for (i = 1; i <= ne; i++) print "E " err[i]; exit }
			for (i = 1; i <= n; i++) print line[i]
		}'
}

# The roles of the NAPI layout, in the owner's order, one line each: "<rx|tx>
# <queue|-> <priority> <CPU> <required 1|0> <variable> <role>". Every queue no
# role names is the best effort's. A layout with other queue counts (STRICT's
# four TX channels: class A 3, gPTP 2, MRP 1, ATDECC 0 shared with the best
# effort) is the same roles with other values in avb.env: AVB_NAPI_TX_QUEUES,
# the channels, AVB_NAPI_*_TX_PRIO, and "-" for a role it has no queue for.
# "relay": also the control relay's priority, between ATDECC and interactive,
# for the order alone: a record of its own kind ("relay - <priority> ..."), so
# no value of a queue variable can stand for it.
roles() { # [relay]
	echo "rx ${RX_FLOW:--} ${NAPI_PRIO:-?} $RX_CPU 1 AVB_NAPI_RX_FLOW class A"
	echo "rx ${NETCTL_RX:--} ${NETCTL_NAPI_PRIO:-?} 0 1 AVB_NETCTL_RX_FLOW gPTP"
	echo "rx ${MRP_RX:--} ${MRP_NAPI_PRIO:-?} 0 1 AVB_MRP_RX_FLOW MRP"
	echo "rx ${AVDECC_RX:--} ${AVDECC_NAPI_PRIO:-?} 0 1 AVB_AVDECC_RX_FLOW ATDECC"
	echo "rx ${INTERACTIVE_RX:--} ${INTERACTIVE_PRIO:-?} 0 0 AVB_INTERACTIVE_RX_FLOW interactive"
	echo "tx ${TX_CHANNEL:--} ${A_TX_PRIO:-?} $TX_CPU 1 AVB_NAPI_TX_CHANNEL class A"
	echo "tx ${NETCTL_TX:--} ${NETCTL_TX_PRIO:-?} 0 1 AVB_NAPI_NETCTL_TX_CHANNEL gPTP"
	echo "tx ${MRP_TX:--} ${MRP_TX_PRIO:-?} 0 1 AVB_NAPI_MRP_TX_CHANNEL MRP"
	echo "tx ${AVDECC_TX:--} ${AVDECC_TX_PRIO:-?} 0 1 AVB_NAPI_AVDECC_TX_CHANNEL ATDECC"
	echo "tx ${INTERACTIVE_TX:--} ${INTERACTIVE_PRIO:-?} 0 0 AVB_NAPI_INTERACTIVE_TX_CHANNEL interactive"
	[ "${1:-}" != relay ] || echo "relay - ${RELAY_PRIO:-?} $USB_NET_CPU 0 AVB_RELAY_PRIO relay"
	[ -z "${AVB_LOOPS:-}" ] || echo "loop ${LOOP_RX:--} ${NAPI_PRIO:-?} $RX_CPU 1 AVB_XSK"
}

# The place of every queue of IF: "P <rx|tx> <queue> <priority> <CPU> <role>"
# (priority 0: SCHED_OTHER at BE_NICE), and "O <rx|tx> <order>" for each
# direction; or "E <problem>" lines when the layout does not hold (queue
# counts, a required role without a queue, a queue out of range or named by
# two roles, priorities out of the owner's order). The order is the owner's
# across both directions: every priority of a tier (RX and TX, and the relay
# between ATDECC and interactive) strictly above every priority of each tier
# below it, since all of them but class A share CPU 0; and flexptpd, gPTP's
# daemon on CPU 0 (AVB_GPTP_PRIO), above every tier below gPTP's (MRP,
# ATDECC, the relay, interactive). Class A's TX channel is never at
# milan-talker's priority (AVB_MEDIAD_PRIO): the two share AVB_RT_CPU, and one
# priority there would leave which runs first to the order they woke in. A
# priority is plain decimal digits, 0 to 99, as milan-mediad's -P takes it
# (milan-linux/tests/fifo-prio.txt, the spellings both are tested on): no sign,
# space, suffix or leading zero, which a daemon or a tool could read as another
# number than this check does. AVB_MEDIAD_PRIO in another spelling fails the
# layout (0: a talker without SCHED_FIFO). Each record of roles must have its
# fields alone: a value holding a space or empty (a quoted several-word value
# in avb.env) is refused, not read into the fields after it. Nothing is read
# but sysfs's queue directories.
plan() { # [relay]
	nrx=$(ls -d "$SYS/class/net/$IF"/queues/rx-* 2>/dev/null | wc -l)
	ntx=$(ls -d "$SYS/class/net/$IF"/queues/tx-* 2>/dev/null | wc -l)
	# the priorities through the environment: awk -v would read "\067" as "7"
	{ echo "N $nrx $ntx"; roles "${1:-}"; } | BE="$BE_NAPI_PRIO" GPTPD="$GPTP_PRIO" TALKER="$MEDIAD_PRIO" \
		awk -v ifc="$IF" -v wrx="$WANT_RXQ" -v wtx="$WANT_TXQ" -v nice="$BE_NICE" '
		BEGIN { be = ENVIRON["BE"]; gptpd = ENVIRON["GPTPD"]; talker = ENVIRON["TALKER"] }
		function bad(m) { err[++ne] = m }
		function num(v) { return v ~ /^[0-9]+$/ }
		# the one spelling of a priority, 0 to 99 (milan-mediad.c fifo_prio)
		function prio(v) { return v ~ /^(0|[1-9][0-9]?)$/ }
		$1 == "N" { n["rx"] = $2; n["tx"] = $3; next }
		# the tiers in the owner'"'"'s order, each with its lowest and highest
		# priority over both directions
		function tier(name, p) {
			if (!(name in tlo)) { tname[++nt] = name; tlo[name] = p; thi[name] = p }
			if (p < tlo[name]) tlo[name] = p
			if (p > thi[name]) thi[name] = p
		}
		$1 == "relay" {
			if (NF != 7 || $2 != "-" || $6 != "AVB_RELAY_PRIO" || !num($4)) {
				bad("relay: AVB_RELAY_PRIO or AVB_USB_NET_CPU holds a space or is empty (the record \"" $0 "\")"); next
			}
			if ($3 == "0") { bad("the relay time-shared (AVB_RELAY_PRIO=0), not between ATDECC and interactive (the owner'"'"'s order)"); next }
			if (!prio($3) || $3 + 0 < 1) { bad("relay: priority \"" $3 "\" is not SCHED_FIFO 1-99"); next }
			relay = $3 + 0
			next
		}
		# AVB_LOOPS: "loop <queue> <priority> <CPU> 1 AVB_XSK", the talker
		# loop'"'"'s RX flow at class A'"'"'s priority, a queue no role names
		$1 == "loop" {
			if (NF != 6 || $6 != "AVB_XSK" || !num($4)) {
				bad("rx talker loop: AVB_XSK or a value placed with it holds a space or is empty (the record \"" $0 "\")"); next
			}
			if ($2 == "-") { bad("rx talker loop: no queue (AVB_XSK empty), a role AVB_LOOPS needs"); next }
			if (!num($2)) { bad("rx talker loop: AVB_XSK=\"" $2 ",...\" is no queue number"); next }
			if (!prio($3) || $3 + 0 < 1) { bad("rx talker loop: priority \"" $3 "\" is not SCHED_FIFO 1-99"); next }
			loopq = $2 + 0; loopp = $3 + 0; loopc = $4
			next
		}
		$1 == "rx" || $1 == "tx" {
			# "<d> <queue> <priority> <CPU> <1|0> <variable> <role>": the role
			# is "class A" or one word, every other field one word
			ca = ($NF == "A" && $(NF - 1) == "class")
			if (NF != 7 + ca || $5 !~ /^[01]$/ || $6 !~ /^AVB_[A-Z_]+$/ || !num($4)) {
				bad($1 " " (ca ? "class A" : $NF) ": " $(NF - 1 - ca) " or a value placed with it (its priority, its CPU)" \
				    " holds a space or is empty (the record \"" $0 "\")")
				next
			}
			d = $1; s = $2; p = $3; c = $4; req = $5; var = $6
			name = $7; for (i = 8; i <= NF; i++) name = name " " $i
			if (s == "-") { if (req) bad(d " " name ": no queue (" var "=-), a role every layout needs"); next }
			if (!prio(p) || p + 0 < 1) { bad(d " " name ": priority \"" p "\" is not SCHED_FIFO 1-99"); next }
			if (!num(s)) { bad(d " " name ": " var "=\"" s "\" is no queue number"); next }
			r = ++nr[d]; rname[d, r] = (name == "class A" ? "class_A" : name); rprio[d, r] = p + 0
			if (s + 0 >= n[d]) { bad(d " " name ": " var "=" s ", but " ifc " has " n[d] " " d " queues"); next }
			k = d SUBSEP (s + 0)
			if (k in at) { bad(d " " (s + 0) ": named by two roles, " at[k] " and " name " (" var ")"); next }
			at[k] = name; pr[k] = p + 0; cpu[k] = c
			if (d == "tx" && name == "class A" && prio(talker) && p + 0 == talker + 0)
				bad("tx class A: priority " p " (AVB_NAPI_A_TX_PRIO), milan-talker'"'"'s own (AVB_MEDIAD_PRIO) on its CPU: never at it")
		}
		END {
			if (!num(wrx) || !num(wtx)) bad("AVB_NAPI_RX_QUEUES=\"" wrx "\", AVB_NAPI_TX_QUEUES=\"" wtx "\": not queue counts")
			else if (n["rx"] != wrx || n["tx"] != wtx)
				bad(ifc " has " n["rx"] " RX and " n["tx"] " TX queues in sysfs; the layout is for " wrx " and " wtx \
				    " (AVB_NAPI_RX_QUEUES, AVB_NAPI_TX_QUEUES)")
			# refused whatever the rest holds: unread, it would leave the rule
			# above unchecked while milan-mediad still took a number from it
			if (!prio(talker)) bad("AVB_MEDIAD_PRIO=\"" talker "\" is not 0-99 in plain digits (milan-mediad -P)")
			if (!prio(be)) bad("AVB_NAPI_BE_PRIO=\"" be "\" is not 0-99")
			if (nice !~ /^-?[0-9]+$/ || nice + 0 < -20 || nice + 0 > 19) bad("AVB_NAPI_BE_NICE=\"" nice "\" is not -20..19")
			# each direction: every role strictly below the one before it, the
			# relay (with "relay") after ATDECC; then the tiers over both
			# directions; the best effort below them all
			for (j = 1; j <= 2; j++) {
				d = (j == 1 ? "rx" : "tx"); o = ""; last = 100; lname = ""
				for (r = 1; r <= nr[d]; r++) {
					o = o rname[d, r] "=" rprio[d, r] " "
					if (rprio[d, r] >= last) bad(d ": " rname[d, r] " at " rprio[d, r] ", not below " lname "'"'"'s " last " (the owner'"'"'s order)")
					last = rprio[d, r]; lname = rname[d, r]
					tier(rname[d, r], rprio[d, r])
					if (relay != "" && rname[d, r] == "ATDECC") {
						o = o "relay=" relay " "; tier("relay", relay)
						if (relay >= last) bad(d ": relay at " relay ", not below ATDECC'"'"'s " last " (the owner'"'"'s order)")
						last = relay; lname = "relay"
					}
				}
				if (prio(be) && be + 0 >= last) bad(d ": the best effort at " be ", not below " lname "'"'"'s " last " (the owner'"'"'s order)")
				print "O " d " " o "best_effort=" be
			}
			# the tiers in the owner'"'"'s order, over both directions
			split("class_A gPTP MRP ATDECC relay interactive", owner, " ")
			hi = ""
			for (i = 1; i <= 6; i++) {
				t = owner[i]
				if (!(t in tlo)) continue
				if (hi != "" && tlo[hi] <= thi[t])
					bad(hi " at " tlo[hi] " (its lowest over RX and TX), not above " t "'"'"'s " thi[t] \
					    " (its highest): one CPU serves both directions (the owner'"'"'s order)")
				hi = t
			}
			# flexptpd (gPTP, on CPU 0) above every tier below gPTP'"'"'s, all
			# on CPU 0 with it
			if (!prio(gptpd) || gptpd + 0 < 1) bad("AVB_GPTP_PRIO=\"" gptpd "\" is not SCHED_FIFO 1-99 (flexptpd -P)")
			else for (i = 3; i <= 6; i++) {
				t = owner[i]
				if ((t in thi) && gptpd + 0 <= thi[t])
					bad("flexptpd at " gptpd " (AVB_GPTP_PRIO), not above " t "'"'"'s " thi[t] " (its highest): both on CPU 0 (the owner'"'"'s order)")
			}
			# the talker loop'"'"'s RX flow: class A'"'"'s tier (its priority), no
			# other role'"'"'s queue
			if (loopq != "") {
				k = "rx" SUBSEP loopq
				if (loopq >= n["rx"]) bad("rx talker loop: AVB_XSK=" loopq ",..., but " ifc " has " n["rx"] " rx queues")
				else if (k in at) bad("rx " loopq ": named by two roles, " at[k] " and the talker loop (AVB_XSK)")
				else { at[k] = "class A talker loop"; pr[k] = loopp; cpu[k] = loopc }
			}
			if (ne) { for (i = 1; i <= ne; i++) print "E " err[i]; exit }
			for (j = 1; j <= 2; j++) {
				d = (j == 1 ? "rx" : "tx")
				for (q = 0; q < n[d]; q++) {
					k = d SUBSEP q
					if (k in at) print "P " d " " q " " pr[k] " " cpu[k] " " at[k]
					else print "P " d " " q " " be " 0 best effort"
				}
			}
		}'
}

# "<rx|tx> <queue> <NAPI ID> <pid> <priority> <CPU> <role>" for each M line of
# $1 (napi_map), by the P lines of $2 (plan)
placed() { # <map> <plan>
	printf '%s\n%s\n' "$2" "$1" | awk '
		$1 == "P" { k = $2 " " $3; pr[k] = $4; cpu[k] = $5; $1 = $2 = $3 = $4 = $5 = ""; sub(/^ +/, ""); role[k] = $0; next }
		$1 == "M" { k = $2 " " $3; print $2, $3, $4, $5, pr[k], cpu[k], role[k] }'
}

# the place of a queue's NAPI thread by the plan in $PLAN: sets cpu, prio (0:
# SCHED_OTHER at BE_NICE) and role
place_of() { # <rx|tx> <queue>
	# shellcheck disable=SC2046 # the P line's fields
	set -- $(printf '%s\n' "$PLAN" | awk -v k="$1" -v q="$2" '$1 == "P" && $2 == k && $3 == q { print; exit }')
	[ $# -ge 6 ] || return 1
	prio=$4 cpu=$5
	shift 5
	role=$*
}

# the policy place_of chose, as napi sets it and napi-verify reads it
policy_name() {
	if [ "$prio" -gt 0 ]; then echo "SCHED_FIFO $prio"; else echo "SCHED_OTHER nice $BE_NICE"; fi
}

# a failure, said on stderr and in the system log
napi_fail() { # <summary>
	echo "avb-irq: napi: $1" >&2
	$LOGGER -t avb-irq -p daemon.err "napi: $1" 2>/dev/null
	return 1
}

# E lines of $1 on stderr, then the FAIL CLOSED summary
fail_closed() { # <E lines> <what> <what was undone>
	echo "$1" | sed -n 's/^E /avb-irq: napi: unresolved: /p' >&2
	napi_fail "FAIL CLOSED: $(echo "$1" | grep -c '^E ') unresolved $2 ($(echo "$1" | sed -n 's/^E //p' | head -n 1)); $3"
}

# each thread of "<pid> <policy> <priority> <nice> <cpus> <cgroup>" lines as it
# was, then read back: notback holds the pids that are not, each said on stderr
restore_threads() {
	notback=
	while read -r p pol pr ni cpus _; do
		[ -n "$p" ] || continue
		$TASKSET -pc "$cpus" "$p" > /dev/null 2>&1
		case "$pol" in
		1) $CHRT -f -p "$pr" "$p" ;;
		2) $CHRT -r -p "$pr" "$p" ;;
		3) $CHRT -b -p 0 "$p" ;;
		5) $CHRT -i -p 0 "$p" ;;
		*) $CHRT -o -p 0 "$p" ;;
		esac > /dev/null 2>&1
		$RENICE "$ni" -p "$p" > /dev/null 2>&1
		now=$(thread_state "$p")
		# shellcheck disable=SC2086 # thread_state's fields
		set -- $now
		if [ $# -lt 4 ]; then
			echo "avb-irq: thread $p not put back: gone" >&2
			notback="$notback $p"
		elif [ "$1 $2 $3 $4" != "$pol $pr $ni $cpus" ]; then
			echo "avb-irq: thread $p not put back: policy $1 priority $2 nice $3 CPU $4, was policy $pol" \
				"priority $pr nice $ni CPU $cpus" >&2
			notback="$notback $p"
		fi
	done
}

napi() {
	PLAN=$(plan relay)
	if echo "$PLAN" | grep -q '^E '; then
		fail_closed "$PLAN" "in the NAPI layout of $IF" "no NAPI thread changed"
		return 1
	fi
	t=$SYS/class/net/$IF/threaded
	turned=
	if [ "$(cat "$t" 2>/dev/null)" != 1 ]; then
		# threaded NAPI off: every queue's NAPI ID before a thread is asked for
		map=$(napi_map ids)
		if echo "$map" | grep -q '^E '; then
			fail_closed "$map" "on $IF" "no NAPI thread changed, threaded NAPI left off"
			return 1
		fi
		echo 1 > "$t" || { napi_fail "$IF has no threaded NAPI; no thread changed"; return 1; }
		turned=1
		echo "avb-irq: $IF threaded NAPI on"
	fi
	map=$(napi_map)
	if [ -n "$turned" ] && echo "$map" | grep -q '^E '; then
		# Creation may be asynchronous. Wait only when the first queue,
		# NAPI-ID and thread snapshot is incomplete.
		$SLEEP 0.2
		map=$(napi_map)
	fi
	if echo "$map" | grep -q '^E '; then
		undone="no NAPI thread changed"
		if [ -n "$turned" ]; then
			if echo 0 > "$t"; then undone="$undone, threaded NAPI off again (as it was)"
			else undone="$undone, threaded NAPI left on: $IF refuses it off"; fi
		fi
		fail_closed "$map" "on $IF" "$undone"
		return 1
	fi
	rows=$(placed "$map" "$PLAN")
	# each thread's place before napi, to put back if one refuses its own: all
	# of them read, or none is changed
	saved=
	unread=
	while read -r k q _ p _; do
		if s=$(thread_state "$p"); then saved="$saved$p $s
"
		else unread="$unread, $k $q (pid $p)"; fi
	done <<-EOF
	$rows
	EOF
	if [ -n "$unread" ]; then
		undone="no NAPI thread changed"
		if [ -n "$turned" ]; then
			if echo 0 > "$t"; then undone="$undone, threaded NAPI off again (as it was)"
			else undone="$undone, threaded NAPI left on: $IF refuses it off"; fi
		fi
		napi_fail "FAIL CLOSED: the state of the NAPI thread of ${unread#, } cannot be read, so it could not be put back; $undone"
		return 1
	fi
	# every NAPI thread on CPU 0 but the two the media plane needs beside it,
	# each at its traffic's priority
	refused=
	while read -r k q id p prio cpu role; do
		if [ "$prio" -gt 0 ]; then
			$TASKSET -pc "$cpu" "$p" > /dev/null && $CHRT -f -p "$prio" "$p"
		else
			$TASKSET -pc "$cpu" "$p" > /dev/null && $CHRT -o -p 0 "$p" && $RENICE "$BE_NICE" -p "$p" > /dev/null
		fi
		if [ $? -ne 0 ]; then
			echo "avb-irq: NAPI thread $p ($k $q, NAPI $id, $role) refuses CPU $cpu, $(policy_name)" >&2
			refused="$k $q"
			break
		fi
		# a tool that exits 0 without the change does not pass: read it back
		if ! took "$p" "$prio" "$cpu"; then
			echo "avb-irq: NAPI thread $p ($k $q, NAPI $id, $role) did not take CPU $cpu, $(policy_name):" \
				"read back $(thread_state "$p" || echo gone)" >&2
			refused="$k $q"
			break
		fi
		echo "avb-irq: NAPI thread $p ($k $q, NAPI $id, $role) on CPU $cpu, $(policy_name)"
	done <<-EOF
	$rows
	EOF
	[ -z "$refused" ] && return 0
	restore_threads <<-EOF
	$saved
	EOF
	if [ -z "$notback" ]; then undone="every NAPI thread put back as it was (read back)"
	else undone="NOT every NAPI thread put back: pid${notback} (above)"; fi
	if [ -n "$turned" ]; then
		if echo 0 > "$t"; then undone="$undone, threaded NAPI off again (as it was)"
		else undone="$undone, threaded NAPI left on: $IF refuses it off"; fi
	fi
	napi_fail "FAIL CLOSED: the NAPI thread of $refused refused its place (above); $undone"
}

# "<policy> <priority> <nice> <cpus> <cgroup>" of a pid: stat's fields 41, 40
# and 19 (counted past the comm, field 2, which is cut away first, as it may
# hold a space), status's Cpus_allowed_list and the cgroup v2 path
thread_state() { # <pid>
	dir=$PROC/$1
	{ IFS= read -r st < "$dir/stat"; } 2>/dev/null || return 1
	# Split only fields after the final ')' of comm, as in avb-cgroup.sh.
	# shellcheck disable=SC2086
	set -- ${st##*) }
	[ "$#" -ge 39 ] || return 1
	cpus=
	while read -r key value; do
		[ "$key" != Cpus_allowed_list: ] || { cpus=$value; break; }
	done 2>/dev/null < "$dir/status"
	cg=
	if [ -r "$dir/cgroup" ]; then
		while IFS= read -r line; do
			case "$line" in 0::*) cg=${line#0::}; break ;; esac
		done < "$dir/cgroup"
	fi
	echo "${39} ${38} ${17} ${cpus:-?} ${cg:-?}"
}

# whether a thread reads back at <priority> (0: SCHED_OTHER at BE_NICE) on
# <cpu> alone, as napi put it
took() { # <pid> <priority> <cpu>
	s=$(thread_state "$1") || return 1
	# shellcheck disable=SC2086 # thread_state's fields
	set -- "$2" "$3" $s
	[ "$6" = "$2" ] || return 1
	if [ "$1" -gt 0 ]; then [ "$3" = 1 ] && [ "$4" = "$1" ]
	else [ "$3" = 0 ] && [ "$5" = "$BE_NICE" ]; fi
}

# one napi-verify line: <what> <pid> <want policy 1|0> <want priority> <want cpu>
verify_line() {
	s=$(thread_state "$2") || { echo "  FAIL  $1 pid $2: gone"; vfails=$((vfails + 1)); return; }
	set -- "$1" "$2" "$3" "$4" "$5" $s
	# a kernel thread, in the root cgroup like every other
	if [ "$3" = 1 ]; then
		want="SCHED_FIFO $4 CPU $5 cgroup /"
		ok=$([ "$6" = 1 ] && [ "$7" = "$4" ] && [ "$9" = "$5" ] && [ "${10}" = / ] && echo 1)
	else
		want="SCHED_OTHER nice $4 CPU $5 cgroup /"
		ok=$([ "$6" = 0 ] && [ "$8" = "$4" ] && [ "$9" = "$5" ] && [ "${10}" = / ] && echo 1)
	fi
	case "$6" in 0) have="SCHED_OTHER" ;; 1) have="SCHED_FIFO" ;; 2) have="SCHED_RR" ;; *) have="policy $6" ;; esac
	if [ -n "$ok" ]; then v="  ok  "; else v="  FAIL"; vfails=$((vfails + 1)); fi
	echo "$v  $1 pid $2: $have prio $7 nice $8 CPU $9 cgroup ${10}; want $want"
}

# a napi-verify failure without a thread
verify_fail() { echo "  FAIL  $*"; vfails=$((vfails + 1)); }

# AVB_LOOPS: am65-cpsw's combined-napi (the private flag, and the map
# combined_napi_flows "-1,-1,-1,3,...": TX channel c served by RX flow f's
# NAPI), which milan-mediad -Z turns on before its sockets bind and off when it
# stops. On, it names class A's TX channel alone, served by the talker loop's
# RX flow, whose thread napi placed at class A's priority; off, the queues are
# served as milan-napi names them. The queues' NAPI IDs never show it: a TX
# channel keeps naming its own NAPI, whose thread then has no work.
verify_combined() {
	flag=$($ETHTOOL --show-priv-flags "$IF" 2>/dev/null | sed -n 's/^combined-napi[[:space:]]*:[[:space:]]*//p')
	if [ "$flag" != on ]; then
		echo "  info  combined-napi ${flag:-not offered by $IF}: each TX channel by its own NAPI (milan-mediad -Z turns it on)"
		return
	fi
	IFS= read -r m < "$SYS/module/ti_am65_cpsw_nuss/parameters/combined_napi_flows" 2>/dev/null ||
		{ verify_fail "combined-napi on, but its map combined_napi_flows cannot be read"; return; }
	c=0
	none=1
	for f in $(echo "$m" | tr ',' ' '); do
		if [ "$f" -ge 0 ] 2>/dev/null; then
			none=
			if [ "$c" = "$TX_CHANNEL" ] && [ "$f" = "$LOOP_RX" ]; then
				echo "  ok    combined-napi $m: tx $c served by rx $f's NAPI, the talker loop's (above)"
			else
				verify_fail "combined-napi $m: tx $c served by rx $f's NAPI, not class A's tx $TX_CHANNEL by the talker loop's rx $LOOP_RX (AVB_XSK)"
			fi
		fi
		c=$((c + 1))
	done
	[ -z "$none" ] || echo "  info  combined-napi on, map $m: each TX channel by its own NAPI"
}

# one relay thread's line
verify_relay() { # <name> <pid>
	if [ "$RELAY_PRIO" -gt 0 ] 2>/dev/null; then
		verify_line "$1 (relay)" "$2" 1 "$RELAY_PRIO" "$USB_NET_CPU"
	else
		verify_line "$1 (relay)" "$2" 0 0 "$USB_NET_CPU"
	fi
}

napi_verify() {
	vfails=0
	# the layout, and the owner's order with the relay in it, each tier
	# strictly below the one above it, the best effort time-shared or below
	# every other
	plan_relay=$(plan relay)
	if echo "$plan_relay" | grep -q '^E '; then
		echo "$plan_relay" | sed -n 's/^O \([rt]x\) /  info  \1 priorities: /p'
		echo "$plan_relay" | sed -n 's/^E /  FAIL  layout: /p'
		vfails=$((vfails + $(echo "$plan_relay" | grep -c '^E ')))
	else
		echo "$plan_relay" | sed -n "s/^O \\([rt]x\\) /  ok    \\1 priorities in the owner's order: /p"
		echo "  info  class A's TX thread wanted at $A_TX_PRIO, $([ "$A_TX_PRIO" -gt "$MEDIAD_PRIO" ] && echo above || echo below) milan-talker's $MEDIAD_PRIO (AVB_MEDIAD_PRIO)"
		PLAN=$plan_relay
		map=$(napi_map)
		if echo "$map" | grep -q '^E '; then
			echo "$map" | sed -n 's/^E /  FAIL  unresolved: /p'
			vfails=$((vfails + $(echo "$map" | grep -c '^E ')))
		else
			while read -r k q id p prio cpu role; do
				if [ "$prio" -gt 0 ]; then
					verify_line "$IF $k $q NAPI $id ($role)" "$p" 1 "$prio" "$cpu"
				else
					verify_line "$IF $k $q NAPI $id ($role)" "$p" 0 "$BE_NICE" "$cpu"
				fi
			done <<-EOF
			$(placed "$map" "$PLAN")
			EOF
			[ -z "${AVB_LOOPS:-}" ] || verify_combined
		fi
	fi
	# usbnet's relay: usb0's poll threads and the backlog thread of its CPU,
	# each required once the gadget is up
	if [ -d "$SYS/class/net/$USB_NET" ]; then
		npoll=0
		nbacklog=0
		for d in "$PROC"/[0-9]*; do
			comm_of "$d/comm"
			case "$name" in
			napi/"$USB_NET"-*) npoll=$((npoll + 1)) ;;
			backlog_napi/"$USB_NET_CPU") nbacklog=$((nbacklog + 1)) ;;
			*) continue ;;
			esac
			verify_relay "$name" "${d#"$PROC"/}"
		done
		[ "$npoll" -gt 0 ] || verify_fail "no napi/$USB_NET-* thread: $USB_NET's poll is not threaded (avb-irq.sh usbnet)"
		[ "$nbacklog" -gt 0 ] || verify_fail "no backlog_napi/$USB_NET_CPU thread: where $USB_NET's frames are steered, nothing at the relay's priority"
	elif [ "$CONTROL_RELAY" = yes ]; then
		verify_fail "no $USB_NET: the control relay's gadget is not up (AVB_CONTROL_RELAY=yes)"
	else
		echo "  info  no $USB_NET and AVB_CONTROL_RELAY=$CONTROL_RELAY: no relay to check"
	fi
	if [ "$vfails" -eq 0 ]; then
		echo "avb-irq: napi-verify: PASS"
		return 0
	fi
	echo "avb-irq: napi-verify: FAIL ($vfails)"
	return 1
}

# one sample for check: "T <thread id> <comm> <allowed CPUs> <policy> <priority>
# <voluntary switches>" for each eth0 NAPI thread and the talker and listener
# threads, "I <tx|rx> <n> <count>" for each DMA channel's interrupt, summed
# over the CPUs
check_sample() {
	for t in "$PROC"/[0-9]*/task/[0-9]*; do
		c=$(cat "$t/comm" 2>/dev/null) || continue
		case "$c" in napi/"$IF"-*|milan-talker|milan-listener) ;; *) continue ;; esac
		# stat's fields 40 and 41, the real-time priority and the policy; the
		# comm (field 2) cut away first, as it may hold a space
		set -- $(sed 's/^.*) //' "$t/stat")
		shift 37
		echo "T ${t##*/} $c $(sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' "$t/status") $2 $1" \
			"$(sed -n 's/^voluntary_ctxt_switches:[[:space:]]*//p' "$t/status")"
	done
	MATCH="$MATCH" awk '
		BEGIN { re = ENVIRON["MATCH"]; sub(/\$$/, "", re) }
		$1 ~ /^[0-9]+:$/ {
			name = $NF
			sub(re, "", name)
			if (name !~ /^-(tx|rx)[0-9]+$/ || $NF == name) next
			n = 0
			for (i = 2; i <= NF && $i ~ /^[0-9]+$/; i++) n += $i
			print "I", substr(name, 2, 2), substr(name, 4), n
		}' "$PROC/interrupts"
}

check() { # [seconds]
	s=${1:-5}
	# the layout, then the threads by queue, as napi takes them (milan-napi),
	# never by name
	map=$(plan)
	echo "$map" | grep -q '^E ' || map=$(napi_map)
	if echo "$map" | grep -q '^E '; then
		echo "$map" | sed -n 's/^E /avb-irq: check: unresolved: /p'
		echo "avb-irq: check: the NAPI threads of $IF are not all named by their queues in the layout: FAIL"
		return 1
	fi
	rx=$(echo "$map" | awk -v f="$RX_FLOW" '$2 == "rx" && $3 == f { print $5 }')
	tx=$(echo "$map" | awk -v c="$TX_CHANNEL" '$2 == "tx" && $3 == c { print $5 }')
	txset=$(echo "$map" | awk '$2 == "tx" { printf "%s ", $5 }')
	before_sample=$(check_sample)
	$SLEEP "$s"
	after_sample=$(check_sample)
	printf '%s\n' "$before_sample" "--" "$after_sample" | awk -v ifc="$IF" -v txc="$TX_CHANNEL" -v rxf="$RX_FLOW" -v rxpid="$rx" \
		-v txpid="$tx" -v txset="$txset" -v txcpu="$TX_CPU" -v rxcpu="$RX_CPU" -v prio="$NAPI_PRIO" \
		-v txprio="$A_TX_PRIO" -v talkprio="$MEDIAD_PRIO" -v s="$s" '
		$1 == "--" { second = 1; next }
		$1 == "T" {
			k = $2
			if (!second) { before_wakes[k] = $7; next }
			comm[k] = $3; cpus[k] = $4; pol[k] = $5; pr[k] = $6; wake_delta[k] = $7 - before_wakes[k]
			if ($3 == "milan-talker") talker = $6
			if ($3 == "milan-listener") listener = $6
			next
		}
		$1 == "I" {
			if (!second) { before_irqs[$2, $3] = $4; next }
			irq_delta[$2, $3] = $4 - before_irqs[$2, $3]
			if ($2 == "tx") txs[$3] = 1
			next
		}
		# the thread on its CPU at its priority, and on the wanted side ("above"
		# or "below") of the priority the program it serves runs at, when seen
		function place(what, k, cpu, want, served, aname, side,    ok, is, rel) {
			is = (pr[k] + 0 > served + 0 ? "above" : pr[k] + 0 == served + 0 ? "at" : "below")
			ok = (cpus[k] == cpu && pol[k] == 1 && pr[k] == want && (served == "" || is == side))
			rel = (served == "" ? "no " aname " seen" : is " " aname "'"'"'s " served (is == side ? "" : " (want it " side ")"))
			printf "avb-irq: check: %s: pid %s on CPU %s, policy %s priority %s, %s%s: %s\n", what, k, cpus[k],
				pol[k], pr[k], rel, ", want CPU " cpu " SCHED_FIFO " want, ok ? "PASS" : "FAIL"
			return ok
		}
		END {
			fail = 0
			# the TX threads milan-napi names, by wakes, and the TX channels by
			# interrupts, each most first: with class A traffic its channel
			# leads and its thread must be the busiest
			thread_count = split(txset, ranked_threads, " ")
			for (i = 1; i <= thread_count; i++) for (j = i + 1; j <= thread_count; j++)
				if (wake_delta[ranked_threads[j]] > wake_delta[ranked_threads[i]]) { t = ranked_threads[i]; ranked_threads[i] = ranked_threads[j]; ranked_threads[j] = t }
			channel_count = 0
			for (c in txs) { channel_count++; ranked_channels[channel_count] = c }
			for (i = 1; i <= channel_count; i++) for (j = i + 1; j <= channel_count; j++)
				if (irq_delta["tx", ranked_channels[j]] > irq_delta["tx", ranked_channels[i]]) { t = ranked_channels[i]; ranked_channels[i] = ranked_channels[j]; ranked_channels[j] = t }
			if (irq_delta["tx", txc] <= 0) {
				printf "avb-irq: check: no interrupt of TX channel %s in %s s: no class A traffic, its thread'"'"'s wakes not cross-checked\n", txc, s
			} else if (ranked_channels[1] != txc) {
				printf "avb-irq: check: TX channel %s took %d interrupts, below channel %s'"'"'s %d: its thread'"'"'s wakes not cross-checked\n",
					txc, irq_delta["tx", txc], ranked_channels[1], irq_delta["tx", ranked_channels[1]]
			} else {
				for (i = 1; i <= channel_count && i <= thread_count; i++)
					printf "avb-irq: check: TX channel %s: %d interrupts in %s s; TX NAPI thread pid %s: %d wakes\n",
						ranked_channels[i], irq_delta["tx", ranked_channels[i]], s, ranked_threads[i], wake_delta[ranked_threads[i]]
				if (ranked_threads[1] != txpid) {
					printf "avb-irq: check: TX channel %s'"'"'s thread by its wakes is pid %s, but milan-napi names pid %s: FAIL\n", txc, ranked_threads[1], txpid
					fail = 1
				}
			}
			k = txpid
			if (!(k in comm)) {
				printf "avb-irq: check: TX channel %s: thread pid %s not seen: FAIL\n", txc, k
				exit 1
			}
			if (!place("TX channel " txc " (class A)", k, txcpu, txprio, talker, "milan-talker",
				txprio + 0 > talkprio + 0 ? "above" : "below")) fail = 1
			if (rxpid == "" || !(rxpid in comm)) {
				printf "avb-irq: check: RX flow %s: no threaded NAPI named: FAIL\n", rxf
				fail = 1
			} else {
				printf "avb-irq: check: RX flow %s: %d interrupts in %s s; pid %s: %d wakes\n", rxf, irq_delta["rx", rxf], s,
					rxpid, wake_delta[rxpid]
				if (!place("RX flow " rxf " (AVTP)", rxpid, rxcpu, prio, listener, "milan-listener", "below")) fail = 1
			}
			exit fail
		}'
}

# the threads of the interrupts matching $1 at SCHED_FIFO $2, a threaded half
# (irq/<n>-s-<name>) one below; nothing to set before the interrupt exists
irqprio() { # <pattern> <priority>
	rc=0
	for n in $(irqs "$1" | cut -d' ' -f1); do
		for p in $(pidof_irq "$n"); do
			name=$(cat "$PROC/$p/comm")
			case "$name" in
			irq/"$n"-s-*) prio=$(($2 - 1)) ;;
			*) prio=$2 ;;
			esac
			if $CHRT -f -p "$prio" "$p" > /dev/null; then
				echo "avb-irq: $name at SCHED_FIFO $prio"
			else
				echo "avb-irq: $name refuses SCHED_FIFO $prio" >&2
				rc=1
			fi
		done
	done
	return $rc
}

# the USB device controller's interrupt threads at USB_PRIO; 0: as they are
usbprio() {
	[ "$USB_PRIO" -gt 0 ] || { echo "avb-irq: USB interrupt threads at the kernel's priorities"; return 0; }
	irqprio "$USB_PRIO_MATCH" "$USB_PRIO"
}

# the SD card's interrupt threads at MMC_PRIO; 0: as they are
mmcprio() {
	[ "$MMC_PRIO" -gt 0 ] || { echo "avb-irq: SD card interrupt threads at the kernel's priorities"; return 0; }
	irqprio "$MMC_MATCH" "$MMC_PRIO"
}

# every RX queue of the gadget's network interface steered to USB_NET_CPU, and
# its NAPI poll's thread there; none to steer before the gadget is up. Once it
# is up, all or nothing: the backlog thread is looked for before anything is
# written, and on any refusal the RX queues' rps_cpus, threaded NAPI and the
# threads that were there before go back as they were (read back), the
# failure goes to the system log (daemon.err) and usbnet exits 1.
# Each outcome is recorded in $RUN/relay: "placed", "deferred" (no usb0 yet)
# or "refused". A refusal is fail closed, also when it comes late (the gadget
# up only at S99usb_gadgets, whose pin's exit nothing reads, after S95avb
# started gPTP and the bridge): S95avb nostack stops the bridge and gPTP, and
# S99bootgood marks no slot good without "placed" (AVB_CONTROL_RELAY=yes).
usbnet() {
	if usbnet_place; then
		if [ -d "$SYS/class/net/$USB_NET/queues" ]; then relay_state placed; else relay_state deferred; fi
		return 0
	fi
	relay_state refused
	if [ -x "$S95" ]; then
		"$S95" nostack "$USB_NET's control relay not placed (avb-irq.sh usbnet)" ||
			echo "avb-irq: usbnet: $S95 nostack failed" >&2
	else
		echo "avb-irq: usbnet: no $S95 to stop the AVB stack with" >&2
	fi
	return 1
}

# <placed|deferred|refused> into $RUN/relay; a record that cannot be written
# is said, and the step's exit stays its placement's
relay_state() {
	{ mkdir -p "$RUN" && echo "$1" > "$RUN/relay"; } 2>/dev/null ||
		echo "avb-irq: usbnet: the relay's state ($1) not recorded in $RUN/relay" >&2
}

usbnet_place() {
	q=$SYS/class/net/$USB_NET/queues
	if [ ! -d "$q" ]; then
		echo "avb-irq: no $USB_NET yet, its receive is steered once the gadget is up"
		return 0
	fi
	bpid=
	for d in "$PROC"/[0-9]*; do
		comm_of "$d/comm"
		[ "$name" = "backlog_napi/$USB_NET_CPU" ] && bpid=${d#"$PROC"/}
	done
	if [ -z "$bpid" ]; then
		usbnet_fail "no backlog_napi/$USB_NET_CPU thread, where $USB_NET's frames are steered: nothing changed"
		return 1
	fi
	t=$SYS/class/net/$USB_NET/threaded
	was_threaded=$(cat "$t" 2>/dev/null)
	# what goes back on a refusal: each RX queue's rps_cpus, the backlog
	# thread and, with threaded NAPI already on, the poll threads
	saved_rps=
	for r in "$q"/rx-*; do saved_rps="$saved_rps$r $(cat "$r/rps_cpus" 2>/dev/null)
"; done
	saved=
	for d in "$PROC"/[0-9]*; do
		comm_of "$d/comm"
		case "$name" in napi/"$USB_NET"-*|backlog_napi/"$USB_NET_CPU") ;; *) continue ;; esac
		if s=$(thread_state "${d#"$PROC"/}"); then saved="$saved${d#"$PROC"/} $s
"
		else
			usbnet_fail "the state of $name (${d#"$PROC"/}) cannot be read, so it could not be put back: nothing changed"
			return 1
		fi
	done
	mask=$(printf '%x' $((1 << USB_NET_CPU)))
	rc=0
	for r in "$q"/rx-*; do
		if echo "$mask" > "$r/rps_cpus" 2>/dev/null; then
			echo "avb-irq: $USB_NET ${r##*/} received on CPU $USB_NET_CPU (rps_cpus $mask)"
		else
			echo "avb-irq: $USB_NET ${r##*/} refuses rps_cpus $mask" >&2
			rc=1
		fi
	done
	turned=
	if [ "$rc" -eq 0 ] && [ "$was_threaded" != 1 ]; then
		if echo 1 > "$t" 2>/dev/null; then
			turned=1
			echo "avb-irq: $USB_NET threaded NAPI on"
		else
			echo "avb-irq: $USB_NET has no NAPI poll (u_ether without ncm-patches/0003):" \
				"its network work stays in the USB controller's interrupt thread" >&2
			rc=1
		fi
	fi
	if [ "$rc" -eq 0 ]; then
		found=0
		for d in "$PROC"/[0-9]*; do
			comm_of "$d/comm"
			case "$name" in
			napi/"$USB_NET"-*) ;;
			*) continue ;;
			esac
			found=1
			p=${d#"$PROC"/}
			if $TASKSET -pc "$USB_NET_CPU" "$p" > /dev/null; then
				echo "avb-irq: $USB_NET NAPI thread $p on CPU $USB_NET_CPU"
			else
				echo "avb-irq: $USB_NET NAPI thread $p refuses CPU $USB_NET_CPU" >&2
				rc=1
			fi
		done
		if [ "$found" -eq 0 ]; then
			echo "avb-irq: $USB_NET has threaded NAPI but no napi/$USB_NET-* thread" >&2
			rc=1
		fi
	fi
	[ "$rc" -eq 0 ] && { relayprio || rc=1; }
	[ "$rc" -eq 0 ] && return 0
	# put back what was there before usbnet, then read it back
	back=
	while read -r r m; do
		[ -n "$r" ] || continue
		{ echo "$m" > "$r/rps_cpus"; } 2>/dev/null
		now=$(cat "$r/rps_cpus" 2>/dev/null)
		if [ "$now" != "$m" ]; then
			echo "avb-irq: $USB_NET ${r##*/} not put back: rps_cpus $now, was $m" >&2
			back="$back ${r##*/}"
		fi
	done <<-EOF
	$saved_rps
	EOF
	if [ -n "$turned" ]; then
		{ echo 0 > "$t"; } 2>/dev/null
		if [ "$(cat "$t" 2>/dev/null)" = 1 ]; then
			echo "avb-irq: $USB_NET refuses threaded NAPI off" >&2
			back="$back threaded"
		fi
	fi
	restore_threads <<-EOF
	$saved
	EOF
	[ -z "$notback" ] || back="$back pid$notback"
	if [ -z "$back" ]; then
		usbnet_fail "$USB_NET's relay not placed (above): rps_cpus, threaded NAPI${turned:+ (off again)} and the threads there before put back as they were (read back)"
	else
		usbnet_fail "$USB_NET's relay not placed (above), and NOT all put back:$back"
	fi
	return 1
}

# a usbnet failure, said on stderr and in the system log
usbnet_fail() { # <summary>
	echo "avb-irq: usbnet: FAIL: $1" >&2
	$LOGGER -t avb-irq -p daemon.err "usbnet: FAIL: $1" 2>/dev/null
}

# The relay's threads at RELAY_PRIO: usb0's poll and USB_NET_CPU's backlog
# thread, where receive packet steering hands usb0's frames and the relay's
# copies on. 0: SCHED_OTHER, time-shared (measured: the relayed ATDECC then
# misses its bound under a USB flood).
relayprio() {
	if [ "$RELAY_PRIO" -gt 0 ]; then rset="-f -p $RELAY_PRIO" rwhat="SCHED_FIFO $RELAY_PRIO"
	else rset="-o -p 0" rwhat="SCHED_OTHER, time-shared (AVB_RELAY_PRIO=0)"; fi
	rrc=0
	rpoll=0
	rbacklog=0
	for d in "$PROC"/[0-9]*; do
		comm_of "$d/comm" || continue
		case "$name" in
		napi/"$USB_NET"-*|backlog_napi/"$USB_NET_CPU") ;;
		*) continue ;;
		esac
		case "$name" in napi/*) rpoll=1 ;; *) rbacklog=1 ;; esac
		p=${d#"$PROC"/}
		# shellcheck disable=SC2086 # rset: chrt's policy and priority, split
		if $CHRT $rset "$p" > /dev/null; then
			echo "avb-irq: $name ($p) at $rwhat"
		else
			echo "avb-irq: $name ($p) refuses $rwhat" >&2
			rrc=1
		fi
	done
	# both are the relay's path: one missing is a failure, not a skip
	if [ "$rpoll" -eq 0 ]; then
		echo "avb-irq: no napi/$USB_NET-* thread to set at $rwhat" >&2
		rrc=1
	fi
	if [ "$rbacklog" -eq 0 ]; then
		echo "avb-irq: no backlog_napi/$USB_NET_CPU thread to set at $rwhat" >&2
		rrc=1
	fi
	return $rrc
}

status() {
	for m in "$MATCH" "$USB_MATCH" "$MMC_MATCH"; do
		irqs "$m" | while read -r n name; do
			irq_cpus=$(cat "/proc/irq/$n/effective_affinity_list" 2>/dev/null)
			threads=""
			for t in $(pidof_irq "$n"); do
				cpus=$(sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' "/proc/$t/status")
				threads="$threads $cpus"
			done
			echo "$n $name -> CPU $irq_cpus, threads on CPU${threads:- none}"
		done
	done
	echo "threaded NAPI on $IF: $(cat "/sys/class/net/$IF/threaded" 2>/dev/null)"
	# every RX and TX queue's thread, by the NAPI milan-napi names for it
	$NAPI_LIST "$IF" 2>/dev/null | while read -r type q _ id _ pid; do
		if [ "$id" = 0 ]; then
			echo "$type $q: no NAPI named"
		elif [ "$pid" -gt 0 ] 2>/dev/null; then
			cpus=$(sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' "/proc/$pid/status")
			echo "$type $q NAPI $id: pid $pid on CPU $cpus, $($CHRT -p "$pid" | tail -1 | sed 's/.*: //')"
		else
			echo "$type $q NAPI $id: not threaded"
		fi
	done
	for r in "$SYS/class/net/$USB_NET/queues"/rx-*; do
		[ -r "$r/rps_cpus" ] && echo "$USB_NET ${r##*/} rps_cpus $(cat "$r/rps_cpus")"
	done
	for d in "$PROC"/[0-9]*; do
		comm_of "$d/comm" || continue
		case "$name" in
		napi/"$USB_NET"-*)
			p=${d#"$PROC"/}
			echo "$USB_NET NAPI: pid $p on CPU $(sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' "$d/status")," \
				"$($CHRT -p "$p" | tail -1 | sed 's/.*: //')"
			;;
		esac
	done
}

# Stable machine-readable receipt, each RX and TX queue's thread as milan-napi
# names it ("<rx|tx> <queue> unresolved (...)" for one it names no thread
# for), then the relay's threads. DMA IRQs have no thread (IRQF_NO_THREAD), so
# record their effective affinity separately instead of inventing an
# IRQ-thread priority. Then the same pairing napi and napi-verify use: every
# RX and TX queue in sysfs named once, each with a NAPI ID and a napi/IF-*
# thread of its own, and every such thread one of them; with usb0 up, its
# poll thread and the backlog thread each present (without usb0, the relay is
# missing unless AVB_CONTROL_RELAY is not yes); then the layout (plan) and
# the priorities the rows show, with flexptpd's when it runs, in the owner's
# order (measured_order). milan-napi is asked once, and the rows judged are
# the rows printed. Each problem is an "unresolved: ..." line after the rows.
# Exit 1 on any.
readback() {
	irqs 'ethernet-(rx|tx)[0-7]$' | while read -r n name; do
		requested=$(cat "$PROC/irq/$n/smp_affinity_list" 2>/dev/null || echo missing)
		effective=$(cat "$PROC/irq/$n/effective_affinity_list" 2>/dev/null || echo missing)
		# INTA dispatches children through shared VINT parents. Its child
		# chip refuses set_affinity and leaves the effective mask empty.
		chip=$(cat "$SYS/kernel/irq/$n/chip_name" 2>/dev/null || echo missing)
		[ -n "$effective" ] || effective=unavailable
		threads=$(pidof_irq "$n" | tr '\n' ',')
		echo "irq $n name $name requested ${requested:-missing} effective $effective threads ${threads:-none} chip $chip"
	done
	# milan-napi once: these rows are printed, then judged
	rows=$($NAPI_LIST "$IF")
	rrc=$?
	nfail=$rrc
	[ "$rrc" -eq 0 ] || echo "avb-irq: readback: milan-napi $IF failed (exit $rrc)" >&2
	printed=
	while read -r type q _ id _ pid; do
		[ -n "$type" ] || continue
		if [ "${id:-0}" = 0 ]; then
			echo "$type $q unresolved (no NAPI ID)"
			rrc=1
		elif r=$(thread_row "$type" "$q" "$pid"); then
			echo "$r"
			printed="$printed$r
"
		else
			echo "$type $q unresolved (NAPI $id, no thread)"
			rrc=1
		fi
	done <<-EOF
	$rows
	EOF
	npoll=0
	nbacklog=0
	gptpd=
	for d in "$PROC"/[0-9]*; do
		comm_of "$d/comm"
		case "$name" in
		napi/"$USB_NET"-*|backlog_napi/"$USB_NET_CPU")
			r=$(thread_row relay "$name" "${d#"$PROC"/}") || continue
			echo "$r"
			printed="$printed$r
"
			case "$name" in napi/*) npoll=$((npoll + 1)) ;; *) nbacklog=$((nbacklog + 1)) ;; esac
			;;
		flexptpd) gptpd=$(thread_row gptp flexptpd "${d#"$PROC"/}") ;;
		esac
	done
	# the rows printed against sysfs and the threads, as napi pairs them
	problems=$(napi_map "" given | sed -n 's/^E //p')
	[ "$nfail" -eq 0 ] || problems="$problems
milan-napi $IF failed (exit $nfail)"
	# the layout, then the priorities of the rows printed (and flexptpd's) in
	# the owner's order, each queue's tier by the layout
	PLAN=$(plan relay)
	lay=$(printf '%s\n' "$PLAN" | sed -n 's/^E /layout: /p')
	if [ -n "$lay" ]; then
		problems="$problems
$lay"
	else
		problems="$problems
$(printf '%s\n%s\n%s\n' "$PLAN" "$printed" "$gptpd" | measured_order)"
	fi
	if [ -d "$SYS/class/net/$USB_NET" ]; then
		[ "$npoll" -gt 0 ] || problems="$problems
no napi/$USB_NET-* thread: $USB_NET's poll is not threaded"
		[ "$nbacklog" -gt 0 ] || problems="$problems
no backlog_napi/$USB_NET_CPU thread: where $USB_NET's frames are steered"
	elif [ "$CONTROL_RELAY" = yes ]; then
		problems="$problems
no $USB_NET: the control relay's gadget is not up (AVB_CONTROL_RELAY=yes)"
	fi
	problems=$(printf '%s\n' "$problems" | sed '/^$/d')
	if [ -n "$problems" ]; then
		printf '%s\n' "$problems" | sed 's/^/unresolved: /'
		rrc=1
	fi
	[ "$rrc" -eq 0 ]
}
# "order: ..." for each pair of tiers whose priorities, as the rows of
# readback show them, are out of the owner's order: class A > gPTP (with
# flexptpd) > MRP > ATDECC > the relay > interactive > the best effort, each
# tier's lowest above the next ones' highest (SCHED_OTHER counts as 0). Each
# queue's tier by the P lines of plan; a queue no P line names is unresolved.
measured_order() {
	awk '
		function m(what, t, pol, p,  v) {
			v = (pol == 1 || pol == 2) ? p + 0 : 0
			if (!(t in lo) || v < lo[t]) { lo[t] = v; low[t] = what }
			if (!(t in hi) || v > hi[t]) { hi[t] = v; high[t] = what }
		}
		$1 == "P" { k = $2 " " $3; $1 = $2 = $3 = $4 = $5 = ""; sub(/^ +/, ""); role[k] = $0; next }
		($1 == "rx" || $1 == "tx") && $3 == "pid" {
			k = $1 " " $2
			if (!(k in role)) { print "order: " k " is in no role of the layout"; next }
			t = role[k]; t = (t ~ /^class A/ ? "class_A" : (t == "best effort" ? "best_effort" : t))
			m(k " (" role[k] ")", t, $6, $8); next
		}
		$1 == "relay" && $3 == "pid" { m($2, "relay", $6, $8); next }
		$1 == "gptp" && $3 == "pid" { m("flexptpd (pid " $4 ")", "gPTP", $6, $8); next }
		END {
			n = split("class_A gPTP MRP ATDECC relay interactive best_effort", o, " ")
			for (i = 1; i <= n; i++) for (j = i + 1; j <= n; j++)
				if ((o[i] in lo) && (o[j] in hi) && lo[o[i]] <= hi[o[j]])
					print "order: " low[o[i]] " at " lo[o[i]] ", not above " high[o[j]] " at " hi[o[j]] \
					    " (" o[i] " over " o[j] ", the owner'"'"'s order)"
		}'
}

thread_row() {
	[ "$3" -gt 0 ] 2>/dev/null && [ -r "$PROC/$3/stat" ] || return 1
	kind=$1 queue=$2 pid=$3
	set -- $(sed 's/^.*) //' "$PROC/$pid/stat")
	nice=${17}
	shift 37
	echo "$kind $queue pid $pid policy $2 prio $1 cpu $(sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' "$PROC/$pid/status") nice $nice"
}

case "${1:-pin}" in
readback) readback ;;
napi-verify) napi_verify ;;
pin)
	pin "$MATCH" "$CPU"
	pin "$USB_MATCH" "$USB_CPU"
	pin "$MMC_MATCH" "$MMC_CPU"
	usbprio
	mmcprio
	# the control relay's placement decides pin's exit (S95avb stops on it)
	usbnet
	;;
usbprio)
	usbprio
	;;
mmcprio)
	mmcprio
	;;
napi)
	napi
	;;
check)
	check "${2:-5}"
	;;
usbnet)
	usbnet
	;;
status)
	status
	;;
*)
	echo "usage: $0 [pin|napi|napi-verify|check [seconds]|usbprio|mmcprio|usbnet|status|readback]" >&2
	exit 1
	;;
esac
