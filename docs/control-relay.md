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
| Filters | `br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/control-relay-avdecc.bpf` and `control-relay.nft` beside it |
| Startup script | `br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/control-relay.sh` |
| Host tests | `validation/control-relay/` |

The entity stays visible on USB without an Ethernet link. This holds since 3.96.1.

See [Local entity visibility on USB](usb-entity-visibility.md).
