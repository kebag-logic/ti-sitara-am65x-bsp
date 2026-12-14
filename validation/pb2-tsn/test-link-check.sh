#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Host test of avb-link.sh check and status, the link policy's boot check (no
# flow control, no EEE; docs/link-policy.md), with ethtool, milan-phyreg and
# logger faked and a sysfs tree of its own. Each case gives the PHY's
# registers and ethtool's answers as a board would, and wants the verdict, the
# exit code and the item that fails:
#
#   - the policy held: PASS, exit 0, the verdict kept, nothing in the kernel log;
#   - the 7i board as read 12-03 06:40 (pause autonegotiated): FAIL;
#   - PAUSE or ASYM_PAUSE advertised (register 4, ethtool's line): FAIL;
#   - EEE advertised in MMD 7.60, the partner's 7.61 too: FAIL, EEE negotiated;
#   - Low Power Idle seen in MMD 3.1 (latched or now): FAIL, EEE active;
#   - ethtool --show-eee enabled: FAIL;
#   - a PAUSE frame counted either way: FAIL;
#   - no PHY attached yet (SIOCGMIIPHY: EINVAL, EOPNOTSUPP; the SK at boot,
#     12-14), the port open and no link: read again for AVB_LINK_PHY_WAIT_S,
#     then PENDING, exit 3, kept, a warning in syslog alone (none in the
#     kernel log, which the qual reads), no error;
#   - that wait once per boot: a second check, or a check after train, goes
#     on at once;
#   - the same with the port closed: PENDING at once, said so, no wait;
#   - the PHY attached after a few reads: PASS;
#   - no PHY attached and a violation elsewhere (PAUSE frames): FAIL;
#   - any other milan-phyreg failure (none installed, SIOCGMIIPHY refused
#     otherwise, a register read failing): FAIL, as before, on the
#     PocketBeagle 2 too, and train refuses;
#   - one register read and another not: FAIL;
#   - the link down: the partner's registers not read, the rest graded;
#   - no interface: exit 2, nothing kept;
#   - a FAIL goes to syslog (daemon.err) and the kernel log; status keeps and
#     logs nothing;
#   - train with no PHY attached: no training check, exit 0;
#   - verify-pending OPEN_ID: PASS once the PHY reads, kept; a violation once
#     it reads: the port refused (AVB_LINK_REFUSE OPEN_ID); MMD 3.1's latched
#     LPI bits read by the check that decides, so LPI seen once is a FAIL;
#     never attached: exit 3 after AVB_LINK_VERIFY_S, an error logged; the
#     port closed, or opened again under another ID: its check ends, exit 0,
#     nothing read or refused.
#
# usage: test-link-check.sh [path to avb-link.sh]
# Exit 0 = pass, 1 = fail.

set -u

HERE=$(cd "$(dirname "$0")" && pwd)
CHECK=${1:-$HERE/../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-link.sh}
T=$(mktemp -d) && [ -n "$T" ] && [ -d "$T" ] || { echo "$0: no temporary directory (mktemp): not run" >&2; exit 1; }
trap 'rm -rf "$T"' EXIT INT TERM
mkdir -p "$T/bin" "$T/state"

cat > "$T/bin/ethtool" <<'FAKE'
#!/bin/sh
S=$FAKE_STATE
case "$1" in
-r)
	echo restart >> "$FAKE_LOG"
	[ ! -e "$S/restart-fail" ] || exit 1
	[ ! -e "$S/restart-stuck" ] || exit 0
	sed -i 's/^0 .*/0 0x1000/' "$S/regs"
	;;
-a)
	set -- $(cat "$S/pause")
	printf 'Pause parameters for %s:\nAutonegotiate:\t%s\nRX:\t\t%s\nTX:\t\t%s\n' eth0 "$1" "$2" "$3"
	[ "$1" = on ] && printf 'RX negotiated: off\nTX negotiated: off\n'
	;;
