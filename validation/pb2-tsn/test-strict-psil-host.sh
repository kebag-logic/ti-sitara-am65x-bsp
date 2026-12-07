#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Host test of test-strict-psil.sh with tc, tcpdump, iperf3, ssh, ethtool,
# milan-dp, sleep and avb-shaper.sh faked:
# - arm A flood: the layout checked (bins 3 2 1 0, reset off, levels 4 3 2 0,
#   RX 1); tcpdump's bytecode for UDP port 5202 goes to an egress filter at
#   pref 90 setting skb priority 7 (gPTP's channel 2), port 5203's at pref 91
#   priority 4 (MRP's channel 1), both ending classification ("pass"); three
#   iperf3 UDP clients at 200M with the server's output; both filters removed;
#   the peer's storage checked, then the capture written there
#   (PEER_DIR/A-flood.pcap), its sha256 recorded;
# - arm B base (every bin 0, reset on) and arm L base (levels all 0): no
#   filter, no iperf3, the capture on the peer;
# - the arm asked is not the layout sent (B asked, A's layout; A asked,
#   levels off): exit 1, nothing captured or flooded;
# - avb-shaper.sh verify fails, or the peer's storage is refused (tmpfs):
#   exit 1, nothing captured or flooded;
# - a second run of an arm and phase that captured, an unknown arm: usage
#   error (a run refused before its capture may be run again).
# usage: test-strict-psil-host.sh [path to test-strict-psil.sh]
# Exit 0 = pass, 1 = fail.

set -u
HERE=$(cd "$(dirname "$0")" && pwd)
PSIL=${1:-$HERE/test-strict-psil.sh}
T=$(mktemp -d) && [ -n "$T" ] && [ -d "$T" ] || { echo "$0: no temporary directory (mktemp): not run" >&2; exit 1; }
trap 'rm -rf "$T"' EXIT INT TERM
mkdir -p "$T/bin"
for tool in tc iperf3 milan-dp sleep logread; do
	printf '#!/bin/sh\necho "%s $*" >> "$FAKE_LOG"\n' "$tool" > "$T/bin/$tool"
