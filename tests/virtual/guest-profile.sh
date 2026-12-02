#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Adapt a staged copy of a BSP root file system to QEMU's virt machine.
# Usage: guest-profile.sh ROOT ETH_MAC USB_MAC
# ROOT is the staged copy stage-root.sh made; the image itself is only read.
# ETH_MAC and USB_MAC are the MACs launch gives the two virtio NICs.
# Every change is listed in ROOT/etc/virtual-test/profile.txt, which the guest
# prints when it is ready, and in docs/virtual-testing.md (requirement VT-5).
# Refuses an image without the BSP's BusyBox init, and an AVB service script
# whose start(), as bash parses it, is not the board's one it replaces
# (shell-functions.sh says what it checks). Needs bash on the host.

set -eu

root=$1
eth_mac=$2
usb_mac=$3
vt=$root/etc/virtual-test

die() { echo "guest-profile: $*" >&2; exit 1; }
note() { echo "$*" >> "$vt/profile.txt"; }

# Replace a script with one that only says why it does not run here.
skip_service() { # <init script> <reason>
	[ -e "$root/etc/init.d/$1" ] || return 0
	cat > "$root/etc/init.d/$1" <<-EOF
	#!/bin/sh
	# Board-only service, replaced by tests/virtual/guest-profile.sh: $2.
	echo "virtual-test: $1 skipped: $2"
	EOF
	chmod 755 "$root/etc/init.d/$1"
	note "skipped /etc/init.d/$1: $2"
}

inittab=$root/etc/inittab
[ -f "$inittab" ] || die "no /etc/inittab: not a BusyBox init image"
grep -qx '::sysinit:/etc/init.d/rcS' "$inittab" ||
	die "/etc/inittab does not run /etc/init.d/rcS: not the BSP's BusyBox init"
mkdir -p "$vt"
: > "$vt/profile.txt"

# The NICs are named before rcS runs, as the board's own ports are named by
# then: the virtio NIC with ETH_MAC becomes eth0 (the Ethernet port), the one
# with USB_MAC becomes usb0 (the USB gadget's network function, which needs a
# UDC QEMU does not have). Both links come up with no address: AVDECC, gPTP
# and the streams are layer 2. usb0 is up as the board's is once a USB host
# binds the function, because the control relay redirects to it only while it
# is up. Kernel messages leave the console first: the host types into it.
cat > "$vt/early" <<EOF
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
cat > "$vt/ready" <<'EOF'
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
' "$inittab" > "$inittab.vt"
mv "$inittab.vt" "$inittab"
note "inittab: board serial getty off, root shell on ttyAMA0, NIC names before rcS"

# No address and no DHCP client: the board's own stanzas would wait for a
# network the host's frame sockets never provide.
cat > "$root/etc/network/interfaces" <<'EOF'
auto lo
iface lo inet loopback

# tests/virtual/guest-profile.sh: eth0 and usb0 come up in
# /etc/virtual-test/early, with no address (the smoke set is layer 2).
EOF
note "network: /etc/network/interfaces replaced: loopback only; eth0 and usb0 up with no address"

if grep -q '^/dev/mmc' "$root/etc/fstab" 2>/dev/null; then
	grep -v '^/dev/mmc' "$root/etc/fstab" > "$root/etc/fstab.vt"
	mv "$root/etc/fstab.vt" "$root/etc/fstab"
	note "fstab: SD card partitions removed; their mount points stay on the volatile root"
fi

skip_service S04watchdog "QEMU virt has no board watchdog"
skip_service S05growrootfs "the root is a QEMU snapshot drive, not an SD card to grow"
skip_service S41ptp0prio "virtio has no PHC timestamp worker"
skip_service S99bootgood "there is no RAUC slot to mark good"


# The Milan bridge's AVB services need three changes, because virtio has
# neither the CPSW's queues and shaper nor a PHC, and QEMU has no USB device
# controller. Each replaces one whole function, start(), of a service script
# the image carries, through shell-functions.sh: bash's parser must find the
# board's start() below, unchanged, defined once at the top level and run by
# the script's dispatch, or the profile refuses the image. avb.env is never
# edited, so every setting in it stays as the image has it. An image without
# these scripts (another AVB stack, or none) keeps its services unchanged.
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

