#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Adapt a staged copy of a BSP root file system to QEMU's virt machine.
# Usage: guest-profile.sh ROOT ETH_MAC USB_MAC
# ROOT is the staged copy stage-root.sh made; the image itself is only read.
# ETH_MAC and USB_MAC are the MACs launch gives the two virtio NICs.
# Every change is listed in ROOT/etc/virtual-test/profile.txt, which the guest
# prints when it is ready. Refuses an image without the BSP's BusyBox init, and
# refuses an AVB service script whose text no longer matches what it adapts.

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
note "network: loopback only; eth0 and usb0 up with no address"

if grep -q '^/dev/mmc' "$root/etc/fstab" 2>/dev/null; then
	grep -v '^/dev/mmc' "$root/etc/fstab" > "$root/etc/fstab.vt"
	mv "$root/etc/fstab.vt" "$root/etc/fstab"
	note "fstab: SD card partitions removed; their mount points stay on the volatile root"
fi

skip_service S04watchdog "QEMU virt has no board watchdog"
skip_service S05growrootfs "the root is a QEMU snapshot drive, not an SD card to grow"
skip_service S41ptp0prio "virtio has no PHC timestamp worker"
skip_service S99bootgood "there is no RAUC slot to mark good"

# The AVB services (images that carry /etc/avb/avb.env) need three changes,
# because virtio has neither the CPSW's queues and shaper nor a PHC, and QEMU
# has no USB gadget. Each one checks the exact text it replaces.
avb=$root/etc/avb/avb.env
[ -f "$avb" ] || exit 0

cat >> "$avb" <<'EOF'

# tests/virtual/guest-profile.sh: the virtio NIC has one queue pair, so the
# media daemon uses packet sockets instead of AF_XDP on queues 1 and 2.
AVB_XSK=
EOF
note "avb.env: AVB_XSK empty (packet sockets on the single-queue virtio NIC)"

shaper=$root/usr/sbin/avb-shaper.sh
if [ -e "$shaper" ]; then
	cat > "$shaper" <<'EOF'
#!/bin/sh
# Virtual stand-in for the board's avb-shaper.sh, from tests/virtual/guest-profile.sh.
# Usage: avb-shaper.sh {start|stop|status}
# virtio has no mqprio or cbs offload, so only the AVB VLAN is made.
[ ! -r /etc/avb/avb.env ] || . /etc/avb/avb.env
IF=${AVB_INTERFACE:-eth0}
VID=${AVB_VLAN_ID:-2}
case "$1" in
start)
	ip link set "$IF" up
	[ -d "/sys/class/net/$IF.$VID" ] ||
		ip link add link "$IF" name "$IF.$VID" type vlan id "$VID"
	ip link set "$IF.$VID" up
	;;
stop) ip link del "$IF.$VID" 2>/dev/null || true ;;
status) echo "virtual: VLAN $VID on $IF, no hardware shaper" ;;
*) echo "usage: $0 {start|stop|status}" >&2; exit 1 ;;
esac
EOF
	chmod 755 "$shaper"
	note "avb-shaper.sh: VLAN only (virtio has no mqprio or cbs offload)"
fi

gptp=$root/usr/sbin/avb-gptp.sh
if [ -e "$gptp" ]; then
	grep -q 'exec /usr/sbin/flexptpd -i \$IF ' "$gptp" ||
		die "avb-gptp.sh no longer starts 'flexptpd -i \$IF': update this profile"
	sed -i 's|exec /usr/sbin/flexptpd -i \$IF |exec /usr/sbin/flexptpd -s -i $IF |' "$gptp"
	note "avb-gptp.sh: flexptpd -s (software timestamps; virtio has no PHC)"
fi

bridge=$root/usr/sbin/milan-bridge.sh
if [ -e "$bridge" ]; then
	# The media daemon's three gadget ALSA devices (-D, -E, -C "hw:CARD=$CARD...")
	# become -S 0, its simulated USB host at 0 ppm from gPTP.
	tab=$(printf '\t')
	[ "$(grep -c "^$tab$tab-[DEC] \"hw:CARD=\\\$CARD" "$bridge")" = 3 ] ||
		die "milan-bridge.sh no longer passes the three gadget ALSA devices: update this profile"
	awk '
		/^\t\t-[DEC] "hw:CARD=\$CARD/ { if (!done) print "\t\t-S 0 \\"; done = 1; next }
		{ print }
	' "$bridge" > "$bridge.vt"
	mv "$bridge.vt" "$bridge"
	chmod 755 "$bridge"
	note "milan-bridge.sh: milan-mediad -S 0 (simulated USB host; QEMU has no UDC)"
fi