--show-eee) cat "$S/eee"; [ -e "$S/eee-rc" ] && exit "$(cat "$S/eee-rc")" ;;
-S) echo "NIC statistics:"; sed 's/^/     /' "$S/stats" ;;
-*) ;;
*)
	printf 'Settings for %s:\n\tAdvertised link modes:  100baseT/Full \n\t                        1000baseT/Full \n' "$1"
	printf '\tAuto-negotiation: %s\n' "${TEST_AUTONEG:-on}"
	printf '\tAdvertised pause frame use: %s\n\tSpeed: 1000Mb/s\n' "$(cat "$S/padv")"
	;;
esac
FAKE
cat > "$T/bin/milan-phyreg" <<'FAKE'
#!/bin/sh
echo "milan-phyreg $*" >> "$FAKE_LOG"
# phyreg-fail: fails with the error in it, by default no PHY attached
if [ -e "$FAKE_STATE/phyreg-fail" ]; then
	msg=$(cat "$FAKE_STATE/phyreg-fail")
	echo "milan-phyreg: $1${msg:-: SIOCGMIIPHY: Invalid argument (no PHY, or the interface is down)}" >&2
	exit 1
fi
n=$(cat "$FAKE_STATE/phyreg-fail-n" 2>/dev/null)
if [ "${n:-0}" -gt 0 ]; then
	echo $((n - 1)) > "$FAKE_STATE/phyreg-fail-n"
	echo "milan-phyreg: $1: SIOCGMIIPHY: Invalid argument (no PHY, or the interface is down)" >&2
	exit 1
fi
i=$1; shift
for r in "$@"; do
	awk -v r="$r" '$1 == r' "$FAKE_STATE/regs"
	# MMD 3.1's LPI received bits (11, 10) clear when read
	if [ "$r" = 3.1 ]; then
		v=$(awk '$1 == "3.1" { print $2 }' "$FAKE_STATE/regs")
		sed -i "s/^3\.1 .*/3.1 $(printf '0x%04x' $((v & ~0x0c00)))/" "$FAKE_STATE/regs"
	fi
done
FAKE
printf '#!/bin/sh\necho "logger $*" >> "$FAKE_LOG"\n' > "$T/bin/logger"
# the waits return at once, counted
printf '#!/bin/sh\necho "usleep $*" >> "$FAKE_LOG"\n' > "$T/bin/usleep"
printf '#!/bin/sh\necho "sleep $*" >> "$FAKE_LOG"\n' > "$T/bin/sleep"
printf '#!/bin/sh\necho "refused $*" >> "$FAKE_LOG"\n' > "$T/bin/refuse"
chmod +x "$T/bin/"*

NOT_SUPPORTED='netlink error: Operation not supported'
OK_STATS='p0_rx_pause_frames: 7
rx_pause_frames: 0
tx_pause_frames: 0
rx_crc_errors: 0'

rc=0
# set the board: <pause "an rx tx"> <pause advertised> <reg 4> <7.60> <reg 5> <7.61> <show-eee text> <stats> <carrier>
# (MMD 3.1, the PCS status: PCS=..., default 0x0040 as the board read it 12-03 06:50: no LPI)
board() {
	rm -rf "$T/state" "$T/sys" "$T/run"; mkdir -p "$T/state" "$T/sys/class/net/eth0"
	: > "$T/log"; : > "$T/kmsg"
	echo "$1" > "$T/state/pause"; echo "$2" > "$T/state/padv"
	printf '4 %s\n7.60 %s\n3.1 %s\n5 %s\n7.61 %s\n' "$3" "$4" "${PCS:-0x0040}" "$5" "$6" > "$T/state/regs"
	printf '%s\n' "$7" > "$T/state/eee"; printf '%s\n' "$8" > "$T/state/stats"
	echo "$9" > "$T/sys/class/net/eth0/carrier"; echo 1000 > "$T/sys/class/net/eth0/speed"
	# IFF_UP set: the port open, its PHY attached
	echo "${FLAGS:-0x1003}" > "$T/sys/class/net/eth0/flags"
	echo 7 > "$T/sys/class/net/eth0/avb_open_id"
	echo full > "$T/sys/class/net/eth0/duplex"
}
go() { # <check|status|train|verify-pending> [argument]; IFACE the interface (eth0)
	env PATH="$T/bin:$PATH" FAKE_STATE="$T/state" FAKE_LOG="$T/log" AVB_ENV=/nonexistent AVB_SYSFS="$T/sys" \
		AVB_RUN_DIR="$T/run" AVB_KMSG="$T/kmsg" AVB_INTERFACE="${IFACE:-eth0}" AVB_LINK_REFUSE="$T/bin/refuse" \
		sh "$CHECK" "$@" > "$T/out" 2>&1
}
# <name> <want exit> <want: a line of the output, fixed string> [<another>...]
want() {
	name=$1 w=$2; shift 2
	miss=""
	for l in "$@"; do grep -qF -- "$l" "$T/out" || miss="$miss [$l]"; done
	if [ "$r" -eq "$w" ] && [ -z "$miss" ]; then
		echo "PASS $name: exit $r, $(grep RESULT "$T/out" | sed 's/^avb-link: //')"
	else
		echo "FAIL $name: exit $r (want $w); missing:${miss:- none}"; sed 's/^/    /' "$T/out"; rc=1
	fi
}
also() { # <name> <condition as a shell command>
	if sh -c "$2"; then echo "PASS $1"; else echo "FAIL $1"; sed 's/^/    /' "$T/log" "$T/kmsg"; rc=1; fi
}

