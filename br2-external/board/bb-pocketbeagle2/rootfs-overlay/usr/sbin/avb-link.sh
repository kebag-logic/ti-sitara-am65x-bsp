#!/bin/sh
# Check the AVB port's link policy: no flow control, no EEE.
# Usage: avb-link.sh [train|check|status] (default: status).
# Inputs: AVB_ENV, ethtool, milan-phyreg; root (the PHY's MMD registers).
# Outputs: one line per item, a verdict; check also /run/avb/link-check, syslog and the kernel log.

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# The link policy of the PocketBeagle 2 Ethernet Cap's eth0 (docs/link-policy.md),
# read back from the PHY and the MAC, beside avb-irq.sh's and avb-cgroup.sh's
# checks:
#
#   pause settings     ethtool -a: Autonegotiate off, RX off, TX off
#                      (avb-shaper.sh start sets them; the owner's 12-03)
#   pause advertised   ethtool: "Advertised pause frame use: No"; and the
#                      PHY's own advertisement, register 4: PAUSE (bit 10) and
#                      ASYM_PAUSE (bit 11) clear
#   EEE advertised     MMD 7.60, the PHY's EEE advertisement: 0 (the device
#                      tree's eee-broken-100tx/-1000t, the DP83867 driver's
#                      phy_disable_eee). EEE active would need it and the
#                      partner's 7.61 to share a bit
#   LPI on the line    MMD 3.1, PCS status 1 (IEEE 802.3 45.2.3.2): Tx and Rx
#                      LPI received (bits 11, 10, latched since the last
#                      read) and Tx and Rx LPI indication (bits 9, 8): all
#                      clear, else EEE was active on the link
#   ethtool's EEE      --show-eee: "not supported" on am65-cpsw (no LPI ops);
#                      enabled or active anywhere is a FAIL
#   PAUSE frames       ethtool -S's port counters rx_pause_frames and
#                      tx_pause_frames: 0 since the driver started (the host
#                      port's p0_* are inside the switch, not on the wire)
#   the partner        register 5 (its PAUSE bits) and MMD 7.61 (its EEE), as
#                      information: the bridge neither uses nor answers them
#
# The registers come through milan-phyreg (milan-linux), which reads MMD
# registers by way of registers 13 and 14; eth0 must be up (am65-cpsw attaches
# the PHY when the port opens and answers no MII ioctl on a closed port), and
# nothing else may be changing its link settings during a check. S05 checks
# the attached PHY. S07 checks before admitting the MAC and S95 checks again.
# No link is needed: the PHY's own registers read the same without a cable.
#
# A PHY not attached to the port yet shows no policy, right or wrong:
# milan-phyreg's SIOCGMIIPHY fails with EINVAL (the port closed), EOPNOTSUPP or
# ENODEV (open, its PHY not connected). It is read again every 0.2 s for
# AVB_LINK_PHY_WAIT_S seconds (3) while the port is open, once per boot: the
# first wait leaves AVB_RUN_DIR/link-phy-waited, and later checks go on at
# once. Still not attached, and nothing else failing, the verdict is PENDING:
# the boot goes on, and verify-pending reads the PHY once it is attached. The
# settings themselves are made before any check (avb-shaper.sh attach, the
# DP83867's boot training), so PENDING leaves the policy set but not yet shown.
# Any other error of milan-phyreg (none installed, a register read failing) is
# a FAIL: the port is not admitted on a PHY nobody can read.
#
# check   prints the lines and "avb-link: RESULT: PASS", "... FAIL (n)" or
#         "... PENDING", keeps them in AVB_RUN_DIR/link-check
#         (/run/avb/link-check), and on a FAIL logs each failed item to syslog
#         (daemon.err, tag avb-link) and to the kernel log (/dev/kmsg), where
#         dmesg, the install proof and the qual find it; a PENDING goes to
#         syslog alone, as a warning (the kernel log keeps what failed). Exit
#         0 = PASS, 1 = FAIL (a policy item read and wrong, or a register not
#         read for any reason but a PHY not attached), 2 = no such interface,
#         3 = PENDING.
# status  the same lines and verdict, nothing kept or logged; exit as check.
# verify-pending [OPEN_ID]
#         after a PENDING, for the open OPEN_ID of the port (avb_open_id;
#         S95avb starts it after admitting the port): check again every second,
#         for AVB_LINK_VERIFY_S seconds (300) at most, one check each time.
#         PASS: kept and logged as check does. FAIL: kept and logged, and the
#         port refused (S95avb link-refused OPEN_ID: taken down, the stack
#         kept). The port closed or opened again since: nothing more to show
#         for that open, exit 0. Still not attached: an error, the port left.
#
# usage: avb-link.sh [train|check|status|verify-pending [OPEN_ID]]

