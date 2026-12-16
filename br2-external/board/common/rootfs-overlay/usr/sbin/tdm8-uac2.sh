#!/bin/sh
# Usage: tdm8-uac2.sh {up|down|status|gadget-up|gadget-down|bridge-up|bridge-down}.
# With no argument, report status. Profile, privilege and output details follow.

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT

# Inputs: TDM8_ENV selects the profile; TDM8_IDENTITY_ENV optionally overrides
# its device identity. Without TDM8_SERIAL, gadget-up generates one and keeps it.
# Requires root, configfs, a USB controller and ALSA devices for bridging.
# Outputs: gadget and loopback state, with diagnostics on stdout/stderr.

# Bridge the 8-in/8-out TDM8 link on the board's McASP to a USB Audio Class 2.0
# gadget on the USB-C OTG port, so a host sees one 8x8 UAC2 interface.
#
# Board-independent: which McASP, which pins and which direction(s) the link
# carries all come from the device tree and /etc/tdm8/tdm8.env. Used by the
# MYIR AM6254 (McASP1 on J11, see docs/audio/tdm8-uac2.md) and the TI
# SK-AM62B-P1 (McASP1, or McASP0 on the 40-pin header J3, see
# docs/audio/tdm8-sk-am62b.md).
#
#   FPGA 8 slots out -> McASP AXR rx -> hw:TDM8 capture  -> alsaloop -> gadget playback -> USB IN  -> host
#   host -> USB OUT  -> gadget capture -> alsaloop -> hw:TDM8 playback -> McASP AXR tx -> FPGA 8 slots in
#
# f_uac2 naming, which is the opposite of what it looks like from the board:
#   p_* = ALSA *playback* on the gadget card = USB IN  endpoint = board -> host
#   c_* = ALSA *capture*  on the gadget card = USB OUT endpoint = host -> board
# Only the OUT direction can carry an explicit feedback endpoint, which is why
# c_sync=async is what makes the host track the FPGA's oscillator.
#
# TDM8_DIRECTION trims the link to one direction. Some boards cannot do both:
# on the TI SK-AM62B-P1 the 40-pin header J3 has no McASP transmit frame sync
# pin, so k3-am625-sk-tdm8-j3.dtb is capture only and wants
# TDM8_DIRECTION=capture, which advertises an 8-in / 0-out UAC2 interface and
# runs a single alsaloop leg.
#
# usage: tdm8-uac2.sh {up|down|status|gadget-up|gadget-down|bridge-up|bridge-down}

set -e

ENV_FILE=${TDM8_ENV:-/etc/tdm8/tdm8.env}
# NB: every "[ test ] && action" below is written as an if-block or given an
# explicit "|| true" - under `set -e` a bare failing test aborts the script.
if [ -r "$ENV_FILE" ]; then . "$ENV_FILE"; fi
# Optional private identity file overrides the selected public profile.
# A requested file must be readable; missing provisioning is an error.
if [ -n "${TDM8_IDENTITY_ENV:-}" ]; then
	. "$TDM8_IDENTITY_ENV"
fi