GOOD_LP="0xcde1"
board "off off off" No 0x0101 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 1
go check; r=$?
want "the policy held" 0 "pause settings: autonegotiate off, rx off, tx off: PASS" \
	"PHY register 4: 0x0101: neither PAUSE nor ASYM_PAUSE advertised: PASS" "PHY MMD 7.60: 0x0000: no EEE advertised: PASS" \
	"PHY MMD 3.1: 0x0040: no Low Power Idle sent or received: PASS" \
	"the partner's MMD 7.61: 0x0006: its EEE 100BASE-TX 1 1000BASE-T 1: INFO" \
	"PAUSE frames: rx_pause_frames=0 tx_pause_frames=0: PASS" "RESULT: PASS"
also "the policy held: verdict kept, no kernel log line, syslog info" \
	"grep -q 'RESULT: PASS' '$T/run/link-check' && [ ! -s '$T/kmsg' ] && grep -q 'daemon.info' '$T/log' && ! grep -q 'daemon.err' '$T/log'"
also "the registers read: 4, 7.60 and 3.1, and the partner's 5 and 7.61 with the link up" \
	"grep -qx 'milan-phyreg eth0 4 7.60 3.1 5 7.61' '$T/log'"

board "on off off" No 0x0101 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 1
go check; r=$?
want "the 7i board of 12-03 06:40: pause autonegotiated" 1 \
	"pause settings: autonegotiate rx tx = on off off, want off off off (avb-shaper.sh start): FAIL" "RESULT: FAIL (1)"
also "a FAIL: each failed item in syslog (daemon.err) and the kernel log, the verdict kept" \
	"grep -q 'logger -t avb-link -p daemon.err avb-link: pause settings' '$T/log' && grep -q '^<3>avb-link: pause settings' '$T/kmsg' && grep -q '^<3>avb-link: RESULT: FAIL' '$T/kmsg' && grep -q 'RESULT: FAIL' '$T/run/link-check'"

board "on on on" "Symmetric Receive-only" 0x0d01 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 1
go check; r=$?
want "PAUSE and ASYM_PAUSE advertised, flow control on" 1 "pause advertised (ethtool): Symmetric Receive-only, want No: FAIL" \
	"PHY register 4: 0x0d01: PAUSE 1 ASYM_PAUSE 1 advertised: FAIL" "RESULT: FAIL (3)"

board "off off off" No 0x0501 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 1
go check; r=$?
want "PAUSE in register 4 though ethtool says No" 1 "PHY register 4: 0x0501: PAUSE 1 ASYM_PAUSE 0 advertised: FAIL" \
	"RESULT: FAIL (1)"

board "off off off" No 0x0101 0x0006 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 1
go check; r=$?
want "EEE advertised (a driver without phy_disable_eee), the partner's too" 1 \
	"PHY MMD 7.60: 0x0006: EEE advertised (bit 1 100BASE-TX 1, bit 2 1000BASE-T 1): FAIL" \
	"EEE: both ends advertise 0x0006: EEE negotiated: FAIL" "RESULT: FAIL (2)"

