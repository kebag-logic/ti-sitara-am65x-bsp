# USB control bridge

The USB CDC-NCM interface carries AVDECC control. It links a host controller and Ethernet.

The relay copies frames at layer 2, within a budget. It never routes: IP forwarding stays off. Each direction allows 1000 frames/s and 2 Mbit/s.

| Traffic | Crosses the relay |
|---|---|
| ATDECC (ADP, AECP, ACMP) | yes, first: half the budget is its own (filter pref 49152, `control-relay-avdecc.bpf`) |
| IPv4, ARP, IPv6 | yes, copied at layer 2 in the other half, shared with ATDECC past its own (pref 49153, `control-relay.bpf`) |
| gPTP, MRP, SRP, MAAP, AAF, CRF, other EtherTypes | no |
| IPv4, ARP or IPv6 tagged with PCP 2 or 3; any frame with more than two VLAN tags | no |
| Routed IP | no; IP forwarding is off, nothing is routed |
| USB audio | no; it uses the separate UAC2 function |
| Frames to the board's usb0 or eth0 MAC | no; the board's own stack takes them |

`control-relay.nft` admits the same EtherTypes and applies the per-direction budget again. The start script fills its `board` set. See [finding 3](findings/03-relay-board-frames.md).

So the computer's USB interface is a rate-limited layer 2 view of the board's Ethernet network. DHCP offers and router advertisements from that network reach the computer.

The [Linux host kit](linux-hosts.md) makes a Linux computer ignore them. It keeps an IPv6 link-local address on the USB interface.

Over USB, only the board's usb0 IPv6 link-local address answers. The eth0 link-local addresses appear there in the copies, but never answer over USB.

With IPv4 on the USB link (the host kit disables it) and a host route to eth0's IPv4 address via usb0, the board answers it. This is local delivery.

eth0 and usb0 are promiscuous while the relay runs. The relay must hear frames for other stations: the computer's MAC on eth0, Ethernet stations' MACs on usb0.

The board's own stack still ignores frames for other MACs. Promiscuous mode lets the relay copy them; it does not make the board answer them.

| File | Path |
|---|---|
| Filters | `br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/control-relay-avdecc.bpf`, and `control-relay.bpf` and `control-relay.nft` beside it |
| Filter source | `validation/pb2-tsn/prio_bpf.py`, programs `MIRROR_AVDECC` and `MIRROR_SHARED`: see [reading and debugging the filters](traffic-priority.md#reading-and-debugging-the-filters) |
| Startup script | `br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/control-relay.sh` |
| Host tests | `validation/control-relay/` |

The entity stays visible on USB without an Ethernet link. This holds since 3.96.1.

## Interfaces on the board

The relay adds six devices. Each has a description, shown by `ip link` as `alias`, and the link group 49152.

| Interface | What it is |
|---|---|
| `lo` | loopback |
| `eth0` | the AVB Ethernet port |
| `eth0.2@eth0` | the stream VLAN, no address |
| `usb0` | the USB network to the computer, IPv6 link-local |
| `cr-br` | relay: bridge between the Ethernet and USB ends |
| `cr-eth@cr-e`, `cr-e@cr-eth` | relay, Ethernet end: bridge side, and copies from and to eth0 |
| `cr-usb@cr-u`, `cr-u@cr-usb` | relay, USB end: bridge side, and copies from and to usb0 |
| `cr-u.0@cr-u` | relay: takes the VID 0 priority tag off toward usb0 |

The board's own interfaces only:

```text
# ip -br link show group default
lo               UNKNOWN        xx:xx:xx:xx:xx:xx <LOOPBACK,UP,LOWER_UP>
eth0             UP             xx:xx:xx:xx:xx:xx <BROADCAST,MULTICAST,PROMISC,UP,LOWER_UP>
usb0             UP             xx:xx:xx:xx:xx:xx <BROADCAST,MULTICAST,PROMISC,UP,LOWER_UP>
eth0.2@eth0      UP             xx:xx:xx:xx:xx:xx <BROADCAST,MULTICAST,UP,LOWER_UP>
```

The relay's devices, with their descriptions:

```text
# ip link show group 49152
6: cr-br: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc noqueue state UP mode DEFAULT group 49152 qlen 1000
    link/ether xx:xx:xx:xx:xx:xx brd ff:ff:ff:ff:ff:ff
    alias control relay: bridge between the Ethernet and USB ends
7: cr-e@cr-eth: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc noqueue state UP mode DEFAULT group 49152 qlen 1000
    link/ether xx:xx:xx:xx:xx:xx brd ff:ff:ff:ff:ff:ff
    alias control relay: Ethernet end, copies from and to eth0
...
11: cr-u.0@cr-u: ... group 49152 qlen 1000
    alias control relay: USB end, takes the VID 0 priority tag off toward usb0
```

Plain `ip link` still lists all ten. The names stay: scripts and verifiers use them.

## When usb0 comes back

The relay's copies are tc filters on usb0, and mirred actions that hold usb0's device.

Setting the gadget up again makes another usb0: the old filters are gone, and nothing crosses to the USB host.

`control-relay.sh start` leaves a watcher on CPU 0. It reads usb0 every second (`CONTROL_RELAY_WATCH_S`).

When usb0 is back, up with a carrier, after it dropped or as another device, the watcher attaches the relay's usb0 half again. It logs `usb0 back (ifindex N): the relay attached to it again`.

| Half | Made again when usb0 returns |
|---|---|
| usb0: `cr-usb`, `cr-u`, `cr-u.0`, usb0's filters, usb0's promiscuous mode, usb0's MAC in the `board` set | yes |
| eth0: `cr-br`, `cr-eth`, `cr-e`, the nft table, eth0's filters and promiscuous mode | no; a USB replug never touches the AVB port |

If the eth0 half is not whole, the watcher stops and starts the whole relay instead.

Whole means: its devices exist and are up, every eth0 mirror and classifier and the `cr-e` redirect are there, and the nft table matches the policy loaded at start.

eth0's own carrier is not part of it: with no Ethernet cable, a replug still attaches only the usb0 half.

The watcher only reads usb0: it never changes the gadget or usb0's link. The USB host's first connection after the start is no drop. `control-relay.sh stop` ends the watcher.

`validation/control-relay/test_netns.py` drops usb0 and brings it back, both as the same device and as a new one.

During both, it watches `tc monitor` and `ip monitor link`. No event may name eth0; eth0's filters, counters and promiscuous mode must stay as they were.

See [Local entity visibility on USB](usb-entity-visibility.md).
