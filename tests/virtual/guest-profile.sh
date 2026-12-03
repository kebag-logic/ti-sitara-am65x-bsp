#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Adapt a staged copy of a BSP root file system to QEMU's virt machine.
# Usage: guest-profile.sh ROOT ETH_MAC USB_MAC
# ROOT is the staged copy stage-root.sh made; the image itself is only read.
# ETH_MAC and USB_MAC are the MACs launch gives the two virtio NICs.
# Every change is listed in ROOT/etc/virtual-test/profile.txt, which the guest
# prints when it is ready, and in docs/virtual-testing.md (requirement VT-5).
# Refuses, with one line on stderr and exit 1: an image without the BSP's
# BusyBox init; a path it reads or writes below ROOT that is, or passes
# through, a symbolic link, or that is not a regular file (a directory on its
# way: not a directory); an AVB service script whose version (its sha256) is
# not listed in profile-pins.txt; and a malformed pin.
# Needs sha256sum, awk, grep, head, tail and mktemp.

set -eu

root=$1
eth_mac=$2
usb_mac=$3
vt=$root/etc/virtual-test
here=$(cd "$(dirname "$0")" && pwd)
pins=$here/profile-pins.txt
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# printf, not echo: a dash echo would expand a backslash an image or pin holds.
die() { printf '%s\n' "guest-profile: $*" >&2; exit 1; }