board "off off off" No 0x0101 0x0004 "$GOOD_LP" 0x0000 "$NOT_SUPPORTED" "$OK_STATS" 1
go check; r=$?
want "EEE advertised, not the partner" 1 "PHY MMD 7.60: 0x0004: EEE advertised (bit 1 100BASE-TX 0, bit 2 1000BASE-T 1): FAIL" \
	"RESULT: FAIL (1)"

board "off off off" No bad 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 0
go check; r=$?
want "malformed local register without a partner" 1 "PHY register 4: unreadable" "RESULT: FAIL"

PCS=0x0c40 board "off off off" No 0x0101 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 1
go check; r=$?
want "LPI received both ways since the last read (EEE was active)" 1 \
	"PHY MMD 3.1: 0x0c40: Low Power Idle on the line (received Tx 1 Rx 1, now Tx 0 Rx 0): EEE active: FAIL" "RESULT: FAIL (1)"

PCS=0x0140 board "off off off" No 0x0101 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 1
go check; r=$?
want "Rx LPI indicated now" 1 "PHY MMD 3.1: 0x0140: Low Power Idle on the line (received Tx 0 Rx 0, now Tx 0 Rx 1): EEE active: FAIL"

board "off off off" No 0x0101 0x0000 "$GOOD_LP" 0x0006 "EEE settings for eth0:
	EEE status: enabled - active
	Tx LPI: 17 (us)" "$OK_STATS" 1
go check; r=$?
want "ethtool --show-eee enabled - active" 1 "ethtool --show-eee: 	EEE status: enabled - active: FAIL" "RESULT: FAIL (1)"

board "off off off" No 0x0101 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "p0_rx_pause_frames: 0
rx_pause_frames: 0
tx_pause_frames: 3" 1
go check; r=$?
want "the bridge sent PAUSE frames" 1 "PAUSE frames: rx_pause_frames=0 tx_pause_frames=3 (tx_: the bridge sent them; rx_: the partner did): FAIL"

board "off off off" No 0x0101 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "rx_pause_frames: 2
tx_pause_frames: 0" 1
go check; r=$?
want "the partner sent PAUSE frames" 1 "PAUSE frames: rx_pause_frames=2 tx_pause_frames=0"

board "off off off" No 0x0101 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "rx_crc_errors: 0" 1
go check; r=$?
want "no pause counter to read" 1 "PAUSE frames: no pause counter in ethtool -S eth0: FAIL"

board "off off off" No 0x0101 0x0000 "$GOOD_LP" 0x0006 "netlink error: Input/output error" "rx_pause_frames: 0" 0
go check; r=$?
want "unknown EEE state and missing port counter" 1 "ethtool --show-eee: unreadable" "incomplete port counters" "RESULT: FAIL (2)"

# The SK at boot, 12-14: no PHY attached, no link, nothing else wrong.
board "off off off" No 0x0101 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 0
touch "$T/state/phyreg-fail"
AVB_LINK_PHY_WAIT_S=1 go check; r=$?
want "no PHY attached, the port open, no link: PENDING" 3 "link: down: the partner's registers are not read: INFO" \
	"PHY registers 4, 7.60, 3.1: no PHY attached yet: PENDING" \
	"RESULT: PENDING: no PHY attached to eth0 yet (milan-phyreg: eth0: SIOCGMIIPHY: Invalid argument (no PHY, or the interface is down))"
also "PENDING: read again for 1 s (5 waits of 0.2 s, 6 reads)" \
	"[ \$(grep -c '^usleep 200000' '$T/log') = 5 ] && [ \$(grep -c '^milan-phyreg' '$T/log') = 6 ]"
also "PENDING: kept, a warning in syslog, nothing in the kernel log, no error" \
	"grep -q 'RESULT: PENDING' '$T/run/link-check' && grep -q 'daemon.warning avb-link: RESULT: PENDING' '$T/log' && [ ! -s '$T/kmsg' ] && ! grep -q 'daemon.err' '$T/log'"
