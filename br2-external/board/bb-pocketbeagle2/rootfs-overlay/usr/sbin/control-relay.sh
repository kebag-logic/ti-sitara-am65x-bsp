#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Forward filtered USB/Ethernet control traffic without bridging physical ports.
# Usage: control-relay.sh [start|stop|status|watch]; default: status.
# Requires root, tc, nft, eth0, usb0 and /etc/avb/avb.env.
# CONTROL_RELAY_RULES and CONTROL_RELAY_BPF select policy files; the AVDECC
# prefilter is CONTROL_RELAY_AVDECC_BPF, by default beside CONTROL_RELAY_BPF.
# CONTROL_RELAY_STATE selects saved state; stdout reports status/errors.
# start leaves a watcher (watch), which attaches the relay to usb0 again when
# usb0 comes back; it reads usb0 every CONTROL_RELAY_WATCH_S seconds (1),
# and logs with CONTROL_RELAY_LOGGER (logger).

# Low-priority control relay. Never enslave or cycle either physical port.
set -eu
RULES=${CONTROL_RELAY_RULES:-/etc/avb/control-relay.nft}
BPF=${CONTROL_RELAY_BPF:-/etc/avb/control-relay.bpf}
AVDECC_BPF=${CONTROL_RELAY_AVDECC_BPF:-${BPF%.bpf}-avdecc.bpf}
STATE=${CONTROL_RELAY_STATE:-/run/control-relay}
MARK=0x40000000
PREF=49152
SHARED=49153
WATCH_S=${CONTROL_RELAY_WATCH_S:-1}
SELF=$0
LOGGER=${CONTROL_RELAY_LOGGER:-logger}
[ ! -r /etc/avb/avb.env ] || . /etc/avb/avb.env
# The traffic order (docs/traffic-priority.md): the relay's copies are below
# class A, gPTP and MRP on eth0; among them ATDECC goes first, each way. A
# relayed ADP, AECP or ACMP frame gets AVB_AVDECC_PRIO, the ATDECC
# traffic class on eth0 (avb-shaper.sh). USB classifies ADP/AECP/ACMP by
# frame contents in its strict first band (usb-net-priority.sh);
# every other copy priority 0, eth0's queue 0. On usb0 the board's own frames
# (ssh, scp) get 0 too, whatever their IP TOS made them.
AVDECC_PRIO=$(printf '%x' "${AVB_AVDECC_PRIO:-6}")
# Classic BPF from validation/pb2-tsn/prio_bpf.py: "prio_bpf.py NAME" prints
# a program, "prio_bpf.py --list NAME" its listing (docs/traffic-priority.md).
# prio_bpf.py [--list] RELAY_CONTROL
AVDECC_BPF_PROG="29,40 0 0 12,21 7 0 33024,21 6 0 34984,21 0 24 8944,48 0 0 14,21 21 0 250,21 20 0 251,21 19 0 252,21 19 19 0,40 0 0 16,21 7 0 33024,21 6 0 34984,21 0 15 8944,48 0 0 18,21 12 0 250,21 11 0 251,21 10 0 252,21 10 10 0,32 0 0 4294963248,21 0 8 0,40 0 0 20,21 0 6 8944,48 0 0 22,21 3 0 250,21 2 0 251,21 1 0 252,21 1 1 0,6 0 0 1,6 0 0 0"
# prio_bpf.py [--list] MARKED_AVDECC
RELAY_AVDECC_BPF_PROG="31,32 0 0 4294963220,69 0 28 1073741824,40 0 0 12,21 7 0 33024,21 6 0 34984,21 0 24 8944,48 0 0 14,21 21 0 250,21 20 0 251,21 19 0 252,21 19 19 0,40 0 0 16,21 7 0 33024,21 6 0 34984,21 0 15 8944,48 0 0 18,21 12 0 250,21 11 0 251,21 10 0 252,21 10 10 0,32 0 0 4294963248,21 0 8 0,40 0 0 20,21 0 6 8944,48 0 0 22,21 3 0 250,21 2 0 251,21 1 0 252,21 1 1 0,6 0 0 1,6 0 0 0"
# prio_bpf.py [--list] USB_AVDECC
USB_AVDECC_BPF_PROG="36,32 0 0 4294963248,21 5 0 0,32 0 0 4294963260,21 0 3 33024,32 0 0 4294963244,84 0 0 4095,21 28 0 0,40 0 0 12,21 7 0 33024,21 6 0 34984,21 0 24 8944,48 0 0 14,21 21 0 250,21 20 0 251,21 19 0 252,21 19 19 0,40 0 0 16,21 7 0 33024,21 6 0 34984,21 0 15 8944,48 0 0 18,21 12 0 250,21 11 0 251,21 10 0 252,21 10 10 0,32 0 0 4294963248,21 0 8 0,40 0 0 20,21 0 6 8944,48 0 0 22,21 3 0 250,21 2 0 251,21 1 0 252,21 1 1 0,6 0 0 1,6 0 0 0"
# prio_bpf.py [--list] UNMARKED
UNMARKED_BPF_PROG="4,32 0 0 4294963220,69 1 0 1073741824,6 0 0 1,6 0 0 0"
# prio_bpf.py [--list] NOT_PRIORITY_TAGGED
NOT_PRIORITY_TAGGED_BPF_PROG="9,32 0 0 4294963248,21 5 0 0,32 0 0 4294963260,21 0 3 33024,32 0 0 4294963244,84 0 0 4095,21 1 0 0,6 0 0 1,6 0 0 0"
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
    # control-relay-avdecc.bpf: prio_bpf.py [--list] MIRROR_AVDECC
    tc filter add dev "$1" "$2" pref "$PREF" protocol all bpf bytecode "$(cat "$AVDECC_BPF")" \
        action police rate 1mbit burst 8k conform-exceed continue/pipe \
        action police pkts_rate 500 pkts_burst 16 conform-exceed continue/pipe \
        action mirred egress mirror dev "$3" \
        action gact pass
    # control-relay.bpf: prio_bpf.py [--list] MIRROR_SHARED
    tc filter add dev "$1" "$2" pref "$SHARED" protocol all bpf bytecode "$(cat "$BPF")" \
        action police rate 1mbit burst 8k conform-exceed continue/pipe \
        action police pkts_rate 500 pkts_burst 16 conform-exceed continue/pipe \
        action mirred egress mirror dev "$3" \
        action gact pass
}
# The relay in two halves. The eth0 half: the bridge cr-br, the veth pair
# cr-eth/cr-e, the nft table and eth0's filters and promiscuous mode. The usb0
# half: the veth pair cr-usb/cr-u, cr-u.0 and usb0's filters and promiscuous
# mode. start attaches both; stop removes both. When usb0 comes back, the
# watcher attaches the usb0 half again and leaves eth0 alone (reattach).
#
# Every relay device gets a description (ip link set ... alias) and the link
# group CONTROL_RELAY_GROUP (49152, as the filter priority): "ip link show
# group default" then lists the board's own interfaces only, and "ip link show
# group 49152" the relay's. Neither changes what the devices do.
GROUP=${CONTROL_RELAY_GROUP:-49152}
label() { # device, description
    ip link set dev "$1" alias "control relay: $2"
    ip link set dev "$1" group "$GROUP"
}
# The checks of both halves come first: start changes nothing until all pass.
preflight_eth0() {
    [ -d /sys/class/net/eth0 ] || fail "no eth0"
    [ ! -e /sys/class/net/eth0/master ] || fail "eth0 already enslaved"
    for dev in cr-br cr-eth cr-e; do
        [ ! -e "/sys/class/net/$dev" ] || fail "$dev exists: inspect before retry"
    done
    nft list table bridge control_relay >/dev/null 2>&1 && fail "table already exists"
    for dir in ingress egress; do
        if tc filter show dev eth0 "$dir" 2>/dev/null | grep -qE "pref ($PREF|$SHARED) "; then
            fail "reserved filter priority occupied on eth0 $dir"
        fi
    done
    if tc filter show dev eth0 egress 2>/dev/null | grep -qE "pref (49150|49151) "; then
        fail "queue-selection filter priority occupied"
    fi
}
preflight_usb0() {
    [ -d /sys/class/net/usb0 ] || fail "no usb0"
    [ ! -e /sys/class/net/usb0/master ] || fail "usb0 already enslaved"
    for dev in cr-usb cr-u cr-u.0; do
        [ ! -e "/sys/class/net/$dev" ] || fail "$dev exists: inspect before retry"
    done
    for dir in ingress egress; do
        if tc filter show dev usb0 "$dir" 2>/dev/null | grep -qE "pref ($PREF|$SHARED) "; then
            fail "reserved filter priority occupied on usb0 $dir"
        fi
    done
    if tc filter show dev usb0 egress 2>/dev/null | grep -q "pref 49151 "; then
        fail "usb0 priority filter occupied"
    fi
    [ "$(sed "s/,//g; s/^0*//" /sys/class/net/usb0/queues/rx-0/rps_cpus)" = 1 ] ||
        fail "usb0 must already use CPU 0 RPS (avb-irq.sh usbnet)"
}
# A relay veth pair, its IPv6 off. Every relay copy crosses RPS onto
# housekeeping before forwarding.
pair() { # bridge end, tc end
    ip link add "$1" type veth peer name "$2"
    for dev in "$1" "$2"; do
        echo 1 > "/proc/sys/net/ipv6/conf/$dev/disable_ipv6"
        echo 1 > "/sys/class/net/$dev/queues/rx-0/rps_cpus"
        echo 0 > "/sys/class/net/$dev/queues/rx-0/rps_flow_cnt"
    done
    ip link set "$1" master cr-br
}
attach_eth0() {
    # Save flags before requesting promiscuity.
    cat /sys/class/net/eth0/flags > "$STATE/eth0.flags"
    nft -f "$RULES"
    # The policy as loaded, without counters and set contents: eth0_whole
    # compares the running table with it.
    nft -s -t list table bridge control_relay > "$STATE/policy"
    # The board's own addresses: frames to them are never relayed
    # (control-relay.nft, set board). eth0's here, usb0's in attach_usb0.
    nft add element bridge control_relay board "{ $(cat /sys/class/net/eth0/address) }"
    ip link add cr-br type bridge stp_state 0 mcast_snooping 0
    echo 1 > /proc/sys/net/ipv6/conf/cr-br/disable_ipv6
    pair cr-eth cr-e
    clsact cr-e
    # USB -> eth0: one best-effort wire copy reaches remote entities. The
    # reserved mark prevents any copy from being mirrored back.
    # milan-ctrld owns a direct usb0 ATDECC socket. Its local entity must
    # receive even with eth0 carrier down; injecting another local copy here
    # would execute commands twice. This leg is only for remote entities.
    tc filter add dev cr-e ingress pref "$((PREF + 1))" protocol all matchall \
        action skbedit mark "$MARK/$MARK" priority 0 \
        action mirred egress redirect dev eth0
    for dev in cr-br cr-eth cr-e; do ip link set "$dev" up; done
    label cr-br "bridge between the Ethernet and USB ends"
    label cr-eth "Ethernet end, bridge side"
    label cr-e "Ethernet end, copies from and to eth0"
    clsact eth0
    # Relayed ATDECC in eth0's ATDECC class, under class A, gPTP and MRP; the
    # relay's other copies best effort, queue 0.
    tc filter add dev eth0 egress pref 49150 protocol all bpf bytecode "$RELAY_AVDECC_BPF_PROG" \
        action skbedit priority "$AVDECC_PRIO" action gact pass
    tc filter add dev eth0 egress pref 49151 protocol all handle "$MARK/$MARK" fw \
        action skbedit priority 0 queue_mapping 0 action gact pass
    # Do not change root mqprio/CBS, channel counts, XDP or eth0 RPS.
    mirror eth0 ingress cr-e
    mirror eth0 egress cr-e
    ip link set eth0 promisc on
}
attach_usb0() {
    # Save flags before requesting promiscuity. Do not change USB gadget MACs.
    cat /sys/class/net/usb0/flags > "$STATE/usb0.flags"
    # usb0's address in the board set; one usb0 made again with another MAC
    # replaces the old one there.
    mac=$(cat /sys/class/net/usb0/address)
    nft add element bridge control_relay board "{ $mac }"
    IFS= read -r old 2>/dev/null < "$STATE/usb0.mac" || old=
    if [ -n "$old" ] && [ "$old" != "$mac" ] && [ "$old" != "$(cat /sys/class/net/eth0/address)" ]; then
        nft delete element bridge control_relay board "{ $old }"
    fi
    echo "$mac" > "$STATE/usb0.mac"
    pair cr-usb cr-u
    ip link add link cr-u name cr-u.0 type vlan id 0
    echo 1 > /proc/sys/net/ipv6/conf/cr-u.0/disable_ipv6
    clsact cr-u
    clsact cr-u.0
    # Bridge -> usb0, an untagged port. An outer 802.1Q tag with VID 0 only
    # carries a priority (IEEE 802.1Q-2018 9.6), and remote entities' frames
    # reach eth0 with one. The USB host must get them without it: Hive's
    # la_avdecc reads the EtherType at offset 12 ("ether proto 0x22f0") and
    # drops a tagged frame. Such a frame skips this filter and the kernel's
    # 802.1Q receive path hands it to cr-u.0, the VID 0 device, untagged; it
    # leaves for usb0 from there. Other tags, inner ones too, stay. The
    # NOT_PRIORITY_TAGGED filter below takes a frame with no tag as metadata,
    # or another TPID or VID.
    # ATDECC first toward the USB host: its copies at AVDECC_PRIO, the rest at 0.
    for dev in cr-u cr-u.0; do
        prog=$AVDECC_BPF_PROG
        [ "$dev" != cr-u ] || prog=$USB_AVDECC_BPF_PROG
        tc filter add dev "$dev" ingress pref "$((PREF - 1))" protocol all bpf bytecode "$prog" \
            action skbedit mark "$MARK/$MARK" priority "$AVDECC_PRIO" \
            action mirred egress redirect dev usb0
    done
    tc filter add dev cr-u ingress pref "$PREF" protocol all bpf bytecode "$NOT_PRIORITY_TAGGED_BPF_PROG" \
        action skbedit mark "$MARK/$MARK" priority 0 \
        action mirred egress redirect dev usb0
    tc filter add dev cr-u.0 ingress pref "$PREF" protocol all matchall \
        action skbedit mark "$MARK/$MARK" priority 0 \
        action mirred egress redirect dev usb0
    for dev in cr-usb cr-u cr-u.0; do ip link set "$dev" up; done
    label cr-usb "USB end, bridge side"
    label cr-u "USB end, copies from and to usb0"
    label cr-u.0 "USB end, takes the VID 0 priority tag off toward usb0"
    clsact usb0
    # Normalize local socket priorities. The USB root classifies local and
    # relayed ATDECC by EtherType and subtype.
    tc filter add dev usb0 egress pref 49151 protocol all bpf bytecode "$UNMARKED_BPF_PROG" \
        action skbedit priority 0 continue
    mirror usb0 ingress cr-u
    # Local usb0 replies need no relay: its existing IP configuration stays put.
    ip link set usb0 promisc on
    cat /sys/class/net/usb0/ifindex > "$STATE/usb0.ifindex"
}
# What the relay requires at every attach, the start's and the watcher's:
# the PCP policy, IP forwarding off, the prefilters.
preflight_policy() {
    [ "${AVB_CLASS_A_PRIO:-3},${AVB_CLASS_B_PRIO:-2}" = "3,2" ] ||
        fail "policy requires class A PCP 3 and class B PCP 2"
    [ "$(cat /proc/sys/net/ipv4/ip_forward)" = 0 ] || fail "requires IP forwarding off"
    [ "$(cat /proc/sys/net/ipv6/conf/all/forwarding)" = 0 ] || fail "requires IPv6 forwarding off"
    for file in "$BPF" "$AVDECC_BPF"; do
        [ -r "$file" ] || fail "no prefilter $file"
    done
}
start() {
    preflight_policy
    preflight_eth0
    preflight_usb0
    mkdir -p "$STATE"
    rm -f "$STATE/usb0.mac"
    echo 1 > "$STATE/owned"
    trap 'stop' EXIT
    trap 'exit 1' HUP INT TERM
    attach_eth0
    attach_usb0
    trap - EXIT HUP INT TERM
    echo "control-relay: active, CPU 0; <=1000 packets/s and 2 Mbit/s per direction, half of it AVDECC's own;" \
        "relayed ATDECC at priority $((0x$AVDECC_PRIO)), the rest 0"
}
# Disconnect copies first; physical sockets, links and shapers stay live.
unhook_usb0() {
    tc filter del dev usb0 ingress pref "$PREF" 2>/dev/null || true
    tc filter del dev usb0 ingress pref "$SHARED" 2>/dev/null || true
    tc filter del dev usb0 egress pref 49151 2>/dev/null || true
}
unhook_eth0() {
    for dir in ingress egress; do
        tc filter del dev eth0 "$dir" pref "$PREF" 2>/dev/null || true
        tc filter del dev eth0 "$dir" pref "$SHARED" 2>/dev/null || true
    done
    tc filter del dev eth0 egress pref 49150 2>/dev/null || true
    tc filter del dev eth0 egress pref 49151 2>/dev/null || true
}
restore_promisc() { # device: promiscuous mode off again, unless it was on before start
    if [ -e "/sys/class/net/$1" ] && [ -f "$STATE/$1.flags" ]; then
        flags=$(cat "$STATE/$1.flags")
        [ $((flags & 256)) -ne 0 ] || ip link set "$1" promisc off
    fi
}
# cr-u.0 goes with cr-u, cr-usb with its peer.
remove_usb0() {
    [ ! -e /sys/class/net/cr-u ] || ip link del cr-u
    restore_promisc usb0
}
remove_eth0() {
    for dev in cr-e cr-br; do
        [ ! -e "/sys/class/net/$dev" ] || ip link del "$dev"
    done
    nft delete table bridge control_relay 2>/dev/null || true
    restore_promisc eth0
}
stop() {
    [ -r "$STATE/owned" ] && [ "$(cat "$STATE/owned")" = 1 ] || return 0
    unhook_eth0
    unhook_usb0
    remove_eth0
    remove_usb0
    echo 0 > "$STATE/owned"
}
# The watcher's, when usb0 is back: the usb0 half again, eth0's left as it
# is. Only when the eth0 half is not whole (a start that never finished, a
# filter or device removed by hand), stop and start the whole relay, as
# before. Whole: every part attach_eth0 makes is there, and up.
has_filter() { # device, direction, priority, text its listing must hold
    tc filter show dev "$1" "$2" pref "$3" 2>/dev/null | grep -qF "$4"
}
eth0_whole() {
    [ -r "$STATE/owned" ] && [ "$(cat "$STATE/owned")" = 1 ] || return 1
    # eth0's own carrier is not checked: the USB side works without it.
    for dev in cr-br cr-eth cr-e; do
        IFS= read -r flags 2>/dev/null < "/sys/class/net/$dev/flags" || return 1
        [ $((flags & 1)) -ne 0 ] || return 1
    done
    master=$(readlink /sys/class/net/cr-eth/master 2>/dev/null) || return 1
    [ "${master##*/}" = cr-br ] || return 1
    flags=$(cat /sys/class/net/eth0/flags)
    [ $((flags & 256)) -ne 0 ] || return 1
    # Every chain and rule as start loaded them: the board drop, the
    # direction checks and the budgets.
    nft -s -t list table bridge control_relay 2>/dev/null | cmp -s - "$STATE/policy" || return 1
    nft list set bridge control_relay board 2>/dev/null | grep -qiF "$(cat /sys/class/net/eth0/address)" || return 1
    for dir in ingress egress; do
        for pref in "$PREF" "$SHARED"; do
            has_filter eth0 "$dir" "$pref" "Egress Mirror to device cr-e" || return 1
        done
    done
    has_filter eth0 egress 49150 skbedit && has_filter eth0 egress 49151 skbedit &&
        has_filter cr-e ingress "$((PREF + 1))" "Egress Redirect to device eth0"
}
reattach() {
    if ! eth0_whole; then
        stop
        start
        return
    fi
    unhook_usb0
    remove_usb0
    # The usb0 half stays off while a requirement fails; the watcher retries.
    preflight_policy
    preflight_usb0
    trap 'unhook_usb0; remove_usb0' EXIT
    trap 'exit 1' HUP INT TERM
    attach_usb0
    trap - EXIT HUP INT TERM
}
# usb0 as the relay's copies need it: "<ifindex> up" (up, with a carrier),
# "<ifindex> down" or "gone".
usb0_state() {
    n=/sys/class/net/usb0
    IFS= read -r idx 2>/dev/null < "$n/ifindex" || { echo gone; return 0; }
    IFS= read -r flags 2>/dev/null < "$n/flags" || flags=0
    IFS= read -r carrier 2>/dev/null < "$n/carrier" || carrier=0
    if [ $((flags & 1)) -ne 0 ] && [ "$carrier" = 1 ]; then echo "$idx up"; else echo "$idx down"; fi
}
# The relay's copies to and from usb0 are tc filters on usb0 and mirred
# actions that hold usb0's device. A usb0 made again, by a gadget set up
# again, is another device: the filters went with the old one, and every
# copy toward the USB host is dropped. A board has also shown the relay
# stalled after usb0 dropped and came back ("tc mirred to Houston: device
# usb0 is down"), until a stop and a start. So when usb0 is back, up with a
# carrier, after it dropped or as another device, the watcher attaches the
# relay's usb0 half to it again (reattach): every device, filter and mirred
# action that refers to usb0 is made anew. The eth0 half, eth0's filters and
# its promiscuous mode stay as they are. It only reads usb0: the gadget and
# usb0's link are never changed.
# The first carrier, as the USB host first connects, is no drop.
watch() {
    echo "$$" > "$STATE/watch.pid"
    dropped=0 failed=0
    while [ "$(cat "$STATE/wanted" 2>/dev/null)" = 1 ]; do
        now=$(usb0_state)
        IFS= read -r attached 2>/dev/null < "$STATE/usb0.ifindex" || attached=
        case "$now" in
        *" up")
            if [ "${now% up}" != "$attached" ] || [ "$dropped" = 1 ]; then
                # a shell of its own: start's errors stop it (set -e)
                if sh "$SELF" reattach < /dev/null > /dev/null 2>&1; then
                    "$LOGGER" -t control-relay -p daemon.notice \
                        "usb0 back (ifindex ${now% up}): the relay attached to it again" 2>/dev/null || true
                    dropped=0 failed=0
                else
                    [ $((failed % 60)) -ne 0 ] || "$LOGGER" -t control-relay -p daemon.err \
                        "usb0 back (ifindex ${now% up}): the relay not attached to it again (control-relay.sh reattach), retried every ${WATCH_S} s" 2>/dev/null || true
                    failed=$((failed + 1))
                fi
            fi
            [ "$failed" -ne 0 ] || seen_up=1 ;;
        *) [ "${seen_up:-0}" = 0 ] || dropped=1 ;;
        esac
        sleep "$WATCH_S"
    done
    rm -f "$STATE/watch.pid"
}
watcher() { # the PID of the watcher that runs, if one does
    IFS= read -r pid 2>/dev/null < "$STATE/watch.pid" || return 1
    case "$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null)" in
    *control-relay.sh*watch*) echo "$pid" ;;
    *) return 1 ;;
    esac
}
watch_start() {
    echo 1 > "$STATE/wanted"
    ! watcher > /dev/null || return 0
    # no descriptor of the caller's kept: rcS's step returns
    sh "$SELF" watch < /dev/null > /dev/null 2>&1 &
}
# The watcher ends at its next look; one in the middle of attaching the relay
# again finishes first, so the stop after this one is the last.
unwatch() {
    [ -d "$STATE" ] || return 0
    echo 0 > "$STATE/wanted"
    pid=$(watcher) || return 0
    i=$((WATCH_S * 10 + 50))
    while [ "$i" -gt 0 ] && kill -0 "$pid" 2>/dev/null; do
        usleep 100000 2>/dev/null || sleep 0.1
        i=$((i - 1))
    done
    ! kill -0 "$pid" 2>/dev/null || kill "$pid"
}
status() {
    if pid=$(watcher); then echo "control-relay: usb0 watched (PID $pid): $(usb0_state)"; else echo "control-relay: usb0 not watched"; fi
    ip -d link show cr-br
    nft list table bridge control_relay
    for dev in eth0 usb0 cr-e cr-u cr-u.0; do
        tc -s filter show dev "$dev" ingress
        tc -s filter show dev "$dev" egress
    done
}
case "${1:-status}" in
start) start; watch_start;;
stop) unwatch; stop;;
status) status;;
watch) watch;;
reattach) reattach;; # the watcher's
*) fail "usage: $0 {start|stop|status|watch}";;
esac