ENV_FILE=${AVB_ENV:-/etc/avb/avb.env}
if [ -r "$ENV_FILE" ]; then . "$ENV_FILE"; fi

IF=${AVB_INTERFACE:-eth0}
SYS=${AVB_SYSFS:-/sys}
PHYREG=${AVB_PHYREG:-milan-phyreg}
KMSG=${AVB_KMSG:-/dev/kmsg}
RESULT_FILE=${AVB_RUN_DIR:-/run/avb}/link-check
PHY_WAIT_S=${AVB_LINK_PHY_WAIT_S:-3}
WAITED=${AVB_RUN_DIR:-/run/avb}/link-phy-waited
VERIFY_S=${AVB_LINK_VERIFY_S:-300}
REFUSE=${AVB_LINK_REFUSE:-/etc/init.d/S95avb link-refused}

fails=0
pending=
say() { echo "avb-link: $*"; }
pass() { say "$1: $2: PASS"; }
fail() { say "$1: $2: FAIL"; fails=$((fails + 1)); }
info() { say "$1: $2: INFO"; }

# "<autonegotiate> <rx> <tx>", as avb-shaper.sh reads them
pause_params() {
	ethtool -a "$IF" 2>/dev/null | awk -F: '
		$1 == "Autonegotiate" { a = $2 } $1 == "RX" { r = $2 } $1 == "TX" { t = $2 }
		END { gsub(/[ \t]/, "", a); gsub(/[ \t]/, "", r); gsub(/[ \t]/, "", t); print a, r, t }'
}

# the value of register $1 in milan-phyreg's output $2, as a number; empty when absent
reg() {
	v=$(echo "$2" | awk -v r="$1" '$1 == r { print $2 }')
	case "$v" in
	0x[[:xdigit:]][[:xdigit:]][[:xdigit:]][[:xdigit:]]) echo $((v)) ;;
	esac
}

hex() { printf '0x%04x' "$1"; }

# IFF_UP: the port is open, so its PHY is attached
port_open() {
	IFS= read -r flags < "$SYS/class/net/$IF/flags" 2>/dev/null || return 1
	[ $((flags & 1)) -ne 0 ]
}

nap() { usleep 200000 2>/dev/null || sleep 0.2; }

# milan-phyreg's output for the registers $@, in out; unattached=1 when it
# found no PHY attached to the port (above). Then, while the port is open,
# read again every 0.2 s for PHY_WAIT_S s, once per boot (WAITED).
read_regs() {
	tries=0
	[ -e "$WAITED" ] || tries=$((PHY_WAIT_S * 5))
	budget=$tries
	while :; do
		out=$("$PHYREG" "$IF" "$@" 2>&1); prc=$?
		unattached=
		if [ "$prc" -eq 1 ]; then
			case "$out" in
			*"SIOCGMIIPHY: Invalid argument"*|*"SIOCGMIIPHY: Operation not supported"*|*"SIOCGMIIPHY: No such device"*)
				unattached=1 ;;
			esac
		fi
		[ -n "$unattached" ] && [ "$tries" -gt 0 ] && port_open || break
		tries=$((tries - 1))
		nap
	done
	if [ -n "$unattached" ] && [ "$budget" -gt 0 ] && [ "$tries" -eq 0 ]; then
		mkdir -p "${WAITED%/*}" && : > "$WAITED"
	fi
}