# the wait spent, the next check of this boot goes on at once
: > "$T/log"
AVB_LINK_PHY_WAIT_S=1 go check; r=$?
want "no PHY attached, checked again in the same boot: PENDING" 3 "RESULT: PENDING: no PHY attached to eth0 yet"
also "the wait once per boot: no wait the second time, one read" \
	"! grep -q '^usleep' '$T/log' && [ \$(grep -c '^milan-phyreg' '$T/log') = 1 ]"
# S05: train, then check, one wait between them
board "off off off" No 0x0101 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 0
echo 'held 0' > "$T/sys/class/net/eth0/avb_policy"
touch "$T/state/phyreg-fail"
AVB_LINK_PHY_WAIT_S=1 go train; r=$?
want "train, no PHY attached: no training check" 0 "no PHY attached yet"
AVB_LINK_PHY_WAIT_S=1 go check; r=$?
want "check after train: PENDING" 3 "RESULT: PENDING"
also "train then check: one wait of 1 s in all (5 waits)" "[ \$(grep -c '^usleep 200000' '$T/log') = 5 ]"
rm -f "$T/sys/class/net/eth0/avb_policy"

board "off off off" No 0x0101 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 0
echo ': SIOCGMIIPHY: Operation not supported (no PHY, or the interface is down)' > "$T/state/phyreg-fail"
AVB_LINK_PHY_WAIT_S=0 go check; r=$?
want "SIOCGMIIPHY EOPNOTSUPP, the port open: no PHY attached: PENDING" 3 "RESULT: PENDING: no PHY attached to eth0 yet"

# anything else milan-phyreg fails with is a FAIL: the PocketBeagle 2 fails closed
for err in ': SIOCGMIIPHY: Operation not permitted (no PHY, or the interface is down)' ' 4: Input/output error' \
	' 3.1: the MMD access was disturbed on every try'; do
	board "off off off" No 0x0101 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 0
	echo "$err" > "$T/state/phyreg-fail"
	AVB_LINK_PHY_WAIT_S=1 go check; r=$?
	want "milan-phyreg fails otherwise (${err# }): FAIL, no wait" 1 "PHY register 4: unreadable (milan-phyreg: eth0$err)" "RESULT: FAIL (3)"
	also "milan-phyreg fails otherwise (${err# }): no wait, an error in the kernel log" "! grep -q '^usleep' '$T/log' && grep -q '^<3>avb-link: RESULT: FAIL' '$T/kmsg'"
done
board "off off off" No 0x0101 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 0
env PATH="$T/bin:$PATH" FAKE_STATE="$T/state" FAKE_LOG="$T/log" AVB_ENV=/nonexistent AVB_SYSFS="$T/sys" \
	AVB_RUN_DIR="$T/run" AVB_KMSG="$T/kmsg" AVB_PHYREG="$T/none/milan-phyreg" sh "$CHECK" check > "$T/out" 2>&1; r=$?
want "no milan-phyreg installed: FAIL" 1 "PHY register 4: unreadable" "RESULT: FAIL (3)"

FLAGS=0x1002 board "off off off" No 0x0101 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 0
echo 9 > "$T/state/phyreg-fail-n"
go check; r=$?
want "the port closed: PENDING at once" 3 "link: eth0 is down (closed): its PHY is not attached and cannot be read: INFO" \
	"RESULT: PENDING: no PHY attached to eth0 yet (milan-phyreg: eth0: SIOCGMIIPHY: Invalid argument (no PHY, or the interface is down)); the rest passed"
also "the port closed: one read, no wait" "[ \$(grep -c '^milan-phyreg' '$T/log') = 1 ] && ! grep -q '^usleep' '$T/log'"

board "off off off" No 0x0101 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 0
echo 2 > "$T/state/phyreg-fail-n"
go check; r=$?
want "the PHY readable at the third read: PASS" 0 "PHY register 4: 0x0101: neither PAUSE nor ASYM_PAUSE advertised: PASS" "RESULT: PASS"
also "readable at the third read: two waits" "[ \$(grep -c '^usleep 200000' '$T/log') = 2 ]"

