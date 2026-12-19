# Bosphorus bridge

The Bosphorus bridge connects USB audio and AVDECC control to Milan Ethernet using PocketBeagle 2 and the Ethernet Cap.

Read [VERSION](../VERSION) for the current release and [CHANGELOG.md](../CHANGELOG.md) for changes. USB provides 24 audio channels in each direction at 48 kHz.

USB channel names follow the AVDECC channel names; a rename reaches USB at the next boot ([USB audio names](usb-names.md)).

The USB network bridge carries AVDECC control only. Ethernet carries gPTP and Milan streams; USB audio uses UAC2.

Traffic order is class A audio and clock reference, gPTP, MRP, AVDECC/MAAP, interactive traffic, then bulk.

Eight transmit queues include a shared class A queue, two reserved queues, and separate control, interactive, and bulk queues. [Queue mapping](traffic-priority.md).

PAUSE and EEE are disabled. The compiled device tree and runtime checks enforce the [link policy](link-policy.md).

## Installation

For an existing compatible A/B installation, copy the downloaded bundle to the board. Verify its checksum before installing:

```sh
sha256sum -c bosphorus-*.raucb.sha256
rauc info bosphorus-*.raucb
rauc install bosphorus-*.raucb
reboot
```

The compatibility identifier remains `pocketbeagle2-am62x`, allowing existing installations to accept updates. Bundle versions and filenames derive from VERSION.

For a new card, use the release SD image with a card of 8 GB or more. Persistent storage grows automatically on first boot.

See [FLASH.md](FLASH.md) for image geometry, verification, and first-boot checks.

Flashing replaces the selected card. Identify the whole card with `lsblk`, unmount its partitions, and substitute its device for `/dev/sdX`:

```sh
sha256sum -c sdcard-*.img.xz.sha256
set -o pipefail
xz -dc sdcard-*.img.xz | sudo dd of=/dev/sdX bs=4M iflag=fullblock conv=fsync status=progress
sync
```

On Windows, verify SHA-256 using `Get-FileHash`, then flash and validate the compressed image with a compatible imaging application.

## First boot

Log in as `root` with password `root`, then run `passwd`; repeat it after each update ([Image build: root login](integrator/image-build.md#root-login)). Ethernet uses DHCP. USB has no configured IP address; AVDECC needs none.

First boot creates stable identity and SSH host keys on the persistent partition. See [owner provisioning](owner-provisioning.md) before updating an existing deployment.

The image includes empty persistent storage, without board identity, SSH keys, access grants, or saved journals.

## Known issue

The entity is not visible on the USB host while the Ethernet link is down. Correction is planned for the next patch release.

The EEE device-tree properties are present. The MAAP allocation range is conformant.

See [Windows hosts](windows-hosts.md) for drivers, controller access, and descriptor-cache recovery.

See [Linux hosts](linux-hosts.md) for a stable USB interface name and ping over IPv6 link-local.