run() {
	if [ ! -d "$SYS/class/net/$IF" ]; then
		say "no $IF (not the ethcap label?): nothing to check"
		return 2
	fi
	carrier=$(cat "$SYS/class/net/$IF/carrier" 2>/dev/null)
	speed=$(cat "$SYS/class/net/$IF/speed" 2>/dev/null)
	duplex=$(cat "$SYS/class/net/$IF/duplex" 2>/dev/null)
	if [ "$carrier" = 1 ]; then
		info "link" "up, ${speed:-?} Mb/s ${duplex:-?} duplex"
	elif port_open; then
		info "link" "down: the partner's registers are not read"
	else
		info "link" "$IF is down (closed): its PHY is not attached and cannot be read"
	fi

	p=$(pause_params)
	if [ "$p" = "off off off" ]; then
		pass "pause settings" "autonegotiate off, rx off, tx off"
	else
		fail "pause settings" "autonegotiate rx tx = ${p:-unreadable}, want off off off (avb-shaper.sh start)"
	fi

	pa=$(ethtool "$IF" 2>/dev/null | sed -n 's/^[[:space:]]*Advertised pause frame use:[[:space:]]*//p')
	if [ "$pa" = No ]; then
		pass "pause advertised (ethtool)" "No"
	else
		fail "pause advertised (ethtool)" "${pa:-unreadable}, want No"
	fi

	regs="4 7.60 3.1"
	[ "$carrier" = 1 ] && regs="$regs 5 7.61"
	# shellcheck disable=SC2086 # the register list is meant to split
	read_regs $regs
	r4=$(reg 4 "$out"); r760=$(reg 7.60 "$out"); r31=$(reg 3.1 "$out")
	if [ -n "$unattached" ]; then
		# no PHY attached yet: no policy shown either way, so no failure
		pending="no PHY attached to $IF yet ($(echo "$out" | tail -n 1))"
		say "PHY registers 4, 7.60, 3.1: no PHY attached yet: PENDING"
	else
		if [ -z "$r4" ]; then
			fail "PHY register 4" "unreadable ($(echo "$out" | tail -n 1))"
		elif [ $((r4 & 0x0c00)) -eq 0 ]; then
			pass "PHY register 4" "$(hex "$r4"): neither PAUSE nor ASYM_PAUSE advertised"
		else
			fail "PHY register 4" "$(hex "$r4"): PAUSE $(((r4 >> 10) & 1)) ASYM_PAUSE $(((r4 >> 11) & 1)) advertised"
		fi
		if [ -z "$r760" ]; then
			fail "PHY MMD 7.60" "unreadable ($(echo "$out" | tail -n 1))"
		elif [ "$r760" -eq 0 ]; then
			pass "PHY MMD 7.60" "0x0000: no EEE advertised"
		else
			fail "PHY MMD 7.60" "$(hex "$r760"): EEE advertised (bit 1 100BASE-TX $(((r760 >> 1) & 1)), bit 2 1000BASE-T $(((r760 >> 2) & 1)))"
		fi
		if [ -z "$r31" ]; then
			fail "PHY MMD 3.1" "unreadable ($(echo "$out" | tail -n 1))"
		elif [ $((r31 & 0x0f00)) -eq 0 ]; then
			pass "PHY MMD 3.1" "$(hex "$r31"): no Low Power Idle sent or received"
		else
			fail "PHY MMD 3.1" "$(hex "$r31"): Low Power Idle on the line (received Tx $(((r31 >> 11) & 1)) Rx $(((r31 >> 10) & 1)), now Tx $(((r31 >> 9) & 1)) Rx $(((r31 >> 8) & 1))): EEE active"
		fi
	fi
	case "$out" in *WARNING*) say "$(echo "$out" | grep WARNING)" ;; esac
	if [ "$carrier" = 1 ]; then
		r5=$(reg 5 "$out"); r761=$(reg 7.61 "$out")
		if [ -n "$r5" ]; then
			info "the partner's register 5" "$(hex "$r5"): its PAUSE $(((r5 >> 10) & 1)) ASYM_PAUSE $(((r5 >> 11) & 1)) (not used: pause is off here)"
		fi
		if [ -n "$r761" ]; then
			info "the partner's MMD 7.61" "$(hex "$r761"): its EEE 100BASE-TX $(((r761 >> 1) & 1)) 1000BASE-T $(((r761 >> 2) & 1))"
			if [ -n "$r760" ] && [ $((r760 & r761 & 0x7e)) -ne 0 ]; then
				fail "EEE" "both ends advertise $(hex $((r760 & r761 & 0x7e))): EEE negotiated"
			fi
		fi
	fi

	eee=$(ethtool --show-eee "$IF" 2>&1)
	case "$eee" in
	*"not supported"*|*"Operation not supported"*)
		info "ethtool --show-eee" "not supported (am65-cpsw has no LPI ops)" ;;
	*"EEE status: enabled"*|*"EEE status: active"*|*"enabled - active"*)
		fail "ethtool --show-eee" "$(echo "$eee" | grep -m1 'EEE status')" ;;
	*"EEE status: disabled"*|*"EEE status: not active"*)
		pass "ethtool --show-eee" "$(echo "$eee" | grep -m1 'EEE status' | sed 's/^[[:space:]]*//')" ;;
	*)
		fail "ethtool --show-eee" "unreadable ($(echo "$eee" | tail -n 1))" ;;
	esac

	counters=$(ethtool -S "$IF" 2>/dev/null | awk -F: '
		{ k = $1; gsub(/[ \t]/, "", k); v = $2; gsub(/[ \t]/, "", v) }
		k ~ /pause/ && k !~ /^p0_/ && v ~ /^[0-9]+$/ { printf "%s=%s ", k, v }')
	counters=${counters% }
	if [ -z "$counters" ]; then
		fail "PAUSE frames" "no pause counter in ethtool -S $IF"
	elif ! echo "$counters" | grep -qw 'rx_pause_frames=[0-9]*' ||
	     ! echo "$counters" | grep -qw 'tx_pause_frames=[0-9]*'; then
		fail "PAUSE frames" "incomplete port counters: $counters"
	elif echo "$counters" | tr ' ' '\n' | grep -qv '=0$'; then
		fail "PAUSE frames" "$counters (tx_: the bridge sent them; rx_: the partner did)"
	else
		pass "PAUSE frames" "$counters"
	fi

	if [ "$fails" -ne 0 ]; then
		say "RESULT: FAIL ($fails): flow control or EEE on $IF against the link policy (docs/link-policy.md)"
		return 1
	fi
	if [ -n "$pending" ]; then
		say "RESULT: PENDING: $pending; the rest passed, the PHY to be read once it is attached (verify-pending)"
		return 3
	fi
	say "RESULT: PASS"
	return 0
}