replace_start() { # <script> <name of the change> [function the replacement calls...]
	script=$1
	change=$2
	shift 2
	why=$(bash "$here/shell-functions.sh" replace "$script" start \
		"$work/$change.board" "$work/$change.virtual" "$@" 2>&1) || die "$why"
	chmod 755 "$script"
}

# 1. avb-shaper.sh: start() keeps the board's vlan_up and its qdisc and class
# A file cleanup, and drops the TX channel, PHY, mqprio and CBS setup, none of
# which virtio has.
cat > "$work/shaper.board" <<'EOF'
start() {
	[ -d "/sys/class/net/$IF" ] || die "no $IF (booted without the ethcap label?)"
	l=$(layout)
	ntc=${l%%|*}; r=${l#*|}
	map=${r%%|*}; r=${r#*|}
	queues=${r%%|*}; r=${r#*|}
	minr=${r%%|*}; maxr=${r#*|}
	link_prepare "$ntc"
	phy_prepare
	vlan_up
	tc qdisc del dev "$IF" root 2>/dev/null || true
	rm -f "$CLASS_A_FILE"
	if [ "$SHAPER" = cbs ]; then
		if cbs_start "$ntc" "$map" "$queues"; then
			echo "avb-shaper: $IF num_tc $ntc, class A cbs at $(cat "$CLASS_A_FILE")," \
			     "$(class_a_kbps) kbit/s until SRP's idle slope (prio $A_PRIO)," \
			     "class B $B_MBIT Mbit/s, VLAN $VID on $VIF"
			return 0
		fi
		echo "avb-shaper: $IF refused the cbs offload (a kernel without it?): the rate limiter instead" >&2
	fi
	rlimit_start "$ntc" "$map" "$queues" "$minr" "$maxr"
	echo "avb-shaper: $IF num_tc $ntc, class A $(class_a_mbit) Mbit/s rate limit (prio $A_PRIO)," \
	     "class B $B_MBIT Mbit/s, VLAN $VID on $VIF"
}
EOF
cat > "$work/shaper.virtual" <<'EOF'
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
shaper=$root/usr/sbin/avb-shaper.sh
if [ -e "$shaper" ]; then
	replace_start "$shaper" shaper vlan_up die
	note "avb-shaper.sh: start() makes the stream VLAN only (virtio has no TX channels, PHY, mqprio or cbs)"
fi

# 2. avb-gptp.sh: flexptpd takes software timestamps (-s), as virtio has no PHC.
cat > "$work/gptp.board" <<'EOF'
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
		"exec /usr/sbin/flexptpd -i $IF -c $CONF -P $PRIO -q >> $LOG 2>&1"
	sleep 1
	running || die "flexptpd exited at once (see $LOG)"
	echo "avb-gptp: flexptpd pid $(cat "$PIDF") on $IF, SCHED_FIFO $PRIO"
}
EOF
sed 's|exec /usr/sbin/flexptpd -i |exec /usr/sbin/flexptpd -s -i |' "$work/gptp.board" > "$work/gptp.virtual"
gptp=$root/usr/sbin/avb-gptp.sh
if [ -e "$gptp" ]; then
	replace_start "$gptp" gptp
	note "avb-gptp.sh: flexptpd -s (software timestamps; virtio has no PHC)"
fi

# 3. milan-bridge.sh: the media daemon gets -S 0, its simulated USB host at
# 0 ppm from gPTP, in place of the gadget's three ALSA devices, and no -x, so
# it uses packet sockets on the single-queue virtio NIC instead of AF_XDP.
cat > "$work/bridge.board" <<'EOF'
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
EOF
# The board's start() up to its media daemon, then that daemon profiled.
sed '/^\txsk=$/,$d' "$work/bridge.board" > "$work/bridge.virtual"
cat >> "$work/bridge.virtual" <<'EOF'
	# tests/virtual/guest-profile.sh: -S 0 in place of the gadget's ALSA
	# devices (QEMU has no UDC), and no -x: packet sockets, not AF_XDP.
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
bridge=$root/usr/sbin/milan-bridge.sh
if [ -e "$bridge" ]; then
	replace_start "$bridge" bridge
	note "milan-bridge.sh: milan-mediad -S 0 (simulated USB host; QEMU has no UDC), no -x (packet sockets)"
fi
