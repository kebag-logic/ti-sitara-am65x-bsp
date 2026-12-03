#!/bin/sh
# Place interrupt and NAPI work to protect real-time media deadlines.
# Usage: avb-irq.sh [pin|napi|check [seconds]|usbprio|mmcprio|usbnet|status|readback].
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
#   threads (59) and flexptpd (53) while the isochronous audio requests ran
#   out. 62 lifts it above them and stays below the playout (69) beside the
#   controller on AVB_USB_IRQ_CPU. 0 leaves the kernel's priorities.
#
# mmcprio
#   The SD card's interrupt threads (AVB_MMC_IRQ_MATCH, mmc1: the root file
#   system and the saved-state journal in /data) at SCHED_FIFO
#   AVB_MMC_IRQ_PRIO (30), its threaded half one below: under milan-ctrld
#   (40), flexptpd (53) and CPU 0's NAPI threads (59), over every task of the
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
#   without the poll. S99usb_gadgets runs pin again once the gadget is up.
#   The poll's thread and that CPU's backlog thread (backlog_napi/<cpu>, where
#   receive packet steering lands usb0's frames and the control relay's
#   copies) at SCHED_FIFO AVB_RELAY_PRIO (20): the relayed ATDECC (AECP from
#   a controller on the USB host) above eth0's best effort (AVB_NAPI_BE_PRIO),
#   below every control thread. 0 leaves them time-shared.
#
# napi
#   Q8 threaded NAPI: class A TX7 CPU1 / RX2 CPU2 at FIFO68; gPTP TX6
#   RX5 CPU0 at 66; MRP TX5 RX6 CPU0 at 58; ATDECC TX4 RX4 at 39;
#   interactive TX1 RX7 at 2; all remaining channels/flows at 1 on CPU0.
#   RX7 is IP/PCP1 only; untagged interactive IP shares bulk RX1.
#   DMA IRQs use IRQF_NO_THREAD: no IRQ thread priority exists. INTA may
#   refuse affinity; NAPI affinity is independently set and read back.
#   Run after avb-shaper.sh, with streams stopped. Toggle threaded NAPI so
#   creation order identifies TX threads after the channel count changes.
#
# check [seconds]
#   With the streams running, whether the layout napi set holds: the class A
#   TX channel's NAPI thread on AVB_RT_CPU and the AVTP RX flow's on
#   AVB_RX_CPU, each at SCHED_FIFO AVB_NAPI_PRIO, below milan-talker's and
#   milan-listener's priority. A TX NAPI has no NAPI ID, so the check names a
#   TX channel's thread by what it does over the window (5 s): ranked by wakes,
#   the "napi/IF-0" threads pair with the TX channels ranked by interrupts.
#   The class A channel must take the most, as it does with the streams up.
#   Exit 0 = the layout holds, 1 = it does not, 2 = no class A traffic to tell.
#
# status
#   Where each interrupt and NAPI thread may run.
#
# usage: avb-irq.sh [pin|napi|check [seconds]|usbprio|mmcprio|usbnet|status|readback]

ENV_FILE=${AVB_ENV:-/etc/avb/avb.env}
if [ -r "$ENV_FILE" ]; then . "$ENV_FILE"; fi

# sysfs and procfs, chrt, taskset, milan-napi and the check's sleep (tests run
# napi, check, usbnet and usbprio on trees of their own)
SYS=${AVB_SYSFS:-/sys}
PROC=${AVB_PROC:-/proc}
CHRT=${AVB_CHRT:-chrt}
TASKSET=${AVB_TASKSET:-taskset}
NAPI_LIST=${AVB_NAPI_LIST:-milan-napi}
SLEEP=${AVB_SLEEP:-sleep}
IF=${AVB_INTERFACE:-eth0}
CPU=${AVB_IRQ_CPU:-0}
MATCH=${AVB_IRQ_MATCH:-'8000000\.ethernet$'}
USB_CPU=${AVB_USB_IRQ_CPU:-3}
USB_MATCH=${AVB_USB_IRQ_MATCH:-'dwc3|xhci-hcd'}
NAPI_PRIO=${AVB_NAPI_PRIO:-68}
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
BE_NAPI_PRIO=${AVB_NAPI_BE_PRIO:-1}
RELAY_PRIO=${AVB_RELAY_PRIO:-20}
TX_CPU=${AVB_RT_CPU:-1}
RX_CPU=${AVB_RX_CPU:-2}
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
		name=$(cat "$c" 2>/dev/null)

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

