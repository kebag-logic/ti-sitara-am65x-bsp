# USB control bridge

The USB CDC-NCM interface carries AVDECC control. It links a host controller and Ethernet.

| Traffic | Crosses the relay |
|---|---|
| ATDECC | yes |
| gPTP, AAF, CRF | no |
| Ordinary IP forwarding | no |
| USB audio | no; it uses the separate UAC2 function |
| Frames to the board's usb0 or eth0 MAC | no; the board's own stack takes them |

The start script fills the `board` set in `control-relay.nft`. See [finding 3](findings/03-relay-board-frames.md).

| File | Path |
|---|---|
| Filters | `br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/control-relay-avdecc.bpf`, and `control-relay.bpf` and `control-relay.nft` beside it |
| Filter source | `validation/pb2-tsn/prio_bpf.py`, programs `MIRROR_AVDECC` and `MIRROR_SHARED`: see [reading and debugging the filters](traffic-priority.md#reading-and-debugging-the-filters) |
| Startup script | `br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/control-relay.sh` |
| Host tests | `validation/control-relay/` |

The entity stays visible on USB without an Ethernet link. This holds since 3.96.1.

## When usb0 comes back

The relay's copies are tc filters on usb0, and mirred actions that hold usb0's device.

Setting the gadget up again makes another usb0: the old filters are gone, and nothing crosses to the USB host.

`control-relay.sh start` leaves a watcher on CPU 0. It reads usb0 every second (`CONTROL_RELAY_WATCH_S`).

When usb0 is back, up with a carrier, after it dropped or as another device, the watcher stops and starts the relay again. It logs `usb0 back (ifindex N): the relay attached to it again`.

The watcher only reads usb0: it never changes the gadget or usb0's link. The USB host's first connection after the start is no drop. `control-relay.sh stop` ends the watcher.

`validation/control-relay/test_netns.py` drops usb0 and brings it back, both as the same device and as a new one.

See [Local entity visibility on USB](usb-entity-visibility.md).
