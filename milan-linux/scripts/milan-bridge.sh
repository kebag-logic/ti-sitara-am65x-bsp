#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# Start, stop and report the USB-to-Milan bridge daemons: what S95avb runs for
# AVB_STACK=native, after gPTP and the shaper are up.
#
#   milan-ctrld   the Milan control plane (ADP, ACMP, MAAP, AECP and SRP; the
#                 Mark II firmware of milan-fpga on the soft fabric), SCHED_FIFO
#                 AVB_CTRLD_PRIO, logging to syslog
#   milan-mediad  the media plane on the gadget's AVB_USB_CHANNELS channels: the
#                 AAF talkers (AVB_TALKER_CHANNELS) and the CRF talker on
#                 AVB_RT_CPU, the AAF listeners (AVB_LISTENER_CHANNELS) and the
#                 CRF input on AVB_RX_CPU, the playout to the host on
#                 AVB_PLAYOUT_CPU, SCHED_FIFO near AVB_MEDIAD_PRIO
#
# AVB_SRP_DOMAIN=none runs milan-ctrld with -n, for a direct link to a peer
# without SRP: a settled listener does not wait for a talker registration that
# cannot come, and a talker sends without a registered Listener.
#
# When avb-shaper.sh shaped class A with a cbs qdisc, it wrote that qdisc's
# parent class to /run/avb/shaper-class-a: milan-ctrld -Q then sets its idle
# slope to what SRP admits. Without SRP the qdisc keeps the full budget.
#
# "status" logs both daemons' state to syslog (SIGUSR1) and prints the
# datapath and media blocks (milan-dp).
#
# usage: milan-bridge.sh {start|stop|restart|status|journal-path}

ENV_FILE=${AVB_ENV:-/etc/avb/avb.env}
if [ -r "$ENV_FILE" ]; then . "$ENV_FILE"; fi