# Check a path below ROOT before the profile reads or writes it. A symbolic
# link on the way is refused: the host would resolve it outside ROOT, where the
# guest would not, so the profile would read or write a host file. With no link
# on the way and no "." or ".." in it, the path stays below ROOT. A directory
# on the way must be one, and the path itself a regular file: a FIFO or device
# would block or misdirect a read. A missing path passes; the caller decides.
checked() { # <path below ROOT, without a leading /> [dir]
	case /$1/ in
	*//* | */./* | */../*) die "$1 is not a plain path below ROOT" ;;
	esac
	at=$root
	rest=$1
	while [ -n "$rest" ]; do
		at=$at/${rest%%/*}
		case $rest in */*) rest=${rest#*/} ;; *) rest= ;; esac
		shown=/${at#"$root"/}
		[ ! -L "$at" ] || die "$shown is a symbolic link; the profile reads and writes nothing through one"
		if [ -n "$rest" ] || [ "${2-}" = dir ]; then
			[ ! -e "$at" ] || [ -d "$at" ] || die "$shown is not a directory"
		else
			[ ! -e "$at" ] || [ -f "$at" ] || die "$shown is not a regular file"
		fi
	done
}

# Write standard input to a checked path below ROOT: the one way the profile
# writes there. An existing file is rewritten in place, so it keeps its mode.
put() { # <path below ROOT>
	checked "$1"
	[ -d "$root/${1%/*}" ] || die "/${1%/*} is not a directory"
	cat > "$root/$1"
}

# profile.txt is put, so checked, before the first note, and only appended to after.
note() { printf '%s\n' "$*" >> "$vt/profile.txt"; }

# Replace a script with one that only says why it does not run here.
skip_service() { # <init script> <reason>
	checked "etc/init.d/$1"
	[ -e "$root/etc/init.d/$1" ] || return 0
	put "etc/init.d/$1" <<-EOF
	#!/bin/sh
	# Board-only service, replaced by tests/virtual/guest-profile.sh: $2.
	echo "virtual-test: $1 skipped: $2"
	EOF
	chmod 755 "$root/etc/init.d/$1"
	note "skipped /etc/init.d/$1: $2"
}

checked etc/inittab
[ -f "$root/etc/inittab" ] || die "no /etc/inittab: not a BusyBox init image"
grep -qx '::sysinit:/etc/init.d/rcS' "$root/etc/inittab" ||
	die "/etc/inittab does not run /etc/init.d/rcS: not the BSP's BusyBox init"
checked etc/virtual-test dir
mkdir -p "$vt"
put etc/virtual-test/profile.txt < /dev/null

# The NICs are named before rcS runs, as the board's own ports are named by
# then: the virtio NIC with ETH_MAC becomes eth0 (the Ethernet port), the one
# with USB_MAC becomes usb0 (the USB gadget's network function, which needs a
# UDC QEMU does not have). Both links come up with no address: AVDECC, gPTP
# and the streams are layer 2. usb0 is up as the board's is once a USB host
# binds the function, because the control relay redirects to it only while it
# is up. Kernel messages leave the console first: the host types into it.
put etc/virtual-test/early <<EOF
#!/bin/sh
# Run by inittab before rcS: quiet the console, name the virtio NICs, raise them.
dmesg -n 1
for dev in /sys/class/net/*; do
	case "\$(cat "\$dev/address")" in
	$eth_mac) want=eth0 ;;
	$usb_mac) want=usb0 ;;
	*) continue ;;
	esac
	[ "\${dev##*/}" = "\$want" ] || ip link set "\${dev##*/}" name "\$want"
done
ip link set eth0 up
ip link set usb0 up
EOF
put etc/virtual-test/ready <<'EOF'
#!/bin/sh
# Run by inittab after rcS: list the profile's changes, then tell the host the
# board's services have been started.
cat /etc/virtual-test/profile.txt
echo "VIRTUAL-TEST-READY $(uname -r)"
EOF
chmod 755 "$vt/early" "$vt/ready"
note "console: kernel messages kept off the console (dmesg -n 1), which the host types into"

# The board's serial getty has no UART here; QEMU's PL011 (ttyAMA0) carries a
# root shell instead, which only the host's private console socket reaches.
# The new inittab is built in the private work directory, then put in place.
awk '
	/^tty[^:]*::respawn:/ { print "#virtual-test: " $0; next }
	$0 == "::sysinit:/etc/init.d/rcS" {
		print "::sysinit:/etc/virtual-test/early"
		print
		print "::sysinit:/etc/virtual-test/ready"
		next
	}
	{ print }
	END { print "ttyAMA0::respawn:-/bin/sh" }
' "$root/etc/inittab" > "$work/inittab"
put etc/inittab < "$work/inittab"
note "inittab: board serial getty off, root shell on ttyAMA0, NIC names before rcS"

# No address and no DHCP client: the board's own stanzas would wait for a
# network the host's frame sockets never provide.
put etc/network/interfaces <<'EOF'
auto lo
iface lo inet loopback

# tests/virtual/guest-profile.sh: eth0 and usb0 come up in
# /etc/virtual-test/early, with no address (the smoke set is layer 2).
EOF
note "network: /etc/network/interfaces replaced: loopback only; eth0 and usb0 up with no address"

# awk, not grep -v, which fails on an fstab of SD card lines alone.
checked etc/fstab
if [ -f "$root/etc/fstab" ] && grep -q '^/dev/mmc' "$root/etc/fstab"; then
	awk '!/^\/dev\/mmc/' "$root/etc/fstab" > "$work/fstab"
	put etc/fstab < "$work/fstab"
	note "fstab: SD card partitions removed; their mount points stay on the volatile root"
fi

skip_service S04watchdog "QEMU virt has no board watchdog"
skip_service S05growrootfs "the root is a QEMU snapshot drive, not an SD card to grow"
skip_service S41ptp0prio "virtio has no PHC timestamp worker"
skip_service S99bootgood "there is no RAUC slot to mark good"

# The Milan bridge's AVB services need three changes, because virtio has
# neither the CPSW's queues and shaper nor a PHC, and QEMU has no USB device
# controller. Each replaces the lines of one function, start(), of a service
# script the image carries. The image's scripts are never parsed or run here:
# a version is edited only when profile-pins.txt lists its sha256, with the
# lines its start() spans, and any other version is refused. avb.env is never
# edited, so every setting in it stays as the image has it. An image without
# these scripts (another AVB stack, or none) keeps its services unchanged.

# Replace the start() of SCRIPT, at the lines profile-pins.txt lists for this
# exact version, with the file VIRTUAL. Every other byte is kept, and so is
# the script's mode: put rewrites the file in place.
replace_start() { # <script below ROOT> <virtual start()> <what changes>
	script=$root/$1
	virtual=$2
	name=${script##*/}
	sum=$(sha256sum < "$script")
	sum=${sum%% *}
	pin=$(awk -v name="$name" -v sum="$sum" '$1 == name && $2 == sum { print NF, $3, $4; exit }' "$pins")
	[ -n "$pin" ] ||
		die "$name (sha256 $sum) is not a version tests/virtual/profile-pins.txt lists; read its start() before listing it"
	read -r fields first last <<-EOF
	$pin
	EOF
	# A check of the pin, not a parser, before any change: two line numbers;
	# the first is "start() {" and the second the first line after it that is
	# exactly "}". A start() holding such a line cannot be pinned.
	where="tests/virtual/profile-pins.txt, the line of $name (sha256 $sum)"
	[ "$fields" = 4 ] || die "$where: $fields fields, not 4"
	for number in "$first" "$last"; do
		case $number in
		'' | 0* | *[!0-9]*) die "$where: '$number' is not a line number" ;;
		esac
	done
	end=$(awk -v first="$first" '
		NR == first && $0 != "start() {" { exit }
		NR > first && $0 == "}" { print NR; exit }' "$script")
	[ "$end" = "$last" ] || die "$where: lines $first-$last are not its start()"
	{
		head -n "$((first - 1))" "$script"
		cat "$virtual"
		tail -n "+$((last + 1))" "$script"
	} > "$work/new"
	put "$1" < "$work/new"
	note "$name (sha256 $sum): start(), lines $first-$last, replaced: $3"
}

# Edit one of the three scripts if the image has it, at a checked path.
adapt() { # <script below ROOT> <virtual start()> <what changes>
	checked "$1"
	[ -e "$root/$1" ] || return 0
	replace_start "$@"
}

# 1. avb-shaper.sh: start() keeps the board's vlan_up and its qdisc and class
# A file cleanup, and drops the TX channel, PHY, mqprio and CBS setup, none of
# which virtio has.
cat > "$work/shaper" <<'EOF'
# tests/virtual/guest-profile.sh: virtio has no TX channels, PHY, mqprio or
# cbs to set, so start() makes only the stream VLAN, with vlan_up as on the board.
start() {
	[ -d "/sys/class/net/$IF" ] || die "no $IF"
	vlan_up
	tc qdisc del dev "$IF" root 2>/dev/null || true
	rm -f "$CLASS_A_FILE"
	echo "avb-shaper: virtual: VLAN $VID on $VIF, no hardware shaper"
}
EOF
adapt usr/sbin/avb-shaper.sh "$work/shaper" "the stream VLAN only (virtio has no TX channels, PHY, mqprio or cbs)"

# 2. avb-gptp.sh: the board's start(), with flexptpd taking software
# timestamps (-s), as virtio has no PHC.
cat > "$work/gptp" <<'EOF'
# tests/virtual/guest-profile.sh: flexptpd -s, software timestamps, as virtio
# has no PHC; the rest is the board's start().
start() {
	[ -d "/sys/class/net/$IF" ] || die "no $IF (booted without the ethcap label?)"
	[ -r "$CONF" ] || die "no $CONF"
	mkdir -p "$RUN"
	if running; then
		echo "avb-gptp: flexptpd already running (pid $(cat "$PIDF"))"
		return 0
	fi
	/usr/sbin/avb-cgroup.sh daemons $$ || die "flexptpd would start in a login's cgroup"
	start-stop-daemon -S -b -m -p "$PIDF" -x /bin/sh -- -c \
		"exec /usr/sbin/flexptpd -s -i $IF -c $CONF -P $PRIO -q >> $LOG 2>&1"
	sleep 1
	running || die "flexptpd exited at once (see $LOG)"
	echo "avb-gptp: flexptpd pid $(cat "$PIDF") on $IF, SCHED_FIFO $PRIO"
}
EOF
adapt usr/sbin/avb-gptp.sh "$work/gptp" "flexptpd -s (software timestamps; virtio has no PHC)"

# 3. milan-bridge.sh: the board's start(), with the media daemon given -S 0,
# its simulated USB host at 0 ppm from gPTP, in place of the gadget's three
# ALSA devices, and no -x, so it uses packet sockets on the single-queue
# virtio NIC instead of AF_XDP.
cat > "$work/bridge" <<'EOF'
# tests/virtual/guest-profile.sh: milan-mediad -S 0 in place of the gadget's
# ALSA devices (QEMU has no UDC), and no -x: packet sockets, not AF_XDP. The
# rest is the board's start().
start() {
	if [ -n "$CGROUP_HELPER" ]; then
		"$CGROUP_HELPER" daemons $$ || return 1
	fi
	mkdir -p "$RUN"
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
	daemon milan-mediad \
		-i "$IF" \
		-S 0 \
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
	echo "milan-bridge: milan-mediad pid $pid with a simulated USB host ($USBCH channels each way): talkers" \
	     "($TCH) SCHED_FIFO $MPRIO on CPU $CPU, listeners ($LCH) on CPU $RXCPU, playout on CPU $PLAYCPU"
}
EOF
adapt usr/sbin/milan-bridge.sh "$work/bridge" \
	"milan-mediad -S 0 (simulated USB host; QEMU has no UDC), no -x (packet sockets)"
