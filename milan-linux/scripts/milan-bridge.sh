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
#                 AVB_PLAYOUT_CPU, SCHED_FIFO near AVB_MEDIAD_PRIO; with
#                 AVB_JACK_PCM, a headphone jack's playout too (the
#                 SK-AM62B-P1's codec, docs/integrator/bring-up-sk-am62b.md),
#                 after AVB_JACK_SETUP has set a mixer it finds; the USB
#                 loopback's channels after them (TDM8_LOOPBACK_CHANNELS)
#
# AVB_RTC_POLL_CPU (empty: off) runs milan-mediad with -Y: run-to-completion
# polling of the interface on that CPU (a prototype, src/rtc_poll.h).
# AVB_LOOPS (empty: off; 1: on) runs it with -Z: the talker and the listener as
# run-to-completion loops on AVB_RT_CPU and AVB_RX_CPU (src/loop.h). Each
# loop writes every pass longer than AVB_LOOP_SLOW_US (empty: 60) with its
# phases and PMU counts to /run/avb/loop-slow.log (src/loop_prof.h); sysctl
# kernel.perf_user_access=1 lets it read all its counters in user space, and
# AVB_LOOP_PROF=0 opens none: the passes are timed only (empty: on). While a
# loop spins for its slot it prefetches what the slot's pass will touch
# (src/loop_prefetch.h), when AVB_LOOP_PREFETCH_MIN_US (empty: 20) or more of
# the spin is left; AVB_LOOP_PREFETCH=0 turns that off (empty: on).
#
# AVB_SRP_DOMAIN=none runs milan-ctrld with -n, for a direct link to a peer
# without SRP: a settled listener does not wait for a talker registration that
# cannot come, and a talker sends without a registered Listener.
#
# milan-ctrld's ENTITY gives the image's release as its firmware_version, read
# from the version tools/version.py stamped into the image, and the USB
# gadget's serial number (TDM8_SERIAL) as its serial_number (IEEE 1722.1-2021
# 7.2.1).
#
# When avb-shaper.sh shaped class A with a cbs qdisc, it wrote that qdisc's
# parent class to /run/avb/shaper-class-a: milan-ctrld -Q then sets its idle
# slope to what SRP admits. Without SRP the qdisc keeps the full budget.
#
# "status" logs both daemons' state to syslog (SIGUSR1) and prints the
# datapath and media blocks (milan-dp).
#
# usage: milan-bridge.sh {start|stop|restart|status|journal-path|cluster-names-path}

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
# no input writes a frame the playout takes within this; 20833 is one frame
GUARD=${AVB_PLAYOUT_GUARD_NS:-20833}
XSK=${AVB_XSK-3,2}
RTCPOLL=${AVB_RTC_POLL_CPU:-}
LOOPS=${AVB_LOOPS:-}
ENTITY=${AVB_ENTITY_CONF:-/etc/milan/entity.conf}
PTO=${AVB_PTO_NS:-2000000}
LEVEL=${AVB_TALKER_LEVEL:-48}
# 3 ms above the level: four times it would pass the gadget's capture buffer
LEVEL_MAX=${AVB_TALKER_LEVEL_MAX:-$((LEVEL + 144))}
INFLIGHT=${AVB_USB_IN_FLIGHT_NS:-500000}
SRP=${AVB_SRP_DOMAIN:-msrp}
VERSION_FILE=${AVB_VERSION_FILE:-/etc/bsp-version}
SERIAL=${TDM8_SERIAL:-}
# the identify key's evdev device (milan-ctrld -b): the board's device tree
# decides which exists, pb2-identify or tps65219-pwrbutton (IDENTIFY.md)
BUTTON=${AVB_IDENTIFY_BUTTON:-pb2-identify}
# Separate model journals preserve A/B rollback; milan-ctrld validates and
# imports a known predecessor of the same entity before creating this one.
# Derive from entity.conf, the identity source shared with AEM and USB.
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
# A provisioned board's journal has a fixed name, journal-soc-<id>.bin
# (bridge-provision.sh), kept in local.env across updates. Each model takes
# its own file beside it, journal-soc-<id>-<model>.bin: a new model starts on
# its defaults there, and never writes the fixed name, which stays the
# previous image's for a fallback (model_update.c).
case "${JOURNAL##*/}" in
journal-soc-*-"${MODEL:-unknown}".bin) ;;
journal-soc-*.bin) JOURNAL=${JOURNAL%.bin}-${MODEL:-unknown}.bin ;;
esac
# The AUDIO_CLUSTERs' names, controller renames included, for the USB gadget's
# channel names at the next boot (tdm8-uac2.sh, docs/usb-names.md): per model,
# as the journal is. "none" writes no file.
CLUSTER_NAMES=${AVB_CLUSTER_NAMES:-/var/lib/milan/cluster-names-${MODEL:-unknown}}
RUN=${AVB_RUN_DIR:-/run/avb}
# the board's cgroup helper (avb-cgroup.sh on the PocketBeagle 2): the daemons
# start outside a login's cgroup, wherever start was typed
CGROUP_HELPER=${AVB_CGROUP_HELPER:-}

