# USB control bridge

The USB CDC-NCM interface carries AVDECC control between a host controller and Ethernet. The relay accepts ATDECC frames and rejects other traffic.

No gPTP, AAF, CRF, or ordinary IP forwarding crosses this bridge. USB audio uses the separate UAC2 function.

A frame addressed to the board itself, to its usb0 or eth0 MAC address, is never copied across: the board's own stack receives it on the port it arrived on. The start script adds both addresses to the `board` set in `control-relay.nft`.

The filters are in `br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/control-relay-avdecc.bpf` and `control-relay.nft` in that directory.

The startup script is `br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/control-relay.sh`. Host tests are under `validation/control-relay/`.

The entity currently disappears from the USB host when Ethernet has no link. A correction is planned for the next patch release.
