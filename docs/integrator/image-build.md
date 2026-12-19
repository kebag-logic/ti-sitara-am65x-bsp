# How the image is built

One external tree, a few pinned sources, one version file.

## Build tree

| Piece | Path | Role |
|---|---|---|
| External tree | [`br2-external/`](../../br2-external) (name `KL_AM62X`) | Buildroot packages, configs, overlays |
| Defconfig | [`bb_pocketbeagle2_avb_defconfig`](../../br2-external/configs/bb_pocketbeagle2_avb_defconfig) | every package of the bridge image |
| Overlays | [`board/common`](../../br2-external/board/common/rootfs-overlay) then [`board/bb-pocketbeagle2`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay) | init scripts, `avb.env`, tools |
| Post-build | [`post-build.sh`](../../br2-external/board/bb-pocketbeagle2/post-build.sh) | modules, executable bits, version stamp |
| Build script | [`build-tdm8-uac2-pb2.sh`](../../build-tdm8-uac2-pb2.sh#L2) | kernel, bootloader, `abcard`, `bundle`, `bootdir` actions |

Release builds run the top-level `Makefile`'s steps; `make help` lists them. [Rebuilding a release from its tag](../build/reproducible-build.md) gives the commands, and a release rebuilds byte for byte from its tag.

See [Versioning](../versioning.md) and [Buildroot external tree](../build/buildroot.md).

## Packages this tree adds

| Package | Installs | Pinned by |
|---|---|---|
| [`flexptp-gptp`](../../br2-external/package/flexptp-gptp/flexptp-gptp.mk) | `flexptpd`, `flexptpd-status` | [`flexptp.pin`](../../br2-external/package/flexptp-gptp/flexptp.pin), and the [patches](#flexptp-patches) beside it |
| [`milan-bridge`](../../br2-external/package/milan-bridge/milan-bridge.mk) | `milan-ctrld`, `milan-mediad`, `milan-dp`, `milan-bridge.sh` | [`milan-fpga.pin`](../../milan-linux/milan-fpga.pin) |
| [`milan-fpga-src`](../../br2-external/package/milan-fpga-src/milan-fpga-src.mk) | milan-fpga sources, tsn-c-stack, lwSRP | [`milan-fpga.pin`](../../milan-linux/milan-fpga.pin), sha256 checked |
| [`milan-obs`](../../milan-obs/README.md) | PRU and M4F observer, off by default | this repository |
| [`pru-binutils`](../../br2-external/package/pru-binutils/pru-binutils.mk) | the PRU assembler, host only | its hash file |

The defconfig also selects RAUC, nftables, ethtool, iperf3 and rt-tests.

See the [defconfig](../../br2-external/configs/bb_pocketbeagle2_avb_defconfig) for the full list.

## The flexPTP pin

| Rule | Source |
|---|---|
| `FLEXPTP_REPO` and `FLEXPTP_REV` name the fork revision | [`flexptp.pin`](../../br2-external/package/flexptp-gptp/flexptp.pin) |
| Moving the pin is a reviewed change | [`flexptp.pin`](../../br2-external/package/flexptp-gptp/flexptp.pin) comment |
| Rerun the fork's conformance suite at the new pin | [`flexptp.pin`](../../br2-external/package/flexptp-gptp/flexptp.pin), [suite README](https://github.com/kebag-logic/flexPTP/blob/a5abe9d953ce4e17b974e1460eadcf5ea7ce7fe5/tests/conformance/README.md) |
| A local tree: `FLEXPTP_GPTP_OVERRIDE_SRCDIR` in `local.mk` | [`flexptp-gptp.mk`](../../br2-external/package/flexptp-gptp/flexptp-gptp.mk) |
| Buildroot applies the package's patches on the pin, in name order; an override tree gets none | [`flexptp-gptp/`](../../br2-external/package/flexptp-gptp) |

## flexPTP patches

The numbers continue the series the fork took in when the pin moved to its gptp head (0001 to 0032).

| Patch | What it changes |
|---|---|
| `0033-servo-skew-variance` | the Kalman servo's skew process variance is 1E-11, not 1E-12, so the servo follows the PHC's frequency as board power changes it. Four loaded cores moved it 135 to 195 ppb in 10 s; the time error peaked at 94 to 119 ns, past the 100 ns lock limit. Replayed, those five onsets peak at 51 to 66 ns and stay locked. [`test_flexptp.py`](../../tools/test_flexptp.py) checks it |
| `0034-servo-variance-commands` | `ptp servo st`, `sg` and `stm` compare their argument with `default`; they appended to it, so any argument aborted flexptpd, also from its configuration file. `stm default` restores the start value. The fork's `tests/linux/test_servo_cli.c` checks it |
| `0035-servo-anti-windup` | the core keeps the tuning within the PHC's frequency limit (`max_adj`) and tells the Kalman servo the tuning the clock took. A new grandmaster a few ms off is slewed at the limit; patch 0036 steps to one more than 100 us off. On the first Sync after a grandmaster change, if its time moved past 1 us, the servo starts afresh, keeping the tuning. No overshoot past 1 us in the host cases tested ([finding 9](../findings/09-servo-windup.md)); other orderings: [#83](https://github.com/kebag-logic/ti-sitara-am65x-bsp/issues/83). The fork's `tests/linux/test_servo_windup.c` checks it; [`test_flexptp.py`](../../tools/test_flexptp.py) prints its lines |
| `0036-servo-step-on-grandmaster-change` | a new grandmaster more than 100 us off is stepped to, once, instead of slewed (12 ms took 26 to 29 s). The servo starts afresh, keeping the tuning. Eight Syncs within 100 us end the wait for a step. Up to 100 us, and for the same grandmaster, nothing changes. `ptp gmstep NS` sets the threshold, 0 turns it off ([finding 9](../findings/09-servo-windup.md#a-step-onto-a-new-grandmaster)). The fork's `tests/linux/test_servo_windup.c` and `test_gmstep_cli.c` check it |

## Kernel patches

| Set | Path | Notable patches |
|---|---|---|
| CPSW for the Ethernet Cap | [`ethcap-patches/`](../../res/tdm8-pb2/ethcap-patches) | `0011` CBS offload, `0026` strict DMA bins, `0037` admission gate, `0038` boot training |
| USB network | [`ncm-patches/`](../../res/tdm8-pb2/ncm-patches/0004-usb-gadget-ncm-pace-bulk-requests.patch) | `0004` paces bulk requests, at most 50 Mbit/s |
| USB audio | [`uac2-patches/`](../../res/tdm8-pb2/uac2-patches) | channel counts, completion diagnostics |

The kernel command line isolates CPUs 1 to 3.

See `PB2_ETHCAP_APPEND` in [`build-tdm8-uac2-pb2.sh`](../../build-tdm8-uac2-pb2.sh#L144).

## Boot path and A/B slots

![Boot path: ROM, SPL stages, U-Boot, bootchooser, slots](../diagrams/boot-rauc.svg)

*Figure 1. Boot chain and the slot choice.*

| Stage | What happens | Source |
|---|---|---|
| ROM to `tiboot3.bin` | R5 SPL starts | [Boot flow](../build/boot-flow.md) |
| `tispl.bin` | TF-A, OP-TEE, then the A53 SPL | [Boot flow](../build/boot-flow.md) |
| `u-boot.img` | runs the bootchooser script | [`pb2-boot.cmd.in`](../../res/ab/pb2-boot.cmd.in) |
| Bootchooser | first slot in `BOOT_ORDER` with attempts left | [`pb2-boot.cmd.in`](../../res/ab/pb2-boot.cmd.in#L99) |
| No stored environment | U-Boot started on its built-in one: read both stored copies once more; only if neither holds `BOOT_ORDER`, write defaults and boot A | [`pb2-boot.cmd.in`](../../res/ab/pb2-boot.cmd.in#L47) |
| Slots | A is `mmcblk1p2`, B is `mmcblk1p3` | [`system.conf`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/rauc/system.conf) |
| Bootloader slot | `boot-mbr-switch`, one sector write | [`system.conf`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/rauc/system.conf) |
| Health | `S99bootgood` runs `rauc status mark-good` | [`S99bootgood`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S99bootgood) |
| Unhealthy boot | `S04watchdog` reboots; three attempts, then the other slot | [`S99bootgood`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S99bootgood) |

## Factory card

![Factory card: environments, boot FAT, root slots A and B, persistent storage](../diagrams/factory-card.svg)

*Figure 2. The factory card, from [`layout.json`](../../res/sdcard/layout.json).*

| Part | Device | Label | Content | Source |
|---|---|---|---|---|
| U-Boot environment | raw, at 512 KiB and 768 KiB | | two redundant copies | [Flashing the SD image](../FLASH.md) |
| Boot | `mmcblk1p1`, FAT, 300 MiB | `BOOT` | `tiboot3.bin`, `tispl.bin`, `u-boot.img`, `boot.scr` | [`build-sdcard.py`](../../res/sdcard/build-sdcard.py#L145), [`bootdir`](../../build-tdm8-uac2-pb2.sh#L560) |
| Root slot A | `mmcblk1p2`, ext4, 1.5 GiB | `rootfs.0` | the release's root | [`system.conf`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/rauc/system.conf) |
| Root slot B | `mmcblk1p3`, ext4, 1.5 GiB | `rootfs.1` | the same root on a new card | [`system.conf`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/rauc/system.conf) |
| Persistent storage | `mmcblk1p4`, ext4, 256 MiB | `data` | empty; identity, SSH host keys and settings after first boot | [Owner provisioning](../owner-provisioning.md) |

`build-sdcard.py` derives every file system UUID from the image name, so all cards of one release are identical ([`build-sdcard.py`](../../res/sdcard/build-sdcard.py#L141)). An update writes only the slot not booted.

The three loaders come from outside this tree and are pinned by hash: `bootdir` copies them only if they match [`pb2-loaders.sha256`](../../res/sdcard/pb2-loaders.sha256).

`bootdir` makes `boot.scr` from [`pb2-boot.cmd.in`](../../res/ab/pb2-boot.cmd.in) with Buildroot's `mkimage`, so the tag rebuilds it ([Rebuilding a release](../build/reproducible-build.md)).

## Root login

| Item | Value | Source |
|---|---|---|
| User and password | `root` / `root`, on the serial console and over ssh | [defconfig](../../br2-external/configs/bb_pocketbeagle2_avb_defconfig#L14) |
| Stored as | a SHA-256 crypt hash with a fixed salt, so the build repeats | [defconfig](../../br2-external/configs/bb_pocketbeagle2_avb_defconfig#L14) |
| A changed password | lives in the booted slot's `/etc/shadow`; an update installs a new slot with `root` again | [`system.conf`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/rauc/system.conf), [Owner provisioning](../owner-provisioning.md) |

Prefer keys in `etc/ssh/authorized_keys` on the persistent partition: they survive updates.

## Signing

| Item | Value | Source |
|---|---|---|
| Bundle command | `rauc bundle --cert --key` | [`build-tdm8-uac2-pb2.sh`](../../build-tdm8-uac2-pb2.sh#L884) |
| Default certificate | `res/rauc/rauc-dev.cert.pem` | [`RAUC_CERT`](../../build-tdm8-uac2-pb2.sh#L513) |
| Default key | `res/rauc/rauc-dev.key.pem`, not in the repository | [`RAUC_KEY`](../../build-tdm8-uac2-pb2.sh#L513) |
| Board keyring | `/etc/rauc/keyring.pem` | [`system.conf`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/rauc/system.conf) |
| No RTC on the board | the signing time is used for validity | [`use-bundle-signing-time`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/rauc/system.conf) |

Set `RAUC_CERT` and `RAUC_KEY` to your own pair.

Then ship the matching `keyring.pem` in the overlay.

## Version to USB device revision

| Step | Result | Source |
|---|---|---|
| `VERSION` holds `MAJOR.MINOR.PATCH` | for example `4.0.0` | [`VERSION`](../../VERSION), [Versioning](../versioning.md) |
| `tools/version.py stamp` | writes `VERSION_ID` into `/etc/os-release` | [`version.py`](../../tools/version.py#L48), [`post-build.sh`](../../br2-external/board/bb-pocketbeagle2/post-build.sh#L108) |
| `usb-bcd-device` | packs 3.x as `0xMMPP` (MINOR, PATCH) and 4.x as `0xAMPP` (MAJOR, MINOR, PATCH) | [`usb-bcd-device`](../../br2-external/board/common/rootfs-overlay/usr/sbin/usb-bcd-device) |
| The gadget script | writes it to `bcdDevice` | [`tdm8-uac2.sh`](../../br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh#L259) |
| Hosts see | `0x4000` for 4.0.0, `0x9642` for 3.96.42 | [Versioning: USB device revision](../versioning.md#usb-device-revision) |

A changed `bcdDevice` makes hosts reload the audio configuration. The build refuses a 4.x version the packing cannot hold ([`version.py`](../../tools/version.py#L25)).

## References

| Source |
|---|
| [Versioning](../versioning.md) |
| [Boot flow](../build/boot-flow.md) |
| [A/B updates and recovery design](../build/safe-update.md) |
| [Owner provisioning](../owner-provisioning.md) |
| [Rebuilding a release from its tag](../build/reproducible-build.md) |
| [Latest release page](https://github.com/kebag-logic/ti-sitara-am65x-bsp/releases/latest) |