# the TX NAPI threads, by channel: TX NAPIs have no NAPI ID (netif_napi_add_tx
# keeps them out of the NAPI hash), so the netdev family cannot name them, and
# each thread is "napi/IF-0". Turning threaded NAPI on makes a thread for
# every NAPI in the device's list, in list order, and a NAPI without an ID
# joins that list at its head (net/core/dev.c netif_set_threaded,
# netif_napi_dev_list_add): the TX channels, made 0 .. n-1, are listed the
# last channel first. So, with the threads made at that switch (napi sees to
# it), "napi/IF-0" threads sorted by pid are channels n-1 .. 0.
# <channel> -> its thread's pid
tx_thread() {
	n=$(ls -d "$SYS/class/net/$IF"/queues/tx-* 2>/dev/null | wc -l)
	for d in "$PROC"/[0-9]*; do
		[ "$(cat "$d/comm" 2>/dev/null)" = "napi/$IF-0" ] && echo "${d#"$PROC"/}"
	done | sort -n | awk -v n="$n" -v c="$1" 'NR == n - c { print }'
}

napi() {
	t=$SYS/class/net/$IF/threaded
	# A NAPI added while threaded NAPI is on gets its thread at once, the
	# channels in the order they are made (netif_napi_add_weight_locked), the
	# reverse of the list's: after a TX channel count changed under it, the pid
	# order would name channel 0's thread as channel 1's. Off and on again
	# makes every thread anew, in list order.
	if [ "$(cat "$t" 2>/dev/null)" = 1 ]; then
		echo 0 > "$t" || { echo "avb-irq: $IF refuses threaded NAPI off" >&2; return 1; }
		echo "avb-irq: $IF threaded NAPI off and on again, each thread made anew in the NAPI list's order"
	fi
	echo 1 > "$t" || { echo "avb-irq: $IF has no threaded NAPI" >&2; return 1; }
	$SLEEP 0.2
	out=$($NAPI_LIST "$IF") || return 1
	[ -n "$out" ] || { echo "avb-irq: $IF names no queue's NAPI (ethcap-patches/0010)" >&2; return 1; }
	# "<pid> <channel>" of each TX channel's thread
	ntx=$(ls -d "$SYS/class/net/$IF"/queues/tx-* 2>/dev/null | wc -l)
	txs=$(c=0; while [ "$c" -lt "$ntx" ]; do echo "$(tx_thread "$c") $c"; c=$((c + 1)); done)
	# every NAPI thread on CPU 0 but the two the media plane needs beside it,
	# each at its traffic's priority
	for d in "$PROC"/[0-9]*; do
		case "$(cat "$d/comm" 2>/dev/null)" in
		napi/"$IF"-*) p=${d#"$PROC"/} ;;
		*) continue ;;
		esac
		cpu=0
		prio=$BE_NAPI_PRIO
		role="best effort"
		what="tx"
		rx=$(echo "$out" | awk -v p="$p" '$1 == "rx" && $6 == p { print $2 }')
		ch=$(echo "$txs" | awk -v p="$p" '$1 == p { print $2 }')
		if [ -n "$rx" ]; then
			what="rx $rx"
			case "$rx" in
			"$RX_FLOW") cpu=$RX_CPU; prio=$NAPI_PRIO; role="class A" ;;
			"$MRP_RX") prio=$MRP_NAPI_PRIO; role="MRP" ;;
			"$INTERACTIVE_RX") prio=$INTERACTIVE_PRIO; role="interactive" ;;
			"$NETCTL_RX") prio=$NETCTL_NAPI_PRIO; role="gPTP" ;;
			"$AVDECC_RX") prio=$AVDECC_NAPI_PRIO; role="ATDECC" ;;
			esac
		elif [ -n "$ch" ]; then
			what="tx $ch"
			case "$ch" in
			"$TX_CHANNEL") cpu=$TX_CPU; prio=$NAPI_PRIO; role="class A" ;;
			"$MRP_TX") prio=$MRP_NAPI_PRIO; role="MRP" ;;
			"$NETCTL_TX") prio=$NETCTL_NAPI_PRIO; role="gPTP" ;;
			"$AVDECC_TX") prio=$AVDECC_NAPI_PRIO; role="ATDECC" ;;
			1) prio=$INTERACTIVE_PRIO; role="interactive" ;;
			esac
		fi
		$TASKSET -pc "$cpu" "$p" >/dev/null && $CHRT -f -p "$prio" "$p" &&
			echo "avb-irq: NAPI thread $p ($what, $role) on CPU $cpu, SCHED_FIFO $prio"
	done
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
	rx=$($NAPI_LIST "$IF" | awk -v f="$RX_FLOW" '$1 == "rx" && $2 == f { print $6 }')
	tx=$(tx_thread "$TX_CHANNEL")
	before_sample=$(check_sample)
	$SLEEP "$s"
	after_sample=$(check_sample)
	printf '%s\n' "$before_sample" "--" "$after_sample" | awk -v ifc="$IF" -v txc="$TX_CHANNEL" -v rxf="$RX_FLOW" -v rxpid="$rx" \
		-v txpid="$tx" -v txcpu="$TX_CPU" -v rxcpu="$RX_CPU" -v prio="$NAPI_PRIO" -v s="$s" '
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
		function place(what, k, cpu, above, aname,    ok) {
			ok = (cpus[k] == cpu && pol[k] == 1 && pr[k] == prio && (above == "" || pr[k] < above))
			printf "avb-irq: check: %s: pid %s on CPU %s, policy %s priority %s, %s%s: %s\n", what, k, cpus[k],
				pol[k], pr[k], (above == "" ? "no " aname " seen" : "below " aname "'"'"'s " above),
				", want CPU " cpu " SCHED_FIFO " prio, ok ? "PASS" : "FAIL"
			return ok
		}
		END {
			if (irq_delta["tx", txc] <= 0) {
				printf "avb-irq: check: no interrupt of TX channel %s in %s s: no class A traffic to tell its thread by\n", txc, s
				exit 2
			}
			# the TX channels by interrupts and the napi/IF-0 threads by wakes, each most first
			channel_count = 0
			for (c in txs) { channel_count++; ranked_channels[channel_count] = c }
			for (i = 1; i <= channel_count; i++) for (j = i + 1; j <= channel_count; j++)
				if (irq_delta["tx", ranked_channels[j]] > irq_delta["tx", ranked_channels[i]]) { t = ranked_channels[i]; ranked_channels[i] = ranked_channels[j]; ranked_channels[j] = t }
			thread_count = 0
			for (k in comm) if (comm[k] == "napi/" ifc "-0") { thread_count++; ranked_threads[thread_count] = k }
			for (i = 1; i <= thread_count; i++) for (j = i + 1; j <= thread_count; j++)
				if (wake_delta[ranked_threads[j]] > wake_delta[ranked_threads[i]]) { t = ranked_threads[i]; ranked_threads[i] = ranked_threads[j]; ranked_threads[j] = t }
			if (ranked_channels[1] != txc) {
				printf "avb-irq: check: TX channel %s took %d interrupts, below channel %s'"'"'s %d: no class A traffic to tell its thread by\n",
					txc, irq_delta["tx", txc], ranked_channels[1], irq_delta["tx", ranked_channels[1]]
				exit 2
			}
			fail = 0
			for (i = 1; i <= channel_count && i <= thread_count; i++)
				printf "avb-irq: check: TX channel %s: %d interrupts in %s s; napi/%s-0 pid %s: %d wakes\n",
					ranked_channels[i], irq_delta["tx", ranked_channels[i]], s, ifc, ranked_threads[i], wake_delta[ranked_threads[i]]
			if (thread_count != channel_count) {
				printf "avb-irq: check: %d TX channels, %d napi/%s-0 threads: FAIL\n", channel_count, thread_count, ifc
				fail = 1
			}
			k = ranked_threads[1]
			if (k != txpid) {
				printf "avb-irq: check: TX channel %s'"'"'s thread is pid %s, but napi takes pid %s for it: FAIL\n", txc, k, txpid
				fail = 1
			}
			if (!place("TX channel " txc " (class A)", k, txcpu, talker, "milan-talker")) fail = 1
			if (rxpid == "" || !(rxpid in comm)) {
				printf "avb-irq: check: RX flow %s: no threaded NAPI named: FAIL\n", rxf
				fail = 1
			} else {
				printf "avb-irq: check: RX flow %s: %d interrupts in %s s; pid %s: %d wakes\n", rxf, irq_delta["rx", rxf], s,
					rxpid, wake_delta[rxpid]
				if (!place("RX flow " rxf " (AVTP)", rxpid, rxcpu, listener, "milan-listener")) fail = 1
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
# its NAPI poll's thread there; none to steer before the gadget is up
usbnet() {
	q=$SYS/class/net/$USB_NET/queues
	if [ ! -d "$q" ]; then
		echo "avb-irq: no $USB_NET yet, its receive is steered once the gadget is up"
		return 0
	fi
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
	t=$SYS/class/net/$USB_NET/threaded
	if [ "$(cat "$t" 2>/dev/null)" != 1 ]; then
		if echo 1 > "$t" 2>/dev/null; then
			echo "avb-irq: $USB_NET threaded NAPI on"
		else
			echo "avb-irq: $USB_NET has no NAPI poll (u_ether without ncm-patches/0003):" \
				"its network work stays in the USB controller's interrupt thread" >&2
			return 1
		fi
	fi
	found=0
	for d in "$PROC"/[0-9]*; do
		case "$(cat "$d/comm" 2>/dev/null)" in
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
	relayprio || rc=1
	return $rc
}

# The relay's threads at RELAY_PRIO: usb0's poll and USB_NET_CPU's backlog
# thread, where receive packet steering hands usb0's frames and the relay's
# copies on. 0: time-shared, as the kernel makes them.
relayprio() {
	[ "$RELAY_PRIO" -gt 0 ] || { echo "avb-irq: relay threads time-shared (AVB_RELAY_PRIO=0)"; return 0; }
	rrc=0
	rfound=0
	for d in "$PROC"/[0-9]*; do
		name=$(cat "$d/comm" 2>/dev/null)
		case "$name" in
		napi/"$USB_NET"-*|backlog_napi/"$USB_NET_CPU") ;;
		*) continue ;;
		esac
		rfound=1
		p=${d#"$PROC"/}
		if $CHRT -f -p "$RELAY_PRIO" "$p" > /dev/null; then
			echo "avb-irq: $name ($p) at SCHED_FIFO $RELAY_PRIO"
		else
			echo "avb-irq: $name ($p) refuses SCHED_FIFO $RELAY_PRIO" >&2
			rrc=1
		fi
	done
	[ "$rfound" -eq 1 ] || echo "avb-irq: no napi/$USB_NET-* or backlog_napi/$USB_NET_CPU thread to raise"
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
	milan-napi "$IF" 2>/dev/null | while read -r type q _ id _ pid; do
		if [ "$pid" -gt 0 ] 2>/dev/null; then
			cpus=$(sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' "/proc/$pid/status")
			echo "$type $q NAPI $id: pid $pid on CPU $cpus, $(chrt -p "$pid" | tail -1 | sed 's/.*: //')"
		else
			echo "$type $q NAPI $id: not threaded"
		fi
	done
	n=$(ls -d /sys/class/net/"$IF"/queues/tx-* 2>/dev/null | wc -l)
	c=0
	while [ "$c" -lt "$n" ]; do
		p=$(tx_thread "$c")
		if [ -n "$p" ]; then
			cpus=$(sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' "/proc/$p/status")
			echo "tx $c NAPI: pid $p on CPU $cpus, $(chrt -p "$p" | tail -1 | sed 's/.*: //')"
		fi
		c=$((c + 1))
	done
	for r in "$SYS/class/net/$USB_NET/queues"/rx-*; do
		[ -r "$r/rps_cpus" ] && echo "$USB_NET ${r##*/} rps_cpus $(cat "$r/rps_cpus")"
	done
	for d in "$PROC"/[0-9]*; do
		case "$(cat "$d/comm" 2>/dev/null)" in
		napi/"$USB_NET"-*)
			p=${d#"$PROC"/}
			echo "$USB_NET NAPI: pid $p on CPU $(sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' "$d/status")," \
				"$($CHRT -p "$p" | tail -1 | sed 's/.*: //')"
			;;
		esac
	done
}

# Stable machine-readable receipt, with TX identification after napi toggled
# threaded mode. DMA IRQs have no thread (IRQF_NO_THREAD), so record their
# effective affinity separately instead of inventing an IRQ-thread priority.
readback() {
	irqs 'ethernet-(rx|tx)[0-7]$' | while read -r n name; do
		requested=$(cat "$PROC/irq/$n/smp_affinity_list" 2>/dev/null || echo missing)
		effective=$(cat "$PROC/irq/$n/effective_affinity_list" 2>/dev/null || echo missing)
		threads=$(pidof_irq "$n" | tr '\n' ',')
		echo "irq $n name $name requested $requested effective $effective threads ${threads:-none}"
	done
	$NAPI_LIST "$IF" | while read -r type q _ _ _ pid; do
		[ "$type" = rx ] || continue
		thread_row rx "$q" "$pid"
	done
	c=0
	while [ "$c" -lt 8 ]; do
		thread_row tx "$c" "$(tx_thread "$c")"
		c=$((c + 1))
	done
}
thread_row() {
	[ -r "$PROC/$3/stat" ] || return 1
	kind=$1 queue=$2 pid=$3
	set -- $(sed 's/^.*) //' "$PROC/$pid/stat")
	shift 37
	echo "$kind $queue pid $pid policy $2 prio $1 cpu $(sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' "$PROC/$pid/status")"
}

case "${1:-pin}" in
readback) readback ;;
pin)
	pin "$MATCH" "$CPU"
	pin "$USB_MATCH" "$USB_CPU"
	pin "$MMC_MATCH" "$MMC_CPU"
	usbprio
	mmcprio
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
	echo "usage: $0 [pin|napi|check [seconds]|usbprio|mmcprio|usbnet|status|readback]" >&2
	exit 1
	;;
esac