# S05 has attached the PHY and written the final advertisement. An enabled,
# powered DP83867 negotiates autonomously, even with phylink stopped. Only
# kick AN if the BMCR still needs it. A redundant restart drops the link.
train() {
	read -r state _ < "$SYS/class/net/$IF/avb_policy" && [ "$state" = held ] ||
		{ say "early training requires a held MAC"; return 1; }
	# Admission will use phylib's saved settings. Respect a forced-speed
	# profile when the owner delegated speed selection to the PHY.
	auto=$(ethtool "$IF" | awk '$1 == "Auto-negotiation:" {print $2}')
	case "$auto" in
	on) ;;
	off)
		if [ "${AVB_LINK_ADVERTISE:-full}" = phy ]; then
			say "retaining configured forced-speed profile"
			return 0
		fi
		say "full-duplex boot profile requires PHY autonegotiation"; return 1 ;;
	*) say "cannot read PHY autonegotiation setting"; return 1 ;;
	esac
	read_regs 0 4 9 7.60
	bmcr=$(reg 0 "$out"); adv=$(reg 4 "$out")
	gig=$(reg 9 "$out"); eee=$(reg 7.60 "$out")
	# A PHY not attached yet is no reason to hold the boot: it trained from
	# probe on its own (kebag-logic,boot-training), and phylink trains it at
	# admission. Its registers are checked once it is attached (check).
	if [ -n "$unattached" ]; then
		say "no PHY attached yet ($(echo "$out" | tail -n 1)): no early training check, phylink trains at admission"
		return 0
	fi
	if [ -z "$bmcr" ] || [ -z "$adv" ] || [ -z "$gig" ] || [ -z "$eee" ] ||
	   [ $((bmcr & 0xc800)) -ne 0 ] || [ $((adv & 0xc00)) -ne 0 ] || [ "$eee" -ne 0 ]; then
		say "invalid local training registers: $out"
		return 1
	fi
	# Keep the release's 100/full fallback and the configured role bits.
	if [ "${AVB_LINK_ADVERTISE:-full}" = full ] &&
	   { [ $((adv & 0x3ff)) -ne $((0x101)) ] || [ $((gig & 0x300)) -ne $((0x200)) ]; }; then
		say "unexpected full-duplex advertisement: $out"
		return 1
	fi
	if [ $((bmcr & 0x1400)) -ne $((0x1000)) ]; then
		ethtool -r "$IF" || return 1
		out=$("$PHYREG" "$IF" 0) || return 1
		bmcr=$(reg 0 "$out")
		[ -n "$bmcr" ] && [ $((bmcr & 0xdc00)) -eq $((0x1000)) ] ||
			{ say "PHY did not enable AN: $out"; return 1; }
	fi
	read -r uptime _ < /proc/uptime || return 1
	say "k$uptime PHY training enabled, MAC held (BMCR $(hex "$bmcr"), ANAR $(hex "$adv"), 1000CTL $(hex "$gig"), EEE $(hex "$eee"))"
}

