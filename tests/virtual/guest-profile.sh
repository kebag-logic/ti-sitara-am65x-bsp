#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Adapt a staged copy of a BSP root file system to QEMU's virt machine.
# Usage: guest-profile.sh ROOT ETH_MAC USB_MAC
# ROOT is the staged copy stage-root.sh made; the image itself is only read.
# ETH_MAC and USB_MAC are the MACs launch gives the two virtio NICs.
# Every change is listed in ROOT/etc/virtual-test/profile.txt, which the guest
# prints when it is ready, and in docs/virtual-testing.md (requirement VT-5).
# Refuses an image without the BSP's BusyBox init, and refuses an AVB service
# script whose text no longer matches what it adapts.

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

# The AVB services (images that carry /etc/avb/avb.env) need four changes,
# because virtio has neither the CPSW's queues and shaper nor a PHC, and QEMU
# has no USB gadget. Each one first checks that the text it replaces is there
# exactly once, as an active line and not a comment, and refuses otherwise.
avb=$root/etc/avb/avb.env
[ -f "$avb" ] || exit 0

# Count of the lines of FILE that equal LINE exactly. Text reaches awk through
# the environment: awk -v would turn a line's backslashes into escapes.
count_line() { # <file> <line>
	want=$2 awk '$0 == ENVIRON["want"] { n++ } END { print n + 0 }' "$1"
}

# 1. avb.env: the media daemon's AF_XDP queues become packet sockets.
[ "$(grep -c '^AVB_XSK=' "$avb")" = 1 ] ||
	die "avb.env does not set AVB_XSK exactly once: update this profile"
awk '/^AVB_XSK=/ {
	print "# tests/virtual/guest-profile.sh: the virtio NIC has one queue pair, so the"
	print "# media daemon uses packet sockets instead of AF_XDP."
	print "AVB_XSK="
	next
} { print }' "$avb" > "$avb.vt"
mv "$avb.vt" "$avb"
note "avb.env: AVB_XSK empty (packet sockets on the single-queue virtio NIC)"

# 2. avb-shaper.sh: start() keeps only the stream VLAN. The board's start()
# below sets the CPSW's TX channels and PHY with ethtool, and its mqprio and
# cbs qdiscs, none of which virtio has. It must be this text exactly, so no
# other duty is dropped with them; the redefinition goes before the dispatch.
board_start() {
	cat <<'EOF'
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
}
shaper=$root/usr/sbin/avb-shaper.sh
if [ -e "$shaper" ]; then
	dispatch='case "${1:-status}" in'
	[ "$(count_line "$shaper" 'start() {')" = 1 ] && [ "$(count_line "$shaper" 'vlan_up() {')" = 1 ] &&
		[ "$(count_line "$shaper" "$dispatch")" = 1 ] ||
		die "avb-shaper.sh does not define start() and vlan_up() once, then dispatch: update this profile"
	[ "$(awk '$0 == "start() {" { on = 1 } on { print } on && $0 == "}" { exit }' "$shaper")" = "$(board_start)" ] ||
		die "avb-shaper.sh's start() is not the one this profile replaces: update this profile"
	dispatch=$dispatch awk '$0 == ENVIRON["dispatch"] {
		print "# tests/virtual/guest-profile.sh: virtio has no TX channels, PHY, mqprio or"
		print "# cbs to set, so start() makes only the stream VLAN, with vlan_up as on the board."
		print "start() {"
		print "\t[ -d \"/sys/class/net/$IF\" ] || die \"no $IF\""
		print "\tvlan_up"
		print "\ttc qdisc del dev \"$IF\" root 2>/dev/null || true"
		print "\trm -f \"$CLASS_A_FILE\""
		print "\techo \"avb-shaper: virtual: VLAN $VID on $VIF, no hardware shaper\""
		print "}"
		print ""
	} { print }' "$shaper" > "$shaper.vt"
	mv "$shaper.vt" "$shaper"
	chmod 755 "$shaper"
	note "avb-shaper.sh: start() makes the stream VLAN only (virtio has no TX channels, PHY, mqprio or cbs)"
fi

# 3. avb-gptp.sh: flexptpd takes software timestamps (-s), as virtio has no PHC.
gptp=$root/usr/sbin/avb-gptp.sh
if [ -e "$gptp" ]; then
	tab=$(printf '\t')
	exec_line="$tab$tab\"exec /usr/sbin/flexptpd -i \$IF -c \$CONF -P \$PRIO -q >> \$LOG 2>&1\""
	[ "$(count_line "$gptp" "$exec_line")" = 1 ] ||
		die "avb-gptp.sh does not start flexptpd with the line this profile adapts: update this profile"
	want=$exec_line awk '$0 == ENVIRON["want"] { sub(/flexptpd -i /, "flexptpd -s -i ") } { print }' \
		"$gptp" > "$gptp.vt"
	mv "$gptp.vt" "$gptp"
	chmod 755 "$gptp"
	note "avb-gptp.sh: flexptpd -s (software timestamps; virtio has no PHC)"
fi

# 4. milan-bridge.sh: the media daemon's three gadget ALSA devices, three
# consecutive lines, become -S 0, its simulated USB host at 0 ppm from gPTP.
bridge=$root/usr/sbin/milan-bridge.sh
if [ -e "$bridge" ]; then
	tab=$(printf '\t')
	alsa_d="$tab$tab-D \"hw:CARD=\$CARD,DEV=0\" \\"
	alsa_e="$tab$tab-E \"hw:CARD=\$CARD,DEV=0\" \\"
	alsa_c="$tab$tab-C \"hw:CARD=\$CARD\" \\"
	export alsa_d alsa_e alsa_c
	blocks=$(awk '
		{ line[NR] = $0 }
		END {
			d = ENVIRON["alsa_d"]; e = ENVIRON["alsa_e"]; c = ENVIRON["alsa_c"]
			for (i = 1; i + 2 <= NR; i++) if (line[i] == d && line[i + 1] == e && line[i + 2] == c) n++
			print n + 0
		}' "$bridge")
	[ "$blocks" = 1 ] && [ "$(grep -c -- '-[DEC] "hw:CARD=' "$bridge")" = 3 ] ||
		die "milan-bridge.sh does not pass the gadget's -D, -E and -C ALSA devices once: update this profile"
	awk '
		{ line[NR] = $0 }
		END {
			d = ENVIRON["alsa_d"]; e = ENVIRON["alsa_e"]; c = ENVIRON["alsa_c"]
			for (i = 1; i <= NR; i++) {
				if (line[i] == d && line[i + 1] == e && line[i + 2] == c) {
					print "\t\t-S 0 \\"
					i += 2
				} else print line[i]
			}
		}' "$bridge" > "$bridge.vt"
	mv "$bridge.vt" "$bridge"
	chmod 755 "$bridge"
	note "milan-bridge.sh: milan-mediad -S 0 (simulated USB host; QEMU has no UDC)"
fi