board "off off off" No 0x0101 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "rx_pause_frames: 0
tx_pause_frames: 3" 0
touch "$T/state/phyreg-fail"
AVB_LINK_PHY_WAIT_S=0 go check; r=$?
want "no PHY attached and PAUSE frames sent: FAIL" 1 "PHY registers 4, 7.60, 3.1: no PHY attached yet: PENDING" \
	"PAUSE frames: rx_pause_frames=0 tx_pause_frames=3" "RESULT: FAIL (1)"

board "off off off" No 0x0101 bad "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 0
go check; r=$?
want "register 4 read, MMD 7.60 not: FAIL" 1 "PHY MMD 7.60: unreadable" "RESULT: FAIL (1)"

board "off off off" No 0x0101 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 0
go check; r=$?
want "the link down: graded without the partner" 0 "link: down: the partner's registers are not read: INFO" "RESULT: PASS"
also "the link down: only 4, 7.60 and 3.1 read" "grep -qx 'milan-phyreg eth0 4 7.60 3.1' '$T/log'"

board "off off off" No 0x0101 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 1
IFACE=eth9 go check; r=$?
want "no such interface" 2 "no eth9 (not the ethcap label?): nothing to check"
also "no such interface: nothing kept or logged" "[ ! -e '$T/run/link-check' ] && ! grep -q logger '$T/log'"

board "on off off" No 0x0101 0x0006 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 1
go status; r=$?
want "status: the same lines and verdict" 1 "pause settings: autonegotiate rx tx = on off off" "RESULT: FAIL (3)"
also "status: nothing kept or logged" "[ ! -e '$T/run/link-check' ] && ! grep -q logger '$T/log' && [ ! -s '$T/kmsg' ]"

# Training depends only on the local port and its actual MDIO registers.
training_regs() {
	printf '0 %s\n4 %s\n9 %s\n7.60 %s\n' "$@" > "$T/state/regs"
}
board "off off off" No 0x0101 0 "$GOOD_LP" 0 "$NOT_SUPPORTED" "$OK_STATS" 0
echo 'held 0' > "$T/sys/class/net/eth0/avb_policy"
training_regs 0x1140 0x0101 0x1a00 0x0000
go train; r=$?
want "AN already enabled on the held port" 0 "PHY training enabled, MAC held"
also "active training preserved" "! grep -qx restart '$T/log'"
TEST_AUTONEG=off go train; r=$?
want "require AN for the production profile" 1 "requires PHY autonegotiation"
AVB_LINK_ADVERTISE=phy TEST_AUTONEG=off go train; r=$?
want "preserve a forced-speed owner profile" 0 "retaining configured forced-speed profile"
for bmcr in 0x0000 0x1400; do
	training_regs "$bmcr" 0x0101 0x0200 0x0000
	go train; r=$?
	want "arm AN from BMCR $bmcr" 0 "BMCR 0x1000"
done
[ "$(grep -cx restart "$T/log")" = 2 ] || rc=1
for regs in "0x1800 0x0101 0x0200 0x0000" "0x1000 0x0501 0x0200 0x0000" \
	"0x1000 0x0101 0x0000 0x0000" "0x1000 0x0101 0x0200 0x0006" \
	"0x1000 0x01e1 0x0200 0x0000" "0x1000 0x0101 missing 0x0000"; do
	training_regs $regs
	go train; r=$?
	want "refuse local registers $regs" 1
done
training_regs 0x0400 0x0101 0x0200 0x0000
touch "$T/state/restart-fail"
go train; r=$?
want "MDIO restart refused" 1
rm "$T/state/restart-fail"
touch "$T/state/restart-stuck"
go train; r=$?
want "MDIO restart ignored" 1 "PHY did not enable AN"
echo 'armed 0x7f8000' > "$T/sys/class/net/eth0/avb_policy"
go train; r=$?
want "refuse training on an admitted MAC" 1 "requires a held MAC"
echo 'held 0' > "$T/sys/class/net/eth0/avb_policy"
rm -f "$T/state/restart-stuck"
touch "$T/state/phyreg-fail"; : > "$T/log"
AVB_LINK_PHY_WAIT_S=0 go train; r=$?
want "no PHY attached: no training check, the boot goes on" 0 "no PHY attached yet (milan-phyreg: eth0: SIOCGMIIPHY: Invalid argument"
also "no PHY attached: no AN restart" "! grep -qx restart '$T/log'"
echo ' 4: Input/output error' > "$T/state/phyreg-fail"
AVB_LINK_PHY_WAIT_S=0 go train; r=$?
want "a register read failing: training refused" 1 "invalid local training registers"