# keep run's output $1 and log its verdict, exit code $2
record() {
	out=$1 rc=$2
	if [ "$rc" -ne 2 ]; then
		mkdir -p "$(dirname "$RESULT_FILE")"
		{ date -u '+%Y-%m-%dT%H:%M:%SZ'; echo "$out"; } > "$RESULT_FILE.tmp" && mv "$RESULT_FILE.tmp" "$RESULT_FILE"
	fi
	if [ "$rc" -eq 1 ]; then
		echo "$out" | grep -E ': FAIL$|RESULT' | while read -r l; do
			logger -t avb-link -p daemon.err "$l" 2>/dev/null
			{ echo "<3>$l" >> "$KMSG"; } 2>/dev/null
		done
	elif [ "$rc" -eq 3 ]; then
		logger -t avb-link -p daemon.warning "$(echo "$out" | grep RESULT)" 2>/dev/null
	elif [ "$rc" -eq 0 ]; then
		logger -t avb-link -p daemon.info "RESULT: PASS (no flow control, no EEE on $IF)" 2>/dev/null
	fi
}

check() {
	out=$(run); rc=$?
	echo "$out"
	record "$out" "$rc"
	return "$rc"
}

# the port is open, and (given an open ID) still by the open $1
open_is() {
	port_open || return 1
	[ -n "$1" ] || return 0
	IFS= read -r now < "$SYS/class/net/$IF/avb_open_id" 2>/dev/null && [ "$now" = "$1" ]
}

# One check a second: MMD 3.1's LPI bits clear when read, so the check that
# reads them is the one that decides. PENDING is kept quiet; the first other
# verdict is kept and logged.
verify_pending() {
	PHY_WAIT_S=0 # polled here, once a second
	i=0
	while [ "$i" -lt "$VERIFY_S" ]; do
		if ! open_is "$1"; then
			logger -t avb-link -p daemon.info "$IF closed or opened again since: its open's link policy check ends" 2>/dev/null
			return 0
		fi
		out=$(run); rc=$?
		if [ "$rc" -ne 3 ]; then
			record "$out" "$rc"
			case "$rc" in
			0) return 0 ;;
			# shellcheck disable=SC2086 # a command and its argument
			1) $REFUSE ${1:+"$1"}; return 1 ;;
			*) return "$rc" ;;
			esac
		fi
		sleep 1
		i=$((i + 1))
	done
	l="RESULT: PENDING for $VERIFY_S s: the link policy of $IF is set but not shown (its PHY never read)"
	logger -t avb-link -p daemon.err "$l" 2>/dev/null
	{ echo "<3>avb-link: $l" >> "$KMSG"; } 2>/dev/null
	return 3
}

case "${1:-status}" in
train) train ;;
check) check; exit $? ;;
status)
	run
	exit $?
	;;
verify-pending) verify_pending "${2:-}"; exit $? ;;
*)
	echo "usage: $0 [train|check|status|verify-pending [OPEN_ID]]" >&2
	exit 2
	;;
esac