done
# the peer: its commands run here, on $T/peer, with stat -f and df faked
cat > "$T/bin/ssh" <<'FAKE'
#!/bin/sh
echo "ssh $*" >> "$FAKE_LOG"
shift 3
case "$*" in
*tcpdump*) f=${*#* -w }; f=${f%% *}
	case "$f" in "$FAKE_STATE"/peer/*) ;; *) echo "fake peer: capture to $f, not its disk" >&2; exit 1 ;; esac
	echo pcap > "$f"; echo "0 packets dropped by kernel" >&2; exit 124 ;;
*) PATH="$FAKE_STATE/peerbin:$PATH" exec sh -c "$*" ;;
esac
FAKE
mkdir -p "$T/peerbin"
cat > "$T/peerbin/stat" <<'FAKE'
#!/bin/sh
cat "$FAKE_STATE/fstype"
FAKE
cat > "$T/peerbin/df" <<'FAKE'
#!/bin/sh
echo "Filesystem 1024-blocks Used Available Capacity Mounted on"
echo "/dev/sda1 9999999 1 $(cat "$FAKE_STATE/avail") 1% /"
FAKE
chmod +x "$T/peerbin/"*
echo ext4 > "$T/fstype"
echo 900000 > "$T/avail"
cat > "$T/bin/tcpdump" <<'FAKE'
#!/bin/sh
echo "tcpdump $*" >> "$FAKE_LOG"
printf '3\n40 0 0 12\n6 0 0 262144\n6 0 0 0\n'
FAKE
cat > "$T/bin/ethtool" <<'FAKE'
#!/bin/sh
# the layout the driver reports: $FAKE_STATE/layout, A by default
lay=A; [ -r "$FAKE_STATE/layout" ] && lay=$(cat "$FAKE_STATE/layout")
case "$lay" in A) b="3 2 1 0" r=off l="1 4 3 2 0" ;; B) b="0 0 0 0" r=on l="1 4 3 2 0" ;; L) b="3 2 1 0" r=off l="0 0 0 0 0" ;; esac
case "$1" in
--show-priv-flags) printf 'Private flags for lo:\np0-rx-ptype-rrobin    : off\ntx-dma-strict-bins    : on\ndma-bus-levels        : on\ntx-dma-bins-reset     : %s\n' "$r" ;;
-S) set -- $b; printf '     tx_dma_sched_bins_sent: 1\n     tx0_dma_sched_bin_sent: %s\n     tx1_dma_sched_bin_sent: %s\n     tx2_dma_sched_bin_sent: %s\n     tx3_dma_sched_bin_sent: %s\n' "$@"
	set -- $l; printf '     dma_bus_levels_sent: 1\n     rx_dma_bus_level_sent: %s\n     tx0_dma_bus_level_sent: %s\n     tx1_dma_bus_level_sent: %s\n     tx2_dma_bus_level_sent: %s\n     tx3_dma_bus_level_sent: %s\n' "$@"
	printf '     tx_pri7: 12\n' ;;
esac
FAKE
cat > "$T/bin/avb-shaper.sh" <<'FAKE'
#!/bin/sh
echo "avb-shaper.sh $*" >> "$FAKE_LOG"
[ -e "$FAKE_STATE/not-strict" ] && exit 1
exit 0
FAKE
chmod +x "$T/bin/"*
rc=0
pass() { echo "PASS $*"; }
fail() { echo "FAIL $*"; sed 's/^/    /' "$T/log" "$T/out.txt"; rc=1; }
run() { # <arm> <phase> [layout] -> exit code; the log in $T/log
	: > "$T/log"
	echo "${3:-$1}" > "$T/layout"
	env PATH="$T/bin:$PATH" FAKE_LOG="$T/log" FAKE_STATE="$T" AVB_INTERFACE=lo AVB_ENV=/nonexistent PEER_DIR="$T/peer" \
		sh "$PSIL" peer "$T/out" "$1" "$2" 30 > "$T/out.txt" 2>&1
}
nothing() { ! grep -q '^iperf3\|^tc filter replace\|^ssh .*tcpdump' "$T/log"; }
run A flood
r=$?
f90=$(grep -c '^tc filter replace dev lo egress pref 90 protocol all bpf bytecode 3,40 0 0 12,6 0 0 262144,6 0 0 0 action skbedit priority 7 pass$' "$T/log")
f91=$(grep -c '^tc filter replace dev lo egress pref 91 protocol all bpf bytecode 3,40 0 0 12,6 0 0 262144,6 0 0 0 action skbedit priority 4 pass$' "$T/log")
bpf=$(grep -c '^tcpdump -i lo -ddd udp dst port 520[23]$' "$T/log")
ip=$(grep -c '^iperf3 -c peer -u -b 200M -l 1472 -t 30 -p 520[123] -J --get-server-output$' "$T/log")
del=$(grep -c '^tc filter del dev lo egress pref 9[01]$' "$T/log")
cap=$(grep -c "^ssh -o BatchMode=yes peer timeout 36 tcpdump -Q in -n -j adapter_unsynced --time-stamp-precision=nano -i eth0 -s 256 -w $T/peer/A-flood.pcap 'vlan and ether proto 0x22f0'$" "$T/log")
o=$T/out/A/flood
lay=$(grep -c '^want bins 1 3 2 1 0 reset off levels 1 1 4 3 2 0$\|^got  bins 1 3 2 1 0 reset off levels 1 1 4 3 2 0$\|^AVB_DMA_SCHED_BINS yes AVB_DMA_BUS_LEVELS yes$' "$o/layout.txt" 2>/dev/null)
rec=$(cat "$o/rate.txt" "$o/duration.txt" "$o/peer-storage.txt" 2>/dev/null | tr '\n' ' ')
if [ "$r" -eq 0 ] && [ "$f90" = 1 ] && [ "$f91" = 1 ] && [ "$bpf" = 2 ] && [ "$ip" = 3 ] && [ "$del" -ge 2 ] && [ "$cap" = 1 ] &&
   [ "$lay" = 3 ] && [ "$rec" = "200M 30 $T/peer ext4 900000 KiB free " ] && grep -q "^$(sha256sum < "$T/peer/A-flood.pcap" | cut -d' ' -f1)  $T/peer/A-flood.pcap$" "$o/capture.txt" &&
   grep -q 'dropped by kernel' "$o/capture.log" && [ ! -e "$o/wire.pcap" ]; then
	pass "arm A flood: layout A checked; 5202 -> skb priority 7 (pref 90), 5203 -> 4 (pref 91), 'pass';" \
	     "three iperf3 at 200M with the server's output; filters removed; capture on the peer's disk, sha256 recorded"
else
	fail "arm A flood: exit $r, filters $f90/$f91, bytecode $bpf, iperf3 $ip, removed $del, capture $cap, layout $lay, '$rec'"
fi
for a in B L; do
	run "$a" base
	r=$?
	if [ "$r" -eq 0 ] && ! grep -q '^tc filter replace\|^iperf3' "$T/log" && grep -q "^ssh .*tcpdump .*-w $T/peer/$a-base.pcap" "$T/log" &&
	   grep -q "^got  " "$T/out/$a/base/layout.txt"; then
		pass "arm $a base: its layout checked ($(sed -n 's/^got  //p' "$T/out/$a/base/layout.txt")), the capture only, no filter, no flood"
	else
		fail "arm $a base: exit $r"
	fi
done
run B flood A
r=$?
if [ "$r" -eq 1 ] && nothing && grep -q 'not arm B' "$T/out.txt"; then
	pass "arm B asked, A's layout sent: exit 1, nothing captured or flooded"
else
	fail "arm B on A's layout: exit $r"
fi
run A base L
r=$?
if [ "$r" -eq 1 ] && nothing && grep -q 'not arm A' "$T/out.txt"; then
	pass "arm A asked, the levels off: exit 1, nothing captured"
else
	fail "arm A on L's layout: exit $r"
fi
run A flood
r=$?
if [ "$r" -eq 2 ] && nothing; then
	pass "arm A flood again, its capture already there: usage error, nothing overwritten"
else
	fail "a second arm A flood: exit $r"
fi
run X flood
r=$?
if [ "$r" -eq 2 ] && nothing; then pass "arm X: usage error"; else fail "arm X: exit $r"; fi
echo tmpfs > "$T/fstype"
run L flood
r=$?
if [ "$r" -eq 1 ] && nothing && grep -q "peer: $T/peer is tmpfs" "$T/out/L/flood/peer-storage.txt"; then
	pass "the peer's capture directory on tmpfs: exit 1, nothing captured or flooded"
else
	fail "peer tmpfs: exit $r"
fi
echo ext4 > "$T/fstype"
echo 409599 > "$T/avail"
run L flood
r=$?
if [ "$r" -eq 1 ] && nothing && grep -q "has 409599 KiB, 409600 wanted" "$T/out/L/flood/peer-storage.txt"; then
	pass "the peer's disk 1 KiB short of 30 s + 10 s at 10 MB/s: exit 1, nothing captured or flooded"
else
	fail "peer disk short: exit $r"
fi
echo 900000 > "$T/avail"
# a capture of that name already on the peer (another receipt directory)
mv "$T/out" "$T/out-first"
run A flood
r=$?
if [ "$r" -eq 1 ] && nothing && grep -q "exists" "$T/out/A/flood/peer-storage.txt" && [ "$(cat "$T/peer/A-flood.pcap")" = pcap ]; then
	pass "a capture of that name already on the peer: exit 1, kept"
else
	fail "existing peer capture: exit $r"
fi
touch "$T/not-strict"
run L flood L
r=$?
if [ "$r" -eq 1 ] && nothing && grep -q 'verify failed' "$T/out.txt"; then
	pass "avb-shaper.sh verify fails: exit $r, nothing captured or flooded"
else
	fail "verify fails: exit $r"
fi
exit "$rc"
