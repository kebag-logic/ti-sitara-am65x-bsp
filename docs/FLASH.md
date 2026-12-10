# Flashing the SD image

The release image works on cards of 8 GB or more. Read [VERSION](../VERSION) for the release number used in filenames.

The expanded image is 4,119,855,104 bytes. Its final partition contains a fresh 256 MiB ext4 filesystem, without deployment material.

The generic MBR disk signature is `0x424f5350` (“BOSP”).

Firmware environment, boot, and both root-slot offsets and sizes remain fixed.

The file system labels are `BOOT`, `rootfs.0`, `rootfs.1` and `data`; their UUIDs are the same on every card of one release ([Image build: factory card](integrator/image-build.md#factory-card)).

| Region | Offset, bytes | Size, bytes |
| --- | ---: | ---: |
| Primary environment | 524288 | 126976 |
| Redundant environment | 786432 | 126976 |
| Boot | 1048576 | 314572800 |
| Root slot A | 630194176 | 1610612736 |
| Root slot B | 2240806912 | 1610612736 |
| Persistent storage | 3851419648 | 268435456 |

## Flash and verify

Verify the downloaded checksum. Identify the whole card using `lsblk`, unmount its partitions, and replace `/dev/sdX` with that card device.

Flashing erases the selected card. Run these commands from the download directory, containing exactly one release image:

```bash
sha256sum -c sdcard-*.img.xz.sha256
set -o pipefail
xz -dc sdcard-*.img.xz | sudo dd of=/dev/sdX bs=4M iflag=fullblock conv=fsync status=progress
sync
```

Reinsert the card and leave its partitions unmounted. Compare the written bytes before first boot:

```bash
set -o pipefail
xz -dc sdcard-*.img.xz | sudo cmp -n 4119855104 - /dev/sdX
```

On Windows, compare `Get-FileHash` output against the checksum file. Flash the compressed image with an imaging application and complete its readback verification.

## First boot

Log in as `root` with password `root`, then run `passwd`.

The new password lives in the booted slot, so repeat it after each update, or use the access keys below.

Ethernet uses DHCP; USB control requires no IP address.

First boot generates stable identity and persistent SSH host keys. [Owner provisioning](owner-provisioning.md) explains overrides and access keys.

`S05growrootfs` expands only persistent storage to the card end, then grows ext4. Both root slots remain unchanged.

Growth requires the persistent partition to be last. A refusal leaves its partition table and filesystem unchanged, without recording completion.

Successful growth records `.growrootfs.done` on persistent storage. Interrupted growth retries automatically; repeated successful boots make no further changes.

Check `df -h` for expanded storage, `rauc status` for the booted slot, and [bridge checks](bosphorus-bridge.md) for network and audio policy.
