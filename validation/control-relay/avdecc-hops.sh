#!/bin/sh
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0
# Count AVDECC frames at each hop of the board's control relay, read-only.
# Usage: avdecc-hops.sh RECEIPT_DIR [SECONDS]
# Run as root on the board, on its console or over ssh from the Ethernet side,
# while a controller on the USB host (Hive, or host_check.py inventory) runs.
# Changes no interface, filter or entity: tcpdump runs without promiscuity.

# Each hop is captured for SECONDS (40 by default), ADP, AECP and ACMP apart:
#   eth0 in   what the network delivers past the NIC and its XDP program
#   eth0 out  what the board sends: its own entity's frames and the USB host's
#   usb0 in   what the USB host sends
#   usb0 out  what the relay delivers to the USB host
# Interface, tc filter and NIC counters, before and after, show the drops
# between hops. hops.txt in RECEIPT_DIR sums it up, with a verdict for each
# remote entity that advertised at eth0; keep it outside the repo.
set -eu
[ "$#" -ge 1 ] && [ "$#" -le 2 ] || { echo "usage: $0 RECEIPT_DIR [SECONDS]" >&2; exit 2; }
[ "$(id -u)" = 0 ] || { echo "avdecc-hops.sh: needs root" >&2; exit 2; }
out=$1
seconds=${2:-40}
# A frame may carry an 802.1Q tag, VID 0 for a priority alone. Where the
# kernel took it out as metadata, a live filter sees EtherType 0x22F0 at 12;
# where it is inline, as on usb0's way out, 0x8100 at 12 and 0x22F0 at 16.
# libpcap writes a tag the kernel took out back into the saved frame.
U='ether[12:2] = 0x22f0'
T='ether[12:2] = 0x8100 and ether[16:2] = 0x22f0'
CONTROL="($U and ether[14] >= 0xfa and ether[14] <= 0xfc) or ($T and ether[18] >= 0xfa and ether[18] <= 0xfc)"
ADP="($U and ether[14] = 0xfa) or ($T and ether[18] = 0xfa)"
AECP_COMMAND="($U and ether[14] = 0xfb and ether[15] & 1 = 0) or ($T and ether[18] = 0xfb and ether[19] & 1 = 0)"
AECP_RESPONSE="($U and ether[14] = 0xfb and ether[15] & 1 = 1) or ($T and ether[18] = 0xfb and ether[19] & 1 = 1)"
ACMP="($U and ether[14] = 0xfc) or ($T and ether[18] = 0xfc)"
TAGGED='ether[12:2] = 0x8100'
DEVS="eth0 usb0 cr-e cr-u cr-u.0 cr-eth cr-usb"

snapshot() {
    d=$out/$1
    mkdir "$d"
    for dev in $DEVS; do
        [ -d "/sys/class/net/$dev" ] || continue
        for c in rx_packets rx_dropped tx_packets tx_dropped; do
            echo "$dev $c $(cat "/sys/class/net/$dev/statistics/$c")"
        done
    done > "$d/interfaces.txt"
    for dev in eth0 usb0 cr-e cr-u cr-u.0; do
        [ -d "/sys/class/net/$dev" ] || continue
        for dir in ingress egress; do
            echo "== $dev $dir"
            tc -s filter show dev "$dev" "$dir" 2>&1 || true
        done
    done > "$d/tc.txt"
    ethtool -S eth0 > "$d/nic.txt" 2>&1 || true
}

