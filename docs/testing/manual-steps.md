# Remaining manual steps (physical access — do these later)

Historical guide: versions, deployment state, and validation claims below describe the original setup. Recheck them against your checkout and hardware before use.

Run repository commands from the repository root. Replace [uppercase placeholders](../README.md#placeholders) with your own configuration; recorded observations are not new validation.

Everything build/verify/document is done and committed. The steps below are the only ones that need you at the bench (a card reader, the board, or the boot switch).

Design detail is in [A/B updates and recovery design](../build/safe-update.md); recovery in [U-Boot build and recovery](../build/uboot.md) + `dfu-recover.sh`.

Why a reflash is needed at all: the board's **current SD bootloader predates P0** (running `u-boot 2026.04-...g186fd234`, no persistent env / no bootchooser) and its rootfs is the old clone (no rauc).

The A/B image below carries the **P0 bootloader** (persistent redundant env + bootcount + `boot.scr` bootchooser) and the **rauc rootfs** in both slots.

Once it is flashed, the rest is remote and safe.

---

## 0. First on-bench test (2026-06-16): bugs found + fixed — RE-FLASH the new image

The first `./validate-ab.sh` exposed real bugs, all now fixed in the rebuilt
`spare-am62x-ab.img` + `myir-am62x-bundle.raucb` (re-`dd` the card; the failover itself worked —
it did end up on slot B):

- **Kernel modules didn't load** — staged under `/lib/modules/7.1.0-dirty` but the Image's `uname` is `7.1.0`, so `modprobe` found nothing → no usb0 gadget.

  (eth1 survived: cpsw is built-in.) Fixed: the build scripts derive the release from the Image and install modules there.
- **`/bin/bash` was missing** — `BR2_PACKAGE_BASH` is silently dropped without
  `BR2_PACKAGE_BUSYBOX_SHOW_OTHERS`, so the `#!/bin/bash` gadget scripts failed at boot. Fixed:
  enabled bash + switched the boot scripts to `#!/bin/sh`.
- **No serial console login** — getty ran on `ttyS7`, but the console is `ttyS2`. Fixed
  (`BR2_TARGET_GENERIC_GETTY_PORT=ttyS2`) → you now get a root login on CONSOLE_HOST's serial.
- **Bootchooser drained a good slot** — `boot.cmd` decrements `BOOT_x_LEFT` every boot but only
  `rauc status mark-good` resets it, and nothing ran it (and `S99bootgood` checked the wrong
  `fw_setenv` path). Fixed: `S99bootgood` runs `rauc status mark-good` on every healthy boot.
- **Reboot looked "hung"/unreachable** — it actually rebooted, but eth1's MAC randomizes each boot (no MAC in the DT) so the jump host's ARP went stale.

  Fixed: `validate-ab.sh` flushes `JUMP_HOST`'s ARP each retry. Cleaner follow-up: pin a stable MAC in the U-Boot env.

If the board is unreachable and flooding its console, power it down completely. USB-C/debug cables back-feed the SoC, making a partial power pull ineffective.

Pull main power **and** USB, watch the **heartbeat LED go dark**, wait ~5 s, repower. The board's CH342 serial re-enumerates to a new `/dev/ttyACM*` each cycle — use the stable path `/dev/serial/by-id/ADAPTER*-if00`.

With the getty fix you also get a serial root login (ttyS2) to debug without the network.

---

## 1. Finish P2b — RAUC A↔B failover  (≈10 min, then fully validated)

The rauc rootfs reproduces the board's reachability: `eth1` is static `ETH1_ADDRESS` — the `ssh TARGET` path (`ssh -J JUMP_HOST root@ETH1_ADDRESS`) — with your `USER1@HOST1` + `USER2@HOST2` keys in `/root/.ssh/authorized_keys`. It also brings up `usb0 = USB0_ADDRESS` (composite UAC2+ECM USB gadget) as a second link.

A bare Buildroot rootfs boots unreachable without these, so they were added to the overlay.

1. **Flash the A/B card** (dev host; microSD in a reader — find it with `lsblk`):
   ```sh
   sudo dd if=res/spare-sd/spare-am62x-ab.img of=/dev/sdX bs=4M conv=fsync status=progress; sync
   ```
2. **Boot it:** put the card in the board, boot switch = **SD (B4 OFF)**, power on. It boots
   slot A (`mmcblk1p2`). Give it ~30 s for `usb0` to come up.
3. **Sanity check** (dev host):
   ```sh
   ssh TARGET 'rauc status; rauc --version; pipewire --version; uname -r'
   ```
4. **Validate failover** (dev host):
   ```sh
   ./validate-ab.sh           # installs the bundle to slot B, reboots, confirms switch, marks good
   ```
   Expect `SLOT SWITCHED A -> B` then `PASS` (the slot is read from `rauc status`). The previous
   slot stays as the fallback, so this is safe.
5. **Optional rollback test:** `rauc install` a deliberately-broken bundle to the inactive
   slot, reboot, and confirm the boot-loop reverts to the good slot (then `mark-good` the good one).

---

## 2. P3 — FWU firmware A/B  (built, NOT flashed — brick risk)

The FWU U-Boot is built at `u-boot-official/out_fwu/a53/` (separate from the validated
`out_myir`). Flashing `tiboot3`/`tispl` can brick the board, so:

1. **Arm DFU recovery first:** board USB-C → CONSOLE_HOST, then on the dev host `./dfu-recover.sh host-setup`.
2. The bank layout and `dfu_string` offsets in `board/myir/myc_am62x/som.c` are starting points. Validate on a spare card, never the only working one.

   Raw eMMC `boot0`/`boot1` are the intended firmware-A/B location, avoiding the SD-FAT issue.
3. **Recover a bad flash:** boot switch **B4 ON (USB-DFU)**, `./dfu-recover.sh recover`, then B4 OFF.

---

## 3. P4 — eMMC-primary field layout  (boot-switch + eMMC flash)

Board eMMC = `mmcblk0` (8 GB, `boot0`/`boot1` = 31 MB HW boot partitions; currently factory
layout, not booted).

1. **Boot switch → eMMC/MMC1** (DEVSTAT bootmode `0x09`, nibble `1001`) — confirm exact switch
   positions against the MYIR table.
2. **Flash eMMC:** bootloaders to `boot0` raw (`echo 0 > /sys/block/mmcblk0boot0/force_ro` then
   `dd`), rootfs A/B to the user area; select the active boot partition with `mmc bootpart enable`.
3. Keep the **SD as the golden recovery** (switch back to SD to recover).

---

## Recovery (always available)

- **Serial console:** CONSOLE_HOST `/dev/ttyACM0`, 115200 8N1.
- **USB-DFU brick recovery:** B4 ON + `./dfu-recover.sh recover`.
- **A/B safety net:** the bootchooser (`bootcount`/`BOOT_ORDER`) auto-reverts a failed slot to
  the previous good one, so a bad rootfs/kernel update never strands the board.