# The SK-AM62B-P1's headphone jack (milan-mediad -j): its playback PCM, empty
# for none, as on the PocketBeagle 2; the frames its playout keeps queued in the
# codec; and what sets the codec's mixer before milan-mediad opens it, if its
# card is there (at boot it registers later, and the board's udev rule sets it)
JACK_PCM=${AVB_JACK_PCM:-}
JACK_QUEUE=${AVB_JACK_QUEUE_NS:-4000000}
JACK_SETUP=${AVB_JACK_SETUP:-}

# The USB loopback (milan-mediad -u): the board -> host channels after the
# USBCH that carry the host's first channels back, as many as the gadget's
# profile (AVB_GADGET_ENV, TDM8_LOOPBACK_CHANNELS) built it with; 0 for none
LOOP=$( { [ -n "${AVB_GADGET_ENV:-}" ] && [ -r "$AVB_GADGET_ENV" ] && . "$AVB_GADGET_ENV"; } >/dev/null 2>&1
	echo "${TDM8_LOOPBACK_CHANNELS:-0}")

# milan-ctrld's datapath block (datapath.h MILAN_DP_NAME), which milan-mediad
# waits for
DP_SHM=${AVB_DP_SHM:-/dev/shm/milan-datapath}

pidf() { echo "$RUN/$1.pid"; }
running() { [ -f "$(pidf "$1")" ] && kill -0 "$(cat "$(pidf "$1")")" 2>/dev/null; }

# daemon <name> <args...>: started in the background, unless it runs already
# (launched then says which); alive <name> afterwards tells whether it
# outlived its first second
daemon() {
	n=$1; shift
	launched=
	if running "$n"; then
		echo "milan-bridge: $n already running (pid $(cat "$(pidf "$n")"))"
		return 0
	fi
	start-stop-daemon -S -b -m -p "$(pidf "$n")" -x "/usr/sbin/$n" -- "$@"
	launched=$n
}

alive() { # <name>
	if ! running "$1"; then
		echo "milan-bridge: $1 exited at once (see /var/log/messages)" >&2
		return 1
	fi
}

# dp_ready <pid>: the datapath block is that milan-ctrld's (shmblk.h: its
# header's fourth word, writer_pid, is the pid of the writer that created it)
dp_ready() {
	# shellcheck disable=SC2046 # od's one word, or none, is meant to split
	set -- "$1" $(od -An -tu4 -j12 -N4 "$DP_SHM" 2>/dev/null)
	[ "${2:-}" = "$1" ]
}