mkdir "$out"
ip -d link show eth0 > "$out/eth0.txt"
milan-dp > "$out/dp.txt" 2>&1 || true
snapshot before
pids=
for hop in eth0,in eth0,out usb0,in usb0,out; do
    dev=${hop%,*} dir=${hop#*,}
    tcpdump -p -n -U -s 128 -i "$dev" -Q "$dir" -w "$out/$dev-$dir.pcap" "$CONTROL" \
        2> "$out/$dev-$dir.log" &
    pids="$pids $!"
done
sleep "$seconds"
kill $pids 2>/dev/null || true   # a capture that failed to start has its error in its log
wait || true
snapshot after

frames() { # PCAP FILTER: one line per frame; tcpdump hex-dumps an unknown
    # EtherType's payload on indented lines after it
    tcpdump -n -e -r "$1" "$2" 2>/dev/null | grep -v '^[[:space:]]' || true
}
count() { # PCAP CLASS FILTER: the class's frames, the tagged ones, and by source > destination
    echo "  $2 $(frames "$1" "$3" | wc -l), tagged $(frames "$1" "$TAGGED and ($3)" | wc -l)"
    frames "$1" "$3" |
        awk '{ sub(",", "", $4); n[$2 " > " $4]++ } END { for (k in n) print "    " n[k], k }' | sort -rn
}
sources() { # PCAP FILTER NAME: "NAME source frames" for each source
    frames "$1" "$2" | awk -v name="$3" '{ n[$2]++ } END { for (k in n) print name, k, n[k] }'
}
remotes() { # each source of ADP at eth0 in, but the board and the USB host
    {
        sources "$out/usb0-in.pcap" "$CONTROL" host
        sources "$out/eth0-in.pcap" "$ADP" in
        sources "$out/eth0-in.pcap" "$TAGGED and ($ADP)" in_tagged
        sources "$out/usb0-out.pcap" "$ADP" out
        sources "$out/usb0-out.pcap" "$TAGGED and ($ADP)" out_tagged
    } | awk -v board="$(cat /sys/class/net/eth0/address)" '
        { n[$1 " " $2] = $3; if ($1 == "in") seen[$2] = 1 }
        END {
            for (s in seen) {
                if (s == board || (("host " s) in n)) continue
                in_ = n["in " s] + 0; out = n["out " s] + 0; tagged = n["out_tagged " s] + 0
                verdict = ""
                # One frame may cross the start or end of a single hop capture.
                if (out < in_ - 1) verdict = "LOST " in_ - out " of " in_ " between eth0 and usb0"
                if (tagged) verdict = (verdict ? verdict ", " : "") "TAGGED " tagged " at usb0: a host that reads the EtherType at offset 12, as Hive (la_avdecc) does, drops them"
                if (!verdict) verdict = "ok"
                printf "  %s eth0 in %d (tagged %d), usb0 out %d (tagged %d): %s\n",
                    s, n["in " s], n["in_tagged " s], out, tagged, verdict
                remote++
            }
            if (!remote) print "  none: no remote entity advertised at eth0 in"
        }' | sort
}
delta() { # FILE: lines whose last field moved, with the change
    awk '{ k = $0; sub(/[^ ]+$/, "", k) }
         NR == FNR { v[k] = $NF; next }
         (k in v) && $NF != v[k] { print "  " k "+" $NF - v[k] }' "$out/before/$1" "$out/after/$1"
}
{
    echo "avdecc-hops: $seconds s, $(date -u +%Y-%m-%dT%H:%M:%SZ)"
    echo "xdp: $(grep -o 'prog/xdp.*' "$out/eth0.txt" || echo none)"
    echo "local entity: $(grep '^entity_id=' "$out/dp.txt" || echo unknown)"
    echo "priority tags toward usb0: $([ -d /sys/class/net/cr-u.0 ] && echo "removed by cr-u.0" || echo "no cr-u.0, kept")"
    for hop in eth0-in eth0-out usb0-in usb0-out; do
        echo "$hop ($(grep -hE 'captured|dropped by kernel' "$out/$hop.log" | tr '\n' ' '))"
        count "$out/$hop.pcap" ADP "$ADP"
        count "$out/$hop.pcap" "AECP command" "$AECP_COMMAND"
        count "$out/$hop.pcap" "AECP response" "$AECP_RESPONSE"
        count "$out/$hop.pcap" ACMP "$ACMP"
    done
    echo "remote entities: ADP at eth0 in, then at usb0 out"
    remotes
    echo "interface counters that moved"
    delta interfaces.txt
    echo "NIC counters that moved (ethtool -S eth0)"
    delta nic.txt
    echo "tc filter counters: before/tc.txt and after/tc.txt"
} > "$out/hops.txt"
cat "$out/hops.txt"
