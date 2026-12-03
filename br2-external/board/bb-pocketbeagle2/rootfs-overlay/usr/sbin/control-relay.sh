#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Forward filtered USB/Ethernet control traffic without bridging physical ports.
# Usage: control-relay.sh [start|stop|status]; default: status.
# Requires root, tc, nft, eth0, usb0 and /etc/avb/avb.env.
# CONTROL_RELAY_RULES and CONTROL_RELAY_BPF select policy files; the AVDECC
# prefilter is CONTROL_RELAY_AVDECC_BPF, by default beside CONTROL_RELAY_BPF.
# CONTROL_RELAY_STATE selects saved state; stdout reports status/errors.

# Low-priority control relay. Never enslave or cycle either physical port.
set -eu
RULES=${CONTROL_RELAY_RULES:-/etc/avb/control-relay.nft}
BPF=${CONTROL_RELAY_BPF:-/etc/avb/control-relay.bpf}
AVDECC_BPF=${CONTROL_RELAY_AVDECC_BPF:-${BPF%.bpf}-avdecc.bpf}
STATE=${CONTROL_RELAY_STATE:-/run/control-relay}
MARK=0x40000000
PREF=49152
SHARED=49153
[ ! -r /etc/avb/avb.env ] || . /etc/avb/avb.env
# The traffic order (docs/traffic-priority.md): the relay's copies are below
# class A, gPTP and MRP on eth0; among them ATDECC goes first, each way. A
# relayed ADP, AECP, ACMP or MAAP frame gets AVB_AVDECC_PRIO, the ATDECC
# traffic class on eth0 (avb-shaper.sh) and pfifo_fast's first band on usb0;
# every other copy priority 0, eth0's queue 0. On usb0 the board's own frames
# (ssh, scp) get 0 too, whatever their IP TOS made them.
AVDECC_PRIO=$(printf '%x' "${AVB_AVDECC_PRIO:-6}")
# validation/pb2-tsn/prio_bpf.py AVDECC, RELAY_AVDECC and UNMARKED
AVDECC_BPF_PROG="70,32 0 0 4294963248,21 28 0 0,32 0 0 4294963244,116 0 0 13,21 64 0 3,21 63 0 2,40 0 0 12,21 8 0 33024,21 7 0 34984,21 0 59 8944,48 0 0 14,21 56 0 250,21 55 0 251,21 54 0 252,21 53 0 254,21 53 53 0,40 0 0 14,116 0 0 13,21 50 0 3,21 49 0 2,40 0 0 16,21 47 0 33024,21 46 0 34984,21 0 45 8944,48 0 0 18,21 42 0 250,21 41 0 251,21 40 0 252,21 39 0 254,21 39 39 0,40 0 0 12,21 8 0 33024,21 7 0 34984,21 0 35 8944,48 0 0 14,21 32 0 250,21 31 0 251,21 30 0 252,21 29 0 254,21 29 29 0,40 0 0 14,116 0 0 13,21 26 0 3,21 25 0 2,40 0 0 16,21 8 0 33024,21 7 0 34984,21 0 21 8944,48 0 0 18,21 18 0 250,21 17 0 251,21 16 0 252,21 15 0 254,21 15 15 0,40 0 0 18,116 0 0 13,21 12 0 3,21 11 0 2,40 0 0 20,21 9 0 33024,21 8 0 34984,21 0 7 8944,48 0 0 22,21 4 0 250,21 3 0 251,21 2 0 252,21 1 0 254,21 1 1 0,6 0 0 1,6 0 0 0"
RELAY_AVDECC_BPF_PROG="72,32 0 0 4294963220,69 0 69 1073741824,32 0 0 4294963248,21 28 0 0,32 0 0 4294963244,116 0 0 13,21 64 0 3,21 63 0 2,40 0 0 12,21 8 0 33024,21 7 0 34984,21 0 59 8944,48 0 0 14,21 56 0 250,21 55 0 251,21 54 0 252,21 53 0 254,21 53 53 0,40 0 0 14,116 0 0 13,21 50 0 3,21 49 0 2,40 0 0 16,21 47 0 33024,21 46 0 34984,21 0 45 8944,48 0 0 18,21 42 0 250,21 41 0 251,21 40 0 252,21 39 0 254,21 39 39 0,40 0 0 12,21 8 0 33024,21 7 0 34984,21 0 35 8944,48 0 0 14,21 32 0 250,21 31 0 251,21 30 0 252,21 29 0 254,21 29 29 0,40 0 0 14,116 0 0 13,21 26 0 3,21 25 0 2,40 0 0 16,21 8 0 33024,21 7 0 34984,21 0 21 8944,48 0 0 18,21 18 0 250,21 17 0 251,21 16 0 252,21 15 0 254,21 15 15 0,40 0 0 18,116 0 0 13,21 12 0 3,21 11 0 2,40 0 0 20,21 9 0 33024,21 8 0 34984,21 0 7 8944,48 0 0 22,21 4 0 250,21 3 0 251,21 2 0 252,21 1 0 254,21 1 1 0,6 0 0 1,6 0 0 0"
USB_AVDECC_BPF_PROG="77,32 0 0 4294963248,21 5 0 0,32 0 0 4294963260,21 0 3 33024,32 0 0 4294963244,84 0 0 4095,21 69 0 0,32 0 0 4294963248,21 28 0 0,32 0 0 4294963244,116 0 0 13,21 64 0 3,21 63 0 2,40 0 0 12,21 8 0 33024,21 7 0 34984,21 0 59 8944,48 0 0 14,21 56 0 250,21 55 0 251,21 54 0 252,21 53 0 254,21 53 53 0,40 0 0 14,116 0 0 13,21 50 0 3,21 49 0 2,40 0 0 16,21 47 0 33024,21 46 0 34984,21 0 45 8944,48 0 0 18,21 42 0 250,21 41 0 251,21 40 0 252,21 39 0 254,21 39 39 0,40 0 0 12,21 8 0 33024,21 7 0 34984,21 0 35 8944,48 0 0 14,21 32 0 250,21 31 0 251,21 30 0 252,21 29 0 254,21 29 29 0,40 0 0 14,116 0 0 13,21 26 0 3,21 25 0 2,40 0 0 16,21 8 0 33024,21 7 0 34984,21 0 21 8944,48 0 0 18,21 18 0 250,21 17 0 251,21 16 0 252,21 15 0 254,21 15 15 0,40 0 0 18,116 0 0 13,21 12 0 3,21 11 0 2,40 0 0 20,21 9 0 33024,21 8 0 34984,21 0 7 8944,48 0 0 22,21 4 0 250,21 3 0 251,21 2 0 252,21 1 0 254,21 1 1 0,6 0 0 1,6 0 0 0"
UNMARKED_BPF_PROG="4,32 0 0 4294963220,69 1 0 1073741824,6 0 0 1,6 0 0 0"
fail() { echo "control-relay: $*" >&2; exit 1; }
clsact() {
    tc qdisc show dev "$1" | grep -q "qdisc clsact" || tc qdisc add dev "$1" clsact
}
# Each copy direction has the budget the relay was qualified with, 1000
# frames/s and 2 Mbit/s. AVDECC has half of it to itself: a policer counts only
# the class its filter admitted, so IP cannot spend that half. The other half
# is shared by IP, ARP, IPv6 and AVDECC past its own; a frame over one budget
# is not copied, and "continue" offers it to the next filter.
mirror() { # physical device, direction, virtual endpoint
    tc filter add dev "$1" "$2" pref "$PREF" protocol all bpf bytecode "$(cat "$AVDECC_BPF")" \
        action police rate 1mbit burst 8k conform-exceed continue/pipe \
        action police pkts_rate 500 pkts_burst 16 conform-exceed continue/pipe \
        action mirred egress mirror dev "$3" \
        action gact pass
    tc filter add dev "$1" "$2" pref "$SHARED" protocol all bpf bytecode "$(cat "$BPF")" \
        action police rate 1mbit burst 8k conform-exceed continue/pipe \
        action police pkts_rate 500 pkts_burst 16 conform-exceed continue/pipe \
        action mirred egress mirror dev "$3" \
        action gact pass
}
start() {
    [ "${AVB_CLASS_A_PRIO:-3},${AVB_CLASS_B_PRIO:-2}" = "3,2" ] ||
        fail "policy requires class A PCP 3 and class B PCP 2"
    [ "$(cat /proc/sys/net/ipv4/ip_forward)" = 0 ] || fail "requires IP forwarding off"
    [ "$(cat /proc/sys/net/ipv6/conf/all/forwarding)" = 0 ] || fail "requires IPv6 forwarding off"
    for dev in eth0 usb0; do
        [ -d "/sys/class/net/$dev" ] || fail "no $dev"
        [ ! -e "/sys/class/net/$dev/master" ] || fail "$dev already enslaved"
    done
    for dev in cr-br cr-eth cr-usb cr-e cr-u cr-u.0; do
        [ ! -e "/sys/class/net/$dev" ] || fail "$dev exists: inspect before retry"
    done
    nft list table bridge control_relay >/dev/null 2>&1 && fail "table already exists"
    for file in "$BPF" "$AVDECC_BPF"; do
        [ -r "$file" ] || fail "no prefilter $file"
    done
    for dev in eth0 usb0; do
        for dir in ingress egress; do
            if tc filter show dev "$dev" "$dir" 2>/dev/null | grep -qE "pref ($PREF|$SHARED) "; then
                fail "reserved filter priority occupied on $dev $dir"
            fi
        done
    done
    if tc filter show dev eth0 egress 2>/dev/null | grep -qE "pref (49150|49151) "; then
        fail "queue-selection filter priority occupied"
    fi
    if tc filter show dev usb0 egress 2>/dev/null | grep -q "pref 49151 "; then
        fail "usb0 priority filter occupied"
    fi
    [ "$(sed "s/,//g; s/^0*//" /sys/class/net/usb0/queues/rx-0/rps_cpus)" = 1 ] ||
        fail "usb0 must already use CPU 0 RPS (avb-irq.sh usbnet)"
    mkdir -p "$STATE"
    # Save flags before requesting promiscuity. Do not change USB gadget MACs.
    for dev in eth0 usb0; do
        cat "/sys/class/net/$dev/flags" > "$STATE/$dev.flags"
    done
    echo 1 > "$STATE/owned"
    trap 'stop' EXIT
    trap 'exit 1' HUP INT TERM
    nft -f "$RULES"
    ip link add cr-br type bridge stp_state 0 mcast_snooping 0
    ip link add cr-eth type veth peer name cr-e
    ip link add cr-usb type veth peer name cr-u
    ip link add link cr-u name cr-u.0 type vlan id 0
    for dev in cr-br cr-eth cr-usb cr-e cr-u cr-u.0; do
        echo 1 > "/proc/sys/net/ipv6/conf/$dev/disable_ipv6"
    done
    for dev in cr-eth cr-usb; do
        ip link set "$dev" master cr-br
    done
    for dev in cr-e cr-u cr-eth cr-usb; do
        # Every relay copy crosses RPS onto housekeeping before forwarding.
        echo 1 > "/sys/class/net/$dev/queues/rx-0/rps_cpus"
        echo 0 > "/sys/class/net/$dev/queues/rx-0/rps_flow_cnt"
    done
    clsact cr-e
    clsact cr-u
    clsact cr-u.0
    # USB -> eth0: one best-effort wire copy reaches remote entities. The
    # reserved mark prevents any copy from being mirrored back.
    # AVDECC also gets a local receive copy for the eth0 AF_PACKET entity:
    # EtherType 0x22F0 at offset 12, past a tag the kernel took out, the
    # test of that entity's own socket filter (milan-linux softfab.c).
    avdecc="4,40 0 0 12,21 0 1 8944,6 0 0 1,6 0 0 0"
    tc filter add dev cr-e ingress pref "$PREF" protocol all bpf bytecode "$avdecc" \
        action skbedit mark "$MARK/$MARK" priority 0 ptype host \
        action mirred ingress mirror dev eth0 \
        action mirred egress redirect dev eth0
    # IP, ARP and IPv6 get no local copy: usb0 already delivered them, and a
    # second copy made the board answer each one twice.
    tc filter add dev cr-e ingress pref "$((PREF + 1))" protocol all matchall \
        action skbedit mark "$MARK/$MARK" priority 0 \
        action mirred egress redirect dev eth0
    # Bridge -> usb0, an untagged port. An outer 802.1Q tag with VID 0 only
    # carries a priority (IEEE 802.1Q-2018 9.6), and remote entities' frames
    # reach eth0 with one. The USB host must get them without it: Hive's
    # la_avdecc reads the EtherType at offset 12 ("ether proto 0x22f0") and
    # drops a tagged frame. Such a frame skips this filter and the kernel's
    # 802.1Q receive path hands it to cr-u.0, the VID 0 device, untagged; it
    # leaves for usb0 from there. Other tags, inner ones too, stay. This
    # filter takes a frame with no tag as metadata, or another TPID or VID.
    untagged_or_vlan="9,32 0 0 4294963248,21 5 0 0,32 0 0 4294963260,21 0 3 33024,"
    untagged_or_vlan="${untagged_or_vlan}32 0 0 4294963244,84 0 0 4095,21 1 0 0,6 0 0 1,6 0 0 0"
    # ATDECC first toward the USB host: its copies at AVDECC_PRIO, the rest at 0.
    for dev in cr-u cr-u.0; do
        prog=$AVDECC_BPF_PROG
        [ "$dev" != cr-u ] || prog=$USB_AVDECC_BPF_PROG
        tc filter add dev "$dev" ingress pref "$((PREF - 1))" protocol all bpf bytecode "$prog" \
            action skbedit mark "$MARK/$MARK" priority "$AVDECC_PRIO" \
            action mirred egress redirect dev usb0
    done
    tc filter add dev cr-u ingress pref "$PREF" protocol all bpf bytecode "$untagged_or_vlan" \
        action skbedit mark "$MARK/$MARK" priority 0 \
        action mirred egress redirect dev usb0
    tc filter add dev cr-u.0 ingress pref "$PREF" protocol all matchall \
        action skbedit mark "$MARK/$MARK" priority 0 \
        action mirred egress redirect dev usb0
    for dev in cr-br cr-eth cr-usb cr-e cr-u cr-u.0; do ip link set "$dev" up; done
    for dev in eth0 usb0; do clsact "$dev"; done
    # Relayed ATDECC in eth0's ATDECC class, under class A, gPTP and MRP; the
    # relay's other copies best effort, queue 0.
    tc filter add dev eth0 egress pref 49150 protocol all bpf bytecode "$RELAY_AVDECC_BPF_PROG" \
        action skbedit priority "$AVDECC_PRIO" action gact pass
    tc filter add dev eth0 egress pref 49151 protocol all handle "$MARK/$MARK" fw \
        action skbedit priority 0 queue_mapping 0 action gact pass
    # the board's own frames toward the USB host behind the relayed ATDECC
    tc filter add dev usb0 egress pref 49151 protocol all bpf bytecode "$UNMARKED_BPF_PROG" \
        action skbedit priority 0 continue
    # Do not change root mqprio/CBS, channel counts, XDP or eth0 RPS.
    mirror eth0 ingress cr-e
    mirror eth0 egress cr-e
    mirror usb0 ingress cr-u
    # Local usb0 replies need no relay: its existing IP configuration stays put.
    ip link set eth0 promisc on
    ip link set usb0 promisc on
    trap - EXIT HUP INT TERM
    echo "control-relay: active, CPU 0; <=1000 packets/s and 2 Mbit/s per direction, half of it AVDECC's own;" \
        "relayed ATDECC at priority $((0x$AVDECC_PRIO)), the rest 0"
}
stop() {
    [ -r "$STATE/owned" ] && [ "$(cat "$STATE/owned")" = 1 ] || return 0
    # Disconnect copies first; physical sockets, links and shapers stay live.
    for pair in "eth0 ingress" "eth0 egress" "usb0 ingress"; do
        set -- $pair
        tc filter del dev "$1" "$2" pref "$PREF" 2>/dev/null || true
        tc filter del dev "$1" "$2" pref "$SHARED" 2>/dev/null || true
    done
    tc filter del dev eth0 egress pref 49150 2>/dev/null || true
    tc filter del dev eth0 egress pref 49151 2>/dev/null || true
    tc filter del dev usb0 egress pref 49151 2>/dev/null || true
    for dev in cr-e cr-u cr-br; do
        [ ! -e "/sys/class/net/$dev" ] || ip link del "$dev"
    done
    nft delete table bridge control_relay 2>/dev/null || true
    for dev in eth0 usb0; do
        if [ -f "$STATE/$dev.flags" ]; then
            flags=$(cat "$STATE/$dev.flags")
            [ $((flags & 256)) -ne 0 ] || ip link set "$dev" promisc off
        fi
    done
    echo 0 > "$STATE/owned"
}
status() {
    ip -d link show cr-br
    nft list table bridge control_relay
    for dev in eth0 usb0 cr-e cr-u cr-u.0; do
        tc -s filter show dev "$dev" ingress
        tc -s filter show dev "$dev" egress
    done
}
case "${1:-status}" in
start) start;;
stop) stop;;
status) status;;
*) fail "usage: $0 {start|stop|status}";;
esac