# wait_dp <pid>: until that milan-ctrld has made its datapath block, at most
# 3 s, so milan-mediad finds the block at once and does not poll for it a
# second; 1 when milan-ctrld is gone
wait_dp() {
	i=0
	while ! dp_ready "$1" && [ "$i" -lt 60 ]; do
		kill -0 "$1" 2>/dev/null || return 1
		sleep 0.05
		i=$((i + 1))
	done
	return 0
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
	AVB_DIAGNOSTICS=0
	"${AVB_DIAG_BIN:-/usr/sbin/avb-diag}" enabled && AVB_DIAGNOSTICS=1
	export AVB_DIAGNOSTICS
	if [ -n "$CGROUP_HELPER" ]; then
		"$CGROUP_HELPER" daemons $$ || return 1
	fi
	mkdir -p "$RUN"
	# the journal's directory, or, when it is a link not yet resolving, its target
	jdir=$(dirname "$JOURNAL")
	if [ ! -d "$jdir" ]; then
		mkdir -p "$(readlink "$jdir" || echo "$jdir")"
	fi

	firmware=
	[ ! -r "$VERSION_FILE" ] || read -r firmware < "$VERSION_FILE"
	nosrp=
	# S95avb sets AVB_PORT_OPENED=1 when its start opened the port: milan-ctrld
	# -A then announces a link that is already up as that open's link-up
	adplink=
	[ "${AVB_PORT_OPENED:-}" != 1 ] || adplink=-A
	shaper=
	if [ "$SRP" = none ]; then
		nosrp=-n
	elif [ -r "$RUN/shaper-class-a" ]; then
		shaper="-Q $(cat "$RUN/shaper-class-a")"
	fi

	daemon milan-ctrld \
		-i "$IF" \
		-B auto \
		-b "$BUTTON" \
		-e "$ENTITY" \
		-V "$VID" \
		-N "$JOURNAL" \
		-C "$CLUSTER_NAMES" \
		-F "$firmware" \
		-S "$SERIAL" \
		$nosrp \
		$adplink \
		$shaper \
		-s || return 1

	pid=$(cat "$(pidf milan-ctrld)")
	wait_dp "$pid" || { alive milan-ctrld; return 1; }
	chrt -f -p "$PRIO" "$pid" >/dev/null
	echo "milan-bridge: milan-ctrld pid $pid on $IF, SCHED_FIFO $PRIO"

	# each thread sets its own priority and CPU; it waits for the gadget.
	# Frames past LEVEL_MAX are dropped (an overrun).
	xsk=
	if [ -n "$XSK" ]; then
		xsk="-x $XSK"
	fi
	rtc=
	if [ -n "$RTCPOLL" ]; then
		rtc="-Y $RTCPOLL"
	fi
	if [ -n "$LOOPS" ]; then
		if [ -n "$RTCPOLL" ]; then
			echo "milan-bridge: AVB_LOOPS and AVB_RTC_POLL_CPU exclude each other: the loops are off" >&2
		else
			rtc="-Z"
			# avb.env's settings of the loops, which milan-mediad reads from its environment
			if [ -n "${AVB_LOOP_SLOW_US:-}" ]; then
				export AVB_LOOP_SLOW_US
			fi
			if [ -n "${AVB_LOOP_PROF:-}" ]; then
				export AVB_LOOP_PROF
			fi
			if [ -n "${AVB_LOOP_PREFETCH:-}" ]; then
				export AVB_LOOP_PREFETCH
			fi
			if [ -n "${AVB_LOOP_PREFETCH_MIN_US:-}" ]; then
				export AVB_LOOP_PREFETCH_MIN_US
			fi
		fi
	fi
	jack=
	if [ -n "$JACK_PCM" ]; then
		if [ -n "$JACK_SETUP" ] && ! "$JACK_SETUP"; then
			echo "milan-bridge: $JACK_SETUP failed: the jack may stay silent" >&2
		fi
		jack="-j $JACK_PCM -q $JACK_QUEUE"
	fi
	daemon milan-mediad \
		-i "$IF" \
		$xsk \
		$rtc \
		-D "hw:CARD=$CARD,DEV=0" \
		-E "hw:CARD=$CARD,DEV=0" \
		-C "hw:CARD=$CARD" \
		-c "$USBCH" \
		-u "$LOOP" \
		-t "$TCH" \
		-l "$LCH" \
		-o "$PTO" \
		-L "$LEVEL" \
		-M "$LEVEL_MAX" \
		-R "$INFLIGHT" \
		-Q "$QUEUE" \
		-J "$GUARD" \
		-P "$MPRIO" \
		-a "$CPU" \
		-b "$RXCPU" \
		-A "$PLAYCPU" \
		$jack \
		-s || return 1

	# both have had their first second; without milan-ctrld, a milan-mediad
	# started here goes too, as it was never started before
	m=$launched
	sleep 1
	if ! alive milan-ctrld; then
		[ "$m" != milan-mediad ] || halt milan-mediad
		return 1
	fi
	alive milan-mediad || return 1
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
cluster-names-path) printf '%s\n' "$CLUSTER_NAMES" ;;
*) echo "usage: $0 {start|stop|restart|status|journal-path|cluster-names-path}" >&2; exit 1 ;;
esac