# verify-pending: one check a second for its open, the verdict once the PHY reads
board "off off off" No 0x0101 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 0
echo 2 > "$T/state/phyreg-fail-n"
AVB_LINK_VERIFY_S=10 go verify-pending 7; r=$?
want "verify-pending: the PHY reads at the third second: PASS" 0
also "verify-pending PASS: kept, two waits, nothing refused, three reads" \
	"grep -q 'RESULT: PASS' '$T/run/link-check' && [ \$(grep -c '^sleep 1' '$T/log') = 2 ] && ! grep -q '^refused' '$T/log' && [ \$(grep -c '^milan-phyreg' '$T/log') = 3 ]"

board "off off off" No 0x0101 0x0004 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 0
echo 1 > "$T/state/phyreg-fail-n"
AVB_LINK_VERIFY_S=10 go verify-pending 7; r=$?
want "verify-pending: EEE advertised once the PHY reads: refused" 1
also "verify-pending FAIL: its open refused, the verdict kept and logged as an error" \
	"grep -q '^refused 7\$' '$T/log' && grep -q 'RESULT: FAIL' '$T/run/link-check' && grep -q '^<3>avb-link: PHY MMD 7.60' '$T/kmsg'"

# LPI received while the PHY was not attached: latched in MMD 3.1 until read
PCS=0x0c40 board "off off off" No 0x0101 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 0
echo 1 > "$T/state/phyreg-fail-n"
AVB_LINK_VERIFY_S=10 go verify-pending 7; r=$?
want "verify-pending: LPI latched in MMD 3.1, read once by the check that decides: FAIL" 1
# two calls: the first finds no PHY, the second reads MMD 3.1 and decides
also "verify-pending, LPI latched: MMD 3.1 read once after the PHY attached, refused" \
	"[ \$(grep -c '^milan-phyreg eth0 .*3\.1' '$T/log') = 2 ] && grep -q '^refused 7\$' '$T/log' && grep -q 'PHY MMD 3.1: 0x0c40: Low Power Idle' '$T/run/link-check'"

board "off off off" No 0x0101 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 0
touch "$T/state/phyreg-fail"
AVB_LINK_VERIFY_S=3 go verify-pending 7; r=$?
want "verify-pending: no PHY attached ever: exit 3 after 3 s" 3
also "verify-pending never attached: an error logged, nothing refused, no PENDING flood" \
	"[ \$(grep -c '^sleep 1' '$T/log') = 3 ] && grep -q '^<3>avb-link: RESULT: PENDING for 3 s' '$T/kmsg' && ! grep -q '^refused' '$T/log' && ! grep -q 'daemon.warning' '$T/log'"

FLAGS=0x1002 board "off off off" No 0x0101 0x0000 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 0
AVB_LINK_VERIFY_S=2 go verify-pending 7; r=$?
want "verify-pending: the port closed: its open's check ends, exit 0" 0
also "verify-pending, port closed: nothing read, refused or logged as an error" \
	"! grep -q '^milan-phyreg' '$T/log' && ! grep -q '^refused' '$T/log' && [ ! -s '$T/kmsg' ]"

board "off off off" No 0x0101 0x0004 "$GOOD_LP" 0x0006 "$NOT_SUPPORTED" "$OK_STATS" 0
echo 8 > "$T/sys/class/net/eth0/avb_open_id"
AVB_LINK_VERIFY_S=5 go verify-pending 7; r=$?
want "verify-pending: the port opened again (open 8): open 7's check ends, exit 0" 0
also "verify-pending, another open: nothing read or refused" "! grep -q '^milan-phyreg' '$T/log' && ! grep -q '^refused' '$T/log'"
exit "$rc"