IF=${AVB_INTERFACE:-eth0}
VID=${AVB_VLAN_ID:-2}
PRIO=${AVB_CTRLD_PRIO:-40}
MPRIO=${AVB_MEDIAD_PRIO:-70}
CPU=${AVB_RT_CPU:-1}
RXCPU=${AVB_RX_CPU:-$CPU}
PLAYCPU=${AVB_PLAYOUT_CPU:-$CPU}
CARD=${AVB_GADGET_CARD:-MilanUSB}
USBCH=${AVB_USB_CHANNELS:-8}
TCH=${AVB_TALKER_CHANNELS:-$USBCH}
LCH=${AVB_LISTENER_CHANNELS:-$USBCH}
QUEUE=${AVB_PLAYOUT_QUEUE_NS:-500000}
XSK=${AVB_XSK-7,2}
ENTITY=${AVB_ENTITY_CONF:-/etc/milan/entity.conf}
PTO=${AVB_PTO_NS:-2000000}
LEVEL=${AVB_TALKER_LEVEL:-48}
# 3 ms above the level: four times it would pass the gadget's capture buffer
LEVEL_MAX=${AVB_TALKER_LEVEL_MAX:-$((LEVEL + 144))}
INFLIGHT=${AVB_USB_IN_FLIGHT_NS:-500000}
SRP=${AVB_SRP_DOMAIN:-msrp}
# Separate model journals preserve A/B rollback; milan-ctrld validates and
# imports a known predecessor of the same entity before creating this one.
# Canonical uppercase spelling also locates the legacy journal on first boot.
MODEL=$(sed -n 's/^entity_model_id=0[xX]//p' "$ENTITY" 2>/dev/null | tr 'a-f' 'A-F' | sed 's/^0*//')
JOURNAL=${AVB_JOURNAL:-/var/lib/milan/journal-${MODEL:-unknown}.bin}
# An A/B data partition can retain an avb.env that pinned the previous
# canonical filename. Keep its directory, but select this slot's model.
# Explicit non-model filenames and "none" retain their operator meaning.
case "${JOURNAL##*/}" in
journal-*.bin)
	journal_id=${JOURNAL##*/}; journal_id=${journal_id#journal-}; journal_id=${journal_id%.bin}
	case "$journal_id" in
	''|*[!0-9a-fA-F]*) ;;
	*)
		case "$JOURNAL" in
		*/*) JOURNAL=${JOURNAL%/*}/journal-${MODEL:-unknown}.bin ;;
		*) JOURNAL=journal-${MODEL:-unknown}.bin ;;
		esac ;;
	esac ;;
esac
RUN=/run/avb
# the board's cgroup helper (avb-cgroup.sh on the PocketBeagle 2): the daemons
# start outside a login's cgroup, wherever start was typed
CGROUP_HELPER=${AVB_CGROUP_HELPER:-}

pidf() { echo "$RUN/$1.pid"; }
running() { [ -f "$(pidf "$1")" ] && kill -0 "$(cat "$(pidf "$1")")" 2>/dev/null; }

daemon() { # <name> <args...>
	n=$1; shift
	if running "$n"; then
		echo "milan-bridge: $n already running (pid $(cat "$(pidf "$n")"))"
		return 0
	fi
	start-stop-daemon -S -b -m -p "$(pidf "$n")" -x "/usr/sbin/$n" -- "$@"
	sleep 1
	if ! running "$n"; then
		echo "milan-bridge: $n exited at once (see /var/log/messages)" >&2
		return 1
	fi
}

halt() { # <name>
	running "$1" || return 0

	start-stop-daemon -K -s TERM -q -p "$(pidf "$1")"

	i=0
	while running "$1" && [ "$i" -lt 30 ]; do
		sleep 0.1
		i=$((i + 1))
	done

	# one that outlives its grace would keep the gadget's PCMs from the next
	if running "$1"; then
		pid=$(cat "$(pidf "$1")")
		echo "milan-bridge: $1 did not stop in 3 s, killed" >&2
		kill -9 "$pid" 2>/dev/null
	fi

	rm -f "$(pidf "$1")"
}

start() {
	if [ -n "$CGROUP_HELPER" ]; then
		"$CGROUP_HELPER" daemons $$ || return 1
	fi
	mkdir -p "$RUN"
	# the journal's directory, or, when it is a link not yet resolving, its target
	jdir=$(dirname "$JOURNAL")
	if [ ! -d "$jdir" ]; then
		mkdir -p "$(readlink "$jdir" || echo "$jdir")"
	fi

	nosrp=
	shaper=
	if [ "$SRP" = none ]; then
		nosrp=-n
	elif [ -r "$RUN/shaper-class-a" ]; then
		shaper="-Q $(cat "$RUN/shaper-class-a")"
	fi

	daemon milan-ctrld \
		-i "$IF" \
		-B auto \
		-e "$ENTITY" \
		-V "$VID" \
		-N "$JOURNAL" \
		$nosrp \
		$shaper \
		-s || return 1

	pid=$(cat "$(pidf milan-ctrld)")
	chrt -f -p "$PRIO" "$pid" >/dev/null
	echo "milan-bridge: milan-ctrld pid $pid on $IF, SCHED_FIFO $PRIO"

	# each thread sets its own priority and CPU; it waits for the gadget.
	# Frames past LEVEL_MAX are dropped (an overrun).
	xsk=
	if [ -n "$XSK" ]; then
		xsk="-x $XSK"
	fi
	daemon milan-mediad \
		-i "$IF" \
		$xsk \
		-D "hw:CARD=$CARD,DEV=0" \
		-E "hw:CARD=$CARD,DEV=0" \
		-C "hw:CARD=$CARD" \
		-c "$USBCH" \
		-t "$TCH" \
		-l "$LCH" \
		-o "$PTO" \
		-L "$LEVEL" \
		-M "$LEVEL_MAX" \
		-R "$INFLIGHT" \
		-Q "$QUEUE" \
		-P "$MPRIO" \
		-a "$CPU" \
		-b "$RXCPU" \
		-A "$PLAYCPU" \
		-s || return 1

	pid=$(cat "$(pidf milan-mediad)")
	echo "milan-bridge: milan-mediad pid $pid on hw:CARD=$CARD ($USBCH channels each way): talkers" \
	     "($TCH) SCHED_FIFO $MPRIO on CPU $CPU, listeners ($LCH) on CPU $RXCPU, playout on CPU $PLAYCPU"
}

stop() {
	halt milan-mediad
	# SIGTERM: ADP sends ENTITY_DEPARTING before milan-ctrld exits
	halt milan-ctrld
}

status() {
	for n in milan-ctrld milan-mediad; do
		if running "$n"; then
			echo "$n: running (pid $(cat "$(pidf "$n")")), state logged to syslog"
			kill -USR1 "$(cat "$(pidf "$n")")"
		else
			echo "$n: not running"
		fi
	done
	milan-dp 2>/dev/null || true
}

case "${1:-status}" in
start)   start ;;
stop)    stop ;;
restart) stop; start ;;
status)  status ;;
journal-path) printf '%s\n' "$JOURNAL" ;;
*) echo "usage: $0 {start|stop|restart|status|journal-path}" >&2; exit 1 ;;
esac