TDM8_RATE=${TDM8_RATE:-48000}
TDM8_CHANNELS=${TDM8_CHANNELS:-8}
TDM8_FORMAT=${TDM8_FORMAT:-S32_LE}
TDM8_DIRECTION=${TDM8_DIRECTION:-duplex}
TDM8_CARD_ID=${TDM8_CARD_ID:-TDM8}
# Boards that split the link across two McASP instances register two cards
# instead of one (e.g. k3-am625-sk-tdm8-split.dtb -> TDM8TX + TDM8RX). Both
# default to the single-card id, so a one-card board needs no change.
TDM8_CARD_ID_TX=${TDM8_CARD_ID_TX:-$TDM8_CARD_ID}
TDM8_CARD_ID_RX=${TDM8_CARD_ID_RX:-$TDM8_CARD_ID}
TDM8_GADGET_CARD_ID=${TDM8_GADGET_CARD_ID:-UAC2Gadget}
# the gadget's serial number: one per board, so a host tells two boards apart.
# Empty, it is generated once and kept in TDM8_STATE_DIR (fresh_identity).
TDM8_SERIAL=${TDM8_SERIAL:-}
# where a generated identity is kept: with the daemons' saved state, which the
# A/B image links into its data partition, so it survives a slot switch
TDM8_STATE_DIR=${TDM8_STATE_DIR:-/var/lib/milan}
TDM8_SYNC=${TDM8_SYNC:-samplerate}
TDM8_LATENCY_US=${TDM8_LATENCY_US:-8000}
TDM8_WAIT_CARDS=${TDM8_WAIT_CARDS:-20}
TDM8_REQ_NUMBER=${TDM8_REQ_NUMBER:-4}
# requests queued on the host -> board (OUT) endpoint alone, through f_uac2's
# c_req_number; empty keeps TDM8_REQ_NUMBER for both directions
TDM8_OUT_REQ_NUMBER=${TDM8_OUT_REQ_NUMBER:-}
TDM8_FB_MAX=${TDM8_FB_MAX:-5}
# empty = let f_uac2 pick the high-speed bInterval (1 = one packet per 125 us)
TDM8_HS_BINT=${TDM8_HS_BINT:-}
TDM8_PRODUCT=${TDM8_PRODUCT:-"AM62x TDM8 ${TDM8_CHANNELS}x${TDM8_CHANNELS} UAC2"}
TDM8_FUNCTION_NAME=${TDM8_FUNCTION_NAME:-"KL TDM8 ${TDM8_CHANNELS}x${TDM8_CHANNELS}"}
TDM8_CONFIG_NAME=${TDM8_CONFIG_NAME:-"TDM8 ${TDM8_CHANNELS}ch @ ${TDM8_RATE} Hz"}
# The terminal types (USB Audio Terminal Types 2.0) a host names its endpoints
# by: IN for board -> host, OUT for host -> board. Empty keeps f_uac2's
# Microphone (0x0201) and Speaker (0x0301).
TDM8_IN_TERMINAL_TYPE=${TDM8_IN_TERMINAL_TYPE:-}
TDM8_OUT_TERMINAL_TYPE=${TDM8_OUT_TERMINAL_TYPE:-}
# The names a host shows for each direction, from the host's side: IN is what
# it records (board -> host), OUT what it plays (host -> board). *_NAME names
# the USB streaming terminal and its interface, the stream a host lists;
# the clock and the volume unit are named after it. *_SOURCE/_SINK name the
# board-side terminal. Both empty (the default) keep f_uac2's own names, so a
# profile that names nothing enumerates as before. With
# TDM8_NON_PREDEFINED_CHANNELS=yes every channel has
# a name (f_uac2 p_ch_names/c_ch_names, res/tdm8-pb2/uac2-patches): channel n
# is "<prefix> nn" (01, 02, ...), unless TDM8_CHANNEL_NAMES=milan names it
# after its AVDECC AUDIO_CLUSTER: the line of the file milan-ctrld leaves
# (milan-bridge.sh -C), TDM8_CHANNEL_NAMES_FILE or, empty,
# TDM8_STATE_DIR/cluster-names-<entity model>, holding TDM8_CHANNELS input
# names then TDM8_CHANNELS output names. An empty line keeps the default.
# TDM8_CHANNEL_NAMES_EXTRA_INPUTS input clusters no USB channel carries come
# between them (the SK-AM62B-P1's headphone jack: 2) and name nothing here, as
# TDM8_CHANNEL_NAMES_EXTRA_OUTPUTS output clusters after them (its microphone: 1).
# TDM8_LOOPBACK_CHANNELS board -> host channels follow the TDM8_CHANNELS: the
# USB loopback (milan-mediad -u), which carries back what the host plays on its
# first channels, a constant latency later. It needs
# TDM8_NON_PREDEFINED_CHANNELS=yes and TDM8_DIRECTION=duplex; 0 has none.
# The model names them with TDM8_CHANNEL_NAMES_LOOPBACK output clusters, the
# file's last lines ("Loopback 01", "Loopback 02", which a controller may
# rename and map onto a talker stream); a loopback channel the file does not
# name is "<TDM8_LOOPBACK_CHANNEL_PREFIX> nn".
TDM8_IN_NAME=${TDM8_IN_NAME:-}
TDM8_OUT_NAME=${TDM8_OUT_NAME:-}
TDM8_IN_SOURCE_NAME=${TDM8_IN_SOURCE_NAME:-"$TDM8_IN_NAME Source"}
TDM8_OUT_SINK_NAME=${TDM8_OUT_SINK_NAME:-"$TDM8_OUT_NAME Sink"}
TDM8_IN_CHANNEL_PREFIX=${TDM8_IN_CHANNEL_PREFIX:-Input}
TDM8_OUT_CHANNEL_PREFIX=${TDM8_OUT_CHANNEL_PREFIX:-Output}
TDM8_CHANNEL_NAMES=${TDM8_CHANNEL_NAMES:-}
TDM8_CHANNEL_NAMES_FILE=${TDM8_CHANNEL_NAMES_FILE:-}
TDM8_CHANNEL_NAMES_EXTRA_INPUTS=${TDM8_CHANNEL_NAMES_EXTRA_INPUTS:-0}
TDM8_CHANNEL_NAMES_EXTRA_OUTPUTS=${TDM8_CHANNEL_NAMES_EXTRA_OUTPUTS:-0}
TDM8_LOOPBACK_CHANNELS=${TDM8_LOOPBACK_CHANNELS:-0}
TDM8_LOOPBACK_CHANNEL_PREFIX=${TDM8_LOOPBACK_CHANNEL_PREFIX:-Loopback}
TDM8_CHANNEL_NAMES_LOOPBACK=${TDM8_CHANNEL_NAMES_LOOPBACK:-0}
# TDM8_ECM and its address variables remain the provisioned network policy.
# Only the USB-to-Milan profile selects NCM; other board profiles keep ECM.
# rndis replaces NCM for a Windows host whose NCM adapter does not work
# (docs/integrator/usb-rndis.md). ECM only when unset: an empty value is
# refused like any other unknown one, never built unpaced.
TDM8_NET_FUNCTION=${TDM8_NET_FUNCTION-ecm}
# NCM only: the network interface's own USB string (iInterface), which a host
# may show as the interface's description. Empty keeps the kernel's default.
TDM8_NCM_NAME=${TDM8_NCM_NAME:-}
# NCM and RNDIS: usb0's limit each way, 1..50 Mbit/s.
TDM8_NCM_BULK_MBPS=${TDM8_NCM_BULK_MBPS:-50}
TDM8_ECM=${TDM8_ECM:-yes}
TDM8_USB0_IP=${TDM8_USB0_IP:-}
TDM8_ECM_DEV_ADDR=${TDM8_ECM_DEV_ADDR:-}
TDM8_ECM_HOST_ADDR=${TDM8_ECM_HOST_ADDR:-}
# USB profile (docs/audio/tdm8-uac2.md, "iPhone and iPad"). Empty keeps the
# descriptors every other host was validated with. "ios" gives the host ->
# board channels a front left/right location (TDM8_OUT_CHMASK=0x3) and accepts
# a host's SET_CUR of the fixed sampling frequency (TDM8_CLK_SET_CUR=yes); an
# owner setting of either wins. Both need the f_uac2 clk_set_cur patch
# (uac2-patches/0009); without it they are left out with a warning.
TDM8_USB_PROFILE=${TDM8_USB_PROFILE:-}
if [ "$TDM8_USB_PROFILE" = ios ]; then
	TDM8_OUT_CHMASK=${TDM8_OUT_CHMASK-0x3}
	TDM8_CLK_SET_CUR=${TDM8_CLK_SET_CUR:-yes}
fi
# Spatial locations of the first host -> board channels; empty keeps none
# (with TDM8_NON_PREDEFINED_CHANNELS=yes) or one per channel.
TDM8_OUT_CHMASK=${TDM8_OUT_CHMASK:-}
TDM8_CLK_SET_CUR=${TDM8_CLK_SET_CUR:-no}
# host -> board (OUT) synchronisation: async (explicit feedback, the board's
# clock leads) or adaptive (no feedback endpoint, the host's clock leads)
TDM8_OUT_SYNC=${TDM8_OUT_SYNC:-async}
# configuration power: bMaxPower in mA, and whether bmAttributes says
# self-powered (a board with its own supply)
TDM8_MAX_POWER_MA=${TDM8_MAX_POWER_MA:-250}
TDM8_SELF_POWERED=${TDM8_SELF_POWERED:-no}

CFG=/sys/kernel/config
G=$CFG/usb_gadget/g
RUN=/run/tdm8

die() { echo "tdm8-uac2: $*" >&2; exit 1; }

# state_dir: TDM8_STATE_DIR exists afterwards. When it is a link into a data
# partition that does not hold the directory yet, the link's target is made.
state_dir() {
	if [ ! -d "$TDM8_STATE_DIR" ]; then
		mkdir -p "$(readlink "$TDM8_STATE_DIR" || echo "$TDM8_STATE_DIR")"
	fi
}

# derived_mac ROLE: a locally administered unicast address (first octet 02),
# the other five octets from the MD5 of the serial and ROLE: stable per board
derived_mac() {
	printf '%s %s' "$TDM8_SERIAL" "$1" | md5sum |
		sed 's/^\(..\)\(..\)\(..\)\(..\)\(..\).*/02:\1:\2:\3:\4:\5/'
}

# fresh_identity: an unprovisioned image enumerates the same way at every boot.
# An empty serial becomes 12 random hex digits, made once and kept; empty
# addresses derive from it.
fresh_identity() {
	if [ -z "$TDM8_SERIAL" ]; then
		state_dir
		f=$TDM8_STATE_DIR/usb-serial
		if [ ! -s "$f" ]; then
			od -An -N6 -tx1 /dev/urandom | tr -d ' \n' | tr a-f A-F > "$f.new"
			mv "$f.new" "$f"
		fi
		TDM8_SERIAL=$(cat "$f")
        if [ -n "${TDM8_ENTITY_CONF:-}" ]; then
            model=$(sed -n 's/^entity_model_id=0[xX]//p' "$TDM8_ENTITY_CONF" | tr a-f A-F)
            case "$model" in ''|*[!0-9A-F]*) echo "invalid entity model for USB serial" >&2; exit 1;; esac
            [ "${#model}" = 16 ] || { echo "invalid entity model width" >&2; exit 1; }
            TDM8_SERIAL=$model-$TDM8_SERIAL
        fi
	fi
	if [ -z "$TDM8_ECM_DEV_ADDR" ]; then
		TDM8_ECM_DEV_ADDR=$(derived_mac device)
	fi
	if [ -z "$TDM8_ECM_HOST_ADDR" ]; then
		TDM8_ECM_HOST_ADDR=$(derived_mac host)
	fi
}

# bytes per sample on the USB wire; must agree with TDM8_FORMAT
ssize_for() {
	case "$1" in
	S16_LE)  echo 2 ;;
	S24_3LE) echo 3 ;;
	S32_LE)  echo 4 ;;
	*) die "unsupported TDM8_FORMAT=$1 (use S16_LE, S24_3LE or S32_LE)" ;;
	esac
}

# resolve an ALSA card id (or any substring of its /proc/asound/cards line)
# to its numeric index; prints nothing and fails if it is not registered
card_index() {
	awk -v pat="$1" '
		/^[ ]*[0-9]+ \[/ {
			id = $0
			sub(/^[ ]*[0-9]+ \[[ ]*/, "", id)
			sub(/[ ]*\].*$/, "", id)
			if (id == pat) { exact = $1; done = 1; exit }
			if (fuzzy == "" && index($0, pat) > 0) fuzzy = $1
		}
		END {
			if (done)          { print exact; exit 0 }
			if (fuzzy != "")   { print fuzzy; exit 0 }
			exit 1
		}
	' /proc/asound/cards
}

wait_for_card() {
	i=0
	while [ "$i" -lt "$TDM8_WAIT_CARDS" ]; do
		card_index "$1" && return 0
		i=$((i + 1))
		sleep 1
	done
	return 1
}

# ---------------------------------------------------------------- gadget ----

gadget_down() {
	[ -d "$G" ] || return 0
	echo "" > "$G/UDC" 2>/dev/null || true
	for l in "$G"/os_desc/* "$G"/configs/*/*; do [ -L "$l" ] && rm -f "$l"; done || true
	rmdir "$G"/configs/*/strings/* "$G"/configs/* "$G"/functions/* \
	      "$G"/strings/* "$G" 2>/dev/null || true
}

# f_uac2 registers its ALSA card as UAC2Gadget. A profile that names another
# card ID (uac2-milan.env: MilanUSB) gets it once the card exists, so programs
# open hw:CARD=<id> whatever else is plugged in.
card_rename() {
	[ "$TDM8_GADGET_CARD_ID" != UAC2Gadget ] || return 0
	i=0
	while [ "$i" -lt "$((TDM8_WAIT_CARDS * 10))" ]; do
		for c in /sys/class/sound/card*; do
			[ -r "$c/id" ] || continue
			case "$(cat "$c/id")" in
			"$TDM8_GADGET_CARD_ID")
				return 0 ;;
			UAC2Gadget)
				printf %s "$TDM8_GADGET_CARD_ID" > "$c/id" || die "cannot name card $(basename "$c") $TDM8_GADGET_CARD_ID"
				echo "tdm8-uac2: gadget card $(basename "$c") is $TDM8_GADGET_CARD_ID"
				return 0 ;;
			esac
		done
		usleep 100000
		i=$((i + 1))
	done
	die "the gadget's ALSA card never appeared"
}

# channel_names PREFIX COUNT [FILE FIRST [NUMBER]]: COUNT names, one a line:
# FILE's lines FIRST.. where they hold a name, "PREFIX nn" where they do not,
# nn counting from NUMBER (default 1). A name longer than an AVDECC
# object_name (64 octets) is not one milan-ctrld wrote.
channel_names() {
	awk -v prefix="$1" -v n="$2" -v file="${3:-}" -v first="${4:-1}" -v number="${5:-1}" 'BEGIN {
		if (file != "") while ((getline s < file) > 0) line[++k] = s
		for (c = 1; c <= n; c++) {
			s = line[first + c - 1]
			if (s ~ /^[ \t]*$/ || length(s) > 64) s = sprintf("%s %02d", prefix, number + c - 1)
			print s
		}
	}'
}

# cluster_names_file: the AUDIO_CLUSTERs' names milan-ctrld left at its last
# run, when TDM8_CHANNEL_NAMES=milan and the file has one per channel. Per
# entity model, as milan-bridge.sh names it: another model's are not these.
cluster_names_file() {
	[ "$TDM8_CHANNEL_NAMES" = milan ] || return 0
	cf=$TDM8_CHANNEL_NAMES_FILE
	if [ -z "$cf" ]; then
		model=$(sed -n 's/^entity_model_id=0[xX]//p' "${TDM8_ENTITY_CONF:-/etc/milan/entity.conf}" 2>/dev/null |
			tr a-f A-F | sed 's/^0*//')
		cf=$TDM8_STATE_DIR/cluster-names-${model:-unknown}
	fi
	[ -r "$cf" ] || return 0
	lines=$(($(wc -l < "$cf")))
	want=$((2 * TDM8_CHANNELS + TDM8_CHANNEL_NAMES_EXTRA_INPUTS + TDM8_CHANNEL_NAMES_EXTRA_OUTPUTS + TDM8_CHANNEL_NAMES_LOOPBACK))
	if [ "$lines" != "$want" ]; then
		echo "tdm8-uac2: $cf names $lines clusters, not $want: default channel names" >&2
		return 0
	fi
	echo "$cf"
}

# loopback_names_file: the names file when it names the loopback's clusters.
# Past the file's last line a loopback channel has its default name.
loopback_names_file() {
	[ "$TDM8_CHANNEL_NAMES_LOOPBACK" != 0 ] && echo "$names_file"
	return 0
}

# popcount MASK: the bits set in MASK (0x3 -> 2), the channels it locates
popcount() {
	m=$(($1)); k=0
	while [ "$m" -ne 0 ]; do k=$((k + (m & 1))); m=$((m >> 1)); done
	echo "$k"
}

# set_channel_names ATTR NAMES: the whole list in one write(2), read back.
# configfs replaces the list at every write, and the board's /bin/sh is bash,
# whose builtins line-buffer stdout: printf/echo redirected to ATTR write one
# line at a time and leave only the last name (4.0.2-rc0 never bound). The
# list goes through a file and a single dd block (configfs takes one page).
set_channel_names() {
	t=$(mktemp) || return 1
	rc=1
	if printf '%s\n' "$2" > "$t" && [ $(($(wc -c < "$t"))) -le 4096 ] &&
	   dd if="$t" of="$1" bs=4096 count=1 2>/dev/null && [ "$(cat "$1")" = "$2" ]; then
		rc=0
	fi
	rm -f "$t"
	return "$rc"
}

# uac2_names FUNCTION_DIR: name every entity of the audio function after the
# direction it carries, so a host never shows f_uac2's generic names
# ("USBD Out", "Capture Channels") or numbers that hide which side is which.
uac2_names() {
	if [ -n "$TDM8_IN_NAME" ] || [ -n "$TDM8_OUT_NAME" ]; then
		[ -e "$1/p_ot_name" ] || die "this f_uac2 has no terminal names (TDM8_IN_NAME, TDM8_OUT_NAME)"
		[ -n "$TDM8_IN_NAME" ] && [ -n "$TDM8_OUT_NAME" ] || die "name both directions: TDM8_IN_NAME and TDM8_OUT_NAME"
		echo "$TDM8_FUNCTION_NAME"          > "$1/if_ctrl_name"
		# f_uac2 p_* is the host's input, c_* its output (see the header)
		echo "$TDM8_IN_NAME"                > "$1/p_ot_name"
		echo "$TDM8_IN_SOURCE_NAME"         > "$1/p_it_name"
		echo "$TDM8_IN_NAME Clock"          > "$1/clksrc_in_name"
		echo "$TDM8_IN_NAME Volume"         > "$1/p_fu_vol_name"
		echo "$TDM8_OUT_NAME"               > "$1/c_it_name"
		echo "$TDM8_OUT_SINK_NAME"          > "$1/c_ot_name"
		echo "$TDM8_OUT_NAME Clock"         > "$1/clksrc_out_name"
		echo "$TDM8_OUT_NAME Volume"        > "$1/c_fu_vol_name"
	fi
	# Channels with a predefined location take their names from it.
	[ "$count" != 0 ] || return 0
	# Fail closed: without the list, a host numbers the channels or, worse,
	# reads unrelated strings as their names.
	[ -e "$1/p_ch_names" ] || die "this f_uac2 has no p_ch_names/c_ch_names channel names"
	names_file=$(cluster_names_file)
	for dir in p c; do
		eval "n=\$${dir}_count; mask=\$${dir}_chmask"
		[ "$n" != 0 ] || continue
		# f_uac2 names only the channels without a location (uac2-patches/0009):
		# a mask (the ios profile's TDM8_OUT_CHMASK) locates the first ones, and
		# the names start after them
		located=$(popcount "$mask")
		n=$((n - located))
		[ "$n" -gt 0 ] || continue
		# the file's input names first, then any extra input clusters', then its output names,
		# any extra output clusters' and last the loopback clusters', whose names the loopback's
		# channels take after the inputs
		if [ "$dir" = p ]; then prefix=$TDM8_IN_CHANNEL_PREFIX; first=1; extra=$loop
		else prefix=$TDM8_OUT_CHANNEL_PREFIX; first=$((TDM8_CHANNELS + TDM8_CHANNEL_NAMES_EXTRA_INPUTS + 1)); extra=0; fi
		first=$((first + located))
		n=$((n - extra))
		names=$(channel_names "$prefix" "$n" "$names_file" "$first" $((located + 1)))
		tail=""
		if [ "$extra" != 0 ]; then
			tail=$(channel_names "$TDM8_LOOPBACK_CHANNEL_PREFIX" "$extra" "$(loopback_names_file)" \
				$((2 * TDM8_CHANNELS + TDM8_CHANNEL_NAMES_EXTRA_INPUTS + TDM8_CHANNEL_NAMES_EXTRA_OUTPUTS + 1)))
		fi
		if set_channel_names "$1/${dir}_ch_names" "$names${tail:+
$tail}"; then continue; fi
		# a name f_uac2 refuses must not cost the host its audio
		[ -n "$names_file" ] || die "${dir}_ch_names: f_uac2 refused the names"
		echo "tdm8-uac2: ${dir}_ch_names: f_uac2 refused names from $names_file: default channel names" >&2
		if [ "$extra" != 0 ]; then tail=$(channel_names "$TDM8_LOOPBACK_CHANNEL_PREFIX" "$extra"); fi
		set_channel_names "$1/${dir}_ch_names" "$(channel_names "$prefix" "$n" "" 1 $((located + 1)))${tail:+
$tail}" ||
			die "${dir}_ch_names: f_uac2 refused the names"
	done
	if [ -n "$names_file" ]; then echo "tdm8-uac2: channel names from $names_file"; fi
}

gadget_up() {
	fresh_identity
	# validate the format first: a typo here is cheaper to report before we
	# have taken the UDC away from whatever gadget currently owns it
	case "$TDM8_NET_FUNCTION" in
	ecm|ncm|rndis) ;;
	*) die "unsupported TDM8_NET_FUNCTION=$TDM8_NET_FUNCTION" ;;
	esac
	case "$TDM8_USB_PROFILE" in
	''|ios) ;;
	*) die "unsupported TDM8_USB_PROFILE=$TDM8_USB_PROFILE (use ios or leave it empty)" ;;
	esac
	case "$TDM8_OUT_SYNC" in
	async|adaptive) ;;
	*) die "unsupported TDM8_OUT_SYNC=$TDM8_OUT_SYNC (use async or adaptive)" ;;
	esac
	case "$TDM8_CLK_SET_CUR:$TDM8_SELF_POWERED" in
	yes:yes|yes:no|no:yes|no:no) ;;
	*) die "TDM8_CLK_SET_CUR and TDM8_SELF_POWERED take yes or no" ;;
	esac
	case "$TDM8_MAX_POWER_MA" in
	''|*[!0-9]*) die "TDM8_MAX_POWER_MA=$TDM8_MAX_POWER_MA is not a number of mA" ;;
	esac
	[ "$TDM8_MAX_POWER_MA" -le 500 ] || die "TDM8_MAX_POWER_MA=$TDM8_MAX_POWER_MA: USB 2.0 allows 500 mA at most"
	ssize=$(ssize_for "$TDM8_FORMAT")
	# A zero location mask with an explicit count selects non-predefined channels.
	if [ "${TDM8_NON_PREDEFINED_CHANNELS:-no}" = yes ]; then
		chmask=0
		count=$TDM8_CHANNELS
	else
		chmask=$(printf '0x%x' $(((1 << TDM8_CHANNELS) - 1)))
		count=0
	fi
	# the loopback's channels: board -> host only, after the TDM8_CHANNELS
	loop=$TDM8_LOOPBACK_CHANNELS
	case "$loop" in
	''|*[!0-9]*) die "TDM8_LOOPBACK_CHANNELS=$loop is not a number of channels" ;;
	esac
	if [ "$loop" != 0 ]; then
		[ "$count" != 0 ] && [ "$TDM8_DIRECTION" = duplex ] ||
			die "TDM8_LOOPBACK_CHANNELS needs TDM8_NON_PREDEFINED_CHANNELS=yes and TDM8_DIRECTION=duplex"
		[ "$loop" -le "$TDM8_CHANNELS" ] || die "TDM8_LOOPBACK_CHANNELS=$loop: more than the $TDM8_CHANNELS host -> board channels"
	fi
	case "$TDM8_DIRECTION" in
	duplex)   p_chmask=$chmask; c_chmask=$chmask; p_count=$((count + loop)); c_count=$count ;;
	capture)  p_chmask=$chmask; c_chmask=0;       p_count=$count; c_count=0 ;;
	playback) p_chmask=0;       c_chmask=$chmask; p_count=0;      c_count=$count ;;
	*) die "unsupported TDM8_DIRECTION=$TDM8_DIRECTION (use duplex, capture or playback)" ;;
	esac
	# UAC2 4.1: located channels first, the rest of the count without one
	if [ -n "$TDM8_OUT_CHMASK" ] && [ "$c_count" != 0 ]; then
		case "$TDM8_OUT_CHMASK" in
		0x[0-9a-fA-F]*) ;;
		*) die "TDM8_OUT_CHMASK=$TDM8_OUT_CHMASK is not a hex mask (0x...)" ;;
		esac
		[ $((TDM8_OUT_CHMASK & ~0x07ffffff)) = 0 ] && [ $((TDM8_OUT_CHMASK)) != 0 ] ||
			die "TDM8_OUT_CHMASK=$TDM8_OUT_CHMASK: UAC2 has 27 locations (0x1 to 0x7ffffff)"
		bits=0 m=$((TDM8_OUT_CHMASK))
		while [ "$m" != 0 ]; do bits=$((bits + (m & 1))); m=$((m >> 1)); done
		[ "$bits" -le "$c_count" ] || die "TDM8_OUT_CHMASK=$TDM8_OUT_CHMASK locates more than $c_count channels"
	fi

	modprobe libcomposite 2>/dev/null || true
	grep -q " $CFG configfs" /proc/mounts || mount -t configfs none "$CFG"

	# there is exactly one DRD controller, so take it back from any other gadget
	for o in "$CFG"/usb_gadget/*; do
		[ -d "$o" ] || continue
		echo "" > "$o/UDC" 2>/dev/null || true
	done
	gadget_down

	udc=${TDM8_UDC:-$(ls /sys/class/udc 2>/dev/null | head -1)}
	[ -n "$udc" ] || die "no UDC in /sys/class/udc (is the DWC3 in peripheral mode?)"

	mkdir -p "$G"
	echo 0x1d6b > "$G/idVendor"		# Linux Foundation
	echo 0x0104 > "$G/idProduct"		# Multifunction Composite Gadget
	/usr/sbin/usb-bcd-device /etc/os-release > "$G/bcdDevice"
	echo 0x0200 > "$G/bcdUSB"		# USB 2.0: this board has no USB3 PHY
	if [ "$TDM8_ECM" = yes ]; then
		# Miscellaneous / Common / Interface Association Descriptor: the
		# correct triple for a composite device built from IAD functions
		echo 0xef > "$G/bDeviceClass"
		echo 0x02 > "$G/bDeviceSubClass"
		echo 0x01 > "$G/bDeviceProtocol"
	fi

	mkdir -p "$G/strings/0x409"
	echo "Kebag-Logic"                            > "$G/strings/0x409/manufacturer"
	echo "$TDM8_PRODUCT"                          > "$G/strings/0x409/product"
	echo "$TDM8_SERIAL"                           > "$G/strings/0x409/serialnumber"

	f=$G/functions/uac2.0
	mkdir -p "$f"
	# Select completion recording before binding the audio function.
	if [ -w /sys/module/u_audio/parameters/diagnostics ]; then
		enabled=N
		[ ! -x /usr/sbin/avb-diag ] || ! /usr/sbin/avb-diag enabled || enabled=Y
		echo "$enabled" > /sys/module/u_audio/parameters/diagnostics || exit 1
	fi
	# The profile's kernel knobs: a kernel without uac2-patches/0009 would
	# refuse to bind a partial mask, so both stay off there.
	if [ -n "$TDM8_OUT_CHMASK" ] || [ "$TDM8_CLK_SET_CUR" = yes ]; then
		if [ ! -e "$f/clk_set_cur" ]; then
			echo "tdm8-uac2: this f_uac2 has no clk_set_cur (uac2-patches/0009):" \
			     "TDM8_OUT_CHMASK and TDM8_CLK_SET_CUR left out" >&2
		else
			case "$TDM8_OUT_CHMASK:$c_count" in
			:*) ;;
			*:0)
				echo "tdm8-uac2: TDM8_OUT_CHMASK needs an explicit channel count" \
				     "(TDM8_NON_PREDEFINED_CHANNELS=yes, duplex or playback): left out" >&2 ;;
			*) c_chmask=$TDM8_OUT_CHMASK ;;
			esac
			if [ "$TDM8_CLK_SET_CUR" = yes ]; then
				echo 1 > "$f/clk_set_cur"
			fi
		fi
	fi
	if [ "$count" != 0 ]; then
		echo "$p_count" > "$f/p_channels"
		echo "$c_count" > "$f/c_channels"
	fi
	echo "$p_chmask"  > "$f/p_chmask"	# board -> host (USB IN)
	echo "$c_chmask"  > "$f/c_chmask"	# host -> board (USB OUT)
	echo "$TDM8_RATE" > "$f/p_srate"
	echo "$TDM8_RATE" > "$f/c_srate"
	echo "$ssize"     > "$f/p_ssize"
	echo "$ssize"     > "$f/c_ssize"
	if [ "${TDM8_HOST_VOLUME:-no}" = yes ]; then
		# Let the host handle gain and mute in both audio directions.
		for control in p_volume_present p_mute_present c_volume_present c_mute_present; do
			echo 0 > "$f/$control"
		done
	fi
	# explicit feedback on the OUT endpoint: the host rate-adapts to the FPGA
	if [ -e "$f/c_sync" ];     then echo "$TDM8_OUT_SYNC"   > "$f/c_sync";     fi
	if [ -e "$f/fb_max" ];     then echo "$TDM8_FB_MAX"     > "$f/fb_max";     fi
	if [ -e "$f/req_number" ]; then echo "$TDM8_REQ_NUMBER" > "$f/req_number"; fi
	if [ -n "$TDM8_OUT_REQ_NUMBER" ]; then
		[ -e "$f/c_req_number" ] || die "this f_uac2 has no c_req_number (TDM8_OUT_REQ_NUMBER=$TDM8_OUT_REQ_NUMBER)"
		echo "$TDM8_OUT_REQ_NUMBER" > "$f/c_req_number"
	fi
	if [ -n "$TDM8_HS_BINT" ]; then
		[ -e "$f/p_hs_bint" ] || die "this f_uac2 has no p_hs_bint/c_hs_bint (TDM8_HS_BINT=$TDM8_HS_BINT)"
		echo "$TDM8_HS_BINT" > "$f/p_hs_bint"
		echo "$TDM8_HS_BINT" > "$f/c_hs_bint"
	fi
	if [ -e "$f/function_name" ]; then
		echo "$TDM8_FUNCTION_NAME" > "$f/function_name"
	fi
	uac2_names "$f"
	# f_uac2 names these from the host's side: c_terminal_type is the source
	# of the host's capture (USB IN), p_terminal_type the sink of its playback
	if [ -n "$TDM8_IN_TERMINAL_TYPE" ]; then
		[ -e "$f/c_terminal_type" ] || die "this f_uac2 has no c_terminal_type (TDM8_IN_TERMINAL_TYPE=$TDM8_IN_TERMINAL_TYPE)"
		echo "$TDM8_IN_TERMINAL_TYPE" > "$f/c_terminal_type"
	fi
	if [ -n "$TDM8_OUT_TERMINAL_TYPE" ]; then
		[ -e "$f/p_terminal_type" ] || die "this f_uac2 has no p_terminal_type (TDM8_OUT_TERMINAL_TYPE=$TDM8_OUT_TERMINAL_TYPE)"
		echo "$TDM8_OUT_TERMINAL_TYPE" > "$f/p_terminal_type"
	fi

	if [ "$TDM8_ECM" = yes ]; then
		# NCM and RNDIS get the same usb0: the kernel's bulk_mbps cap, the
		# priority bands at bind and the Microsoft OS descriptors that give
		# Windows its in-box driver. paced names the function in messages;
		# it is empty for ECM, which has none of these.
		case $TDM8_NET_FUNCTION in
		ecm) paced= ;;
		ncm) paced=NCM compat=WINNCM subcompat= ;;
		rndis) paced=RNDIS compat=RNDIS subcompat=5162001 ;;
		esac
		net=$G/functions/$TDM8_NET_FUNCTION.usb0
		mkdir -p "$net"
		if [ -n "$TDM8_ECM_DEV_ADDR" ]; then
			echo "$TDM8_ECM_DEV_ADDR" > "$net/dev_addr"
		fi
		if [ -n "$TDM8_ECM_HOST_ADDR" ]; then
			echo "$TDM8_ECM_HOST_ADDR" > "$net/host_addr"
		fi
		if [ -n "$paced" ]; then
			# Fail closed on a kernel lacking the BOS/MS OS 2.0 extension.
			[ -e "$G/os_desc/use_ms_os_20" ] || die "kernel lacks MS OS 2.0 configfs support"
			# u_ether requires a %d template, then assigns the free index.
			echo 'usb%d' > "$net/ifname"
			[ -e "$net/bulk_mbps" ] || die "$paced kernel lacks bulk_mbps"
			echo "$TDM8_NCM_BULK_MBPS" > "$net/bulk_mbps"
			[ "$(cat "$net/bulk_mbps")" = "$TDM8_NCM_BULK_MBPS" ] ||
				die "$paced bulk_mbps readback failed"
			# qmult also bounds received transfers waiting for the NAPI thread.
			echo 1 > "$net/qmult"
			echo 0x0210 > "$G/bcdUSB"
			echo 1 > "$G/os_desc/use"
			echo 0xbc > "$G/os_desc/b_vendor_code"
			echo MSFT100 > "$G/os_desc/qw_sign"
			echo "$compat" > "$net/os_desc/interface.$TDM8_NET_FUNCTION/compatible_id"
			printf '%s\n' "$subcompat" > "$net/os_desc/interface.$TDM8_NET_FUNCTION/sub_compatible_id"
			echo 1 > "$G/os_desc/use_ms_os_20"
			if [ "$TDM8_NET_FUNCTION" = rndis ]; then
				# The IAD as Miscellaneous / RNDIS over Ethernet, a class
				# Windows also binds its RNDIS driver by. Bare hex: f_rndis
				# reads these with %02hhx.
				echo ef > "$net/class"
				echo 04 > "$net/subclass"
				echo 01 > "$net/protocol"
			elif [ -n "$TDM8_NCM_NAME" ]; then
				# Fail closed on a kernel lacking the NCM interface string patch.
				[ -e "$net/if_ctrl_name" ] || die "kernel lacks the NCM if_ctrl_name attribute"
				echo "$TDM8_NCM_NAME" > "$net/if_ctrl_name"
			fi
		fi
	fi

	mkdir -p "$G/configs/c.1/strings/0x409"
	echo "$TDM8_CONFIG_NAME" > "$G/configs/c.1/strings/0x409/configuration"
	if [ "$TDM8_SELF_POWERED" = yes ]; then
		echo 0xc0 > "$G/configs/c.1/bmAttributes"	# one, self-powered
	fi
	echo "$TDM8_MAX_POWER_MA" > "$G/configs/c.1/MaxPower"
	# Link order allocates interface numbers. Do not sort these symlinks.
	# RNDIS goes first (control/data 0/1), the order Windows expects of a
	# composite device with RNDIS. Otherwise audio remains first (0..2 in
	# duplex) and NCM or ECM control/data follow (3/4).
	if [ "$TDM8_ECM" = yes ] && [ "$TDM8_NET_FUNCTION" = rndis ]; then
		ln -sf "$net" "$G/configs/c.1/"
	fi
	ln -sf "$f" "$G/configs/c.1/"
	if [ "$TDM8_ECM" = yes ]; then
		if [ "$TDM8_NET_FUNCTION" != rndis ]; then
			ln -sf "$net" "$G/configs/c.1/"
		fi
		if [ -n "$paced" ]; then
			ln -s "$G/configs/c.1" "$G/os_desc/c.1"
		fi
	fi

	if command -v udevadm >/dev/null 2>&1; then udevadm settle -t 5 || true; fi
	echo "$udc" > "$G/UDC"
	if [ "$TDM8_ECM" = yes ] && [ -n "$paced" ]; then
		[ "$(cat "$net/ifname")" = usb0 ] || die "$paced did not get reserved interface usb0"
		/usr/sbin/usb-net-priority.sh usb0 || die "cannot install $paced priority bands"
	fi

	# usb0 comes up with its IPv6 link-local address; IPv4 only if provisioned
	if [ "$TDM8_ECM" = yes ]; then
		if [ -n "$TDM8_USB0_IP" ]; then
			ip addr add "$TDM8_USB0_IP" dev usb0 2>/dev/null || true
		fi
		ip link set usb0 up || true
	fi

	card_rename

	echo "tdm8-uac2: gadget bound to $udc" \
	     "(p_chmask=$p_chmask c_chmask=$c_chmask, dir=$TDM8_DIRECTION, loopback $loop," \
	     "${TDM8_RATE} Hz, ${ssize}-byte samples, OUT sync=$TDM8_OUT_SYNC)"
	# what the queued IN requests hold, the USB share of the board -> host
	# latency; queued OUT requests only bound how late their completions may run
	if [ -n "$TDM8_HS_BINT" ]; then
		us=$((125 << (TDM8_HS_BINT - 1)))
		out=${TDM8_OUT_REQ_NUMBER:-$TDM8_REQ_NUMBER}
		echo "tdm8-uac2: bInterval $TDM8_HS_BINT ($us us packets)," \
		     "IN $TDM8_REQ_NUMBER requests queued, $((TDM8_REQ_NUMBER * us)) us of USB buffering;" \
		     "OUT $out, $((out * us)) us of completion delay ridden"
	fi
}

# ---------------------------------------------------------------- bridge ----

loop_start() { # <tag> <capture dev> <playback dev>
	tag=$1; capt=$2; play=$3
	command -v alsaloop >/dev/null 2>&1 \
		|| die "alsaloop is missing (BR2_PACKAGE_ALSA_UTILS_ALSALOOP)"
	alsaloop -C "$capt" -P "$play" \
		 -c "$TDM8_CHANNELS" -r "$TDM8_RATE" -f "$TDM8_FORMAT" \
		 -t "$TDM8_LATENCY_US" -S "$TDM8_SYNC" -z \
		 >/dev/null 2>&1 &
	echo $! > "$RUN/$tag.pid"
	echo "tdm8-uac2: $tag $capt -> $play (pid $!)"
}

loop_stop() {
	for p in "$RUN"/*.pid; do
		[ -f "$p" ] || continue
		pid=$(cat "$p")
		kill "$pid" 2>/dev/null || true
		rm -f "$p"
	done
}

bridge_up() {
	mkdir -p "$RUN"
	loop_stop

	# eudev normally modprobes these off the DT modalias; do it explicitly
	# too so a missing uevent does not turn into a 20-second timeout
	for m in snd-soc-davinci-mcasp snd-soc-kl-tdm8-dummy snd-soc-simple-card; do
		modprobe "$m" 2>/dev/null || true
	done

	# only wait for the card(s) the enabled direction(s) actually need
	case "$TDM8_DIRECTION" in
	duplex)   need="$TDM8_CARD_ID_RX $TDM8_CARD_ID_TX" ;;
	capture)  need="$TDM8_CARD_ID_RX" ;;
	playback) need="$TDM8_CARD_ID_TX" ;;
	*)        die "unsupported TDM8_DIRECTION=$TDM8_DIRECTION" ;;
	esac
	for c in $need; do
		wait_for_card "$c" >/dev/null \
			|| die "ALSA card '$c' never appeared - is the McASP node enabled and snd-soc-kl-tdm8-dummy loaded?"
	done
	wait_for_card "$TDM8_GADGET_CARD_ID" >/dev/null \
		|| die "ALSA card '$TDM8_GADGET_CARD_ID' never appeared - the UAC2 gadget is not bound"

	tdm_rx=$(card_index "$TDM8_CARD_ID_RX" 2>/dev/null || true)
	tdm_tx=$(card_index "$TDM8_CARD_ID_TX" 2>/dev/null || true)
	gad=$(card_index "$TDM8_GADGET_CARD_ID")

	# The FPGA is the clock master: with no BCLK/FSYNC on the link the McASP
	# never advances and the loops stall. Bring the FPGA up before this runs.
	case "$TDM8_DIRECTION" in
	duplex)
		loop_start to-host   "hw:$tdm_rx,0" "hw:$gad,0"
		loop_start from-host "hw:$gad,0"    "hw:$tdm_tx,0"
		;;
	capture)
		loop_start to-host   "hw:$tdm_rx,0" "hw:$gad,0"
		;;
	playback)
		loop_start from-host "hw:$gad,0"    "hw:$tdm_tx,0"
		;;
	*)
		die "unsupported TDM8_DIRECTION=$TDM8_DIRECTION"
		;;
	esac
}

bridge_down() { loop_stop; }

# ---------------------------------------------------------------- status ----

status() {
	echo "--- ALSA cards ---"
	cat /proc/asound/cards 2>/dev/null || echo "(no sound cards)"
	echo "--- gadget ---"
	if [ -d "$G" ]; then
		echo "UDC:        $(cat "$G/UDC" 2>/dev/null)"
		echo "functions:  $(ls "$G/functions" 2>/dev/null | tr '\n' ' ')"
		for a in p_channels c_channels p_chmask c_chmask p_srate c_srate p_ssize c_ssize c_sync fb_max req_number \
		         c_req_number p_hs_bint c_hs_bint; do
			if [ -e "$G/functions/uac2.0/$a" ]; then
				echo "uac2.$a = $(cat "$G/functions/uac2.0/$a")"
			fi
		done
		for a in p_ch_names c_ch_names; do
			if [ -e "$G/functions/uac2.0/$a" ]; then
				echo "uac2.$a = $(grep -c . "$G/functions/uac2.0/$a") names"
			fi
		done
	else
		echo "(no gadget at $G)"
	fi
	echo "--- bridge ---"
	for p in "$RUN"/*.pid; do
		[ -f "$p" ] || continue
		pid=$(cat "$p")
		if kill -0 "$pid" 2>/dev/null; then
			echo "$(basename "$p" .pid): running (pid $pid)"
		else
			echo "$(basename "$p" .pid): DEAD"
		fi
	done
	echo "--- PCM state ---"
	for s in /proc/asound/card*/pcm*/sub*/status; do
		[ -f "$s" ] || continue
		echo "== $s"
		cat "$s"
	done
}

case "${1:-status}" in
up)          gadget_up; bridge_up ;;
down)        bridge_down; gadget_down ;;
gadget-up)   gadget_up ;;
gadget-down) gadget_down ;;
bridge-up)   bridge_up ;;
bridge-down) bridge_down ;;
status)      status ;;
*) echo "usage: $0 {up|down|status|gadget-up|gadget-down|bridge-up|bridge-down}" >&2; exit 1 ;;
esac
