# How the image is built

One external tree, a few pinned sources, one version file.

## Build tree

| Piece | Path | Role |
|---|---|---|
| External tree | [`br2-external/`](../../br2-external) (name `KL_AM62X`) | Buildroot packages, configs, overlays |
| Defconfig | [`bb_pocketbeagle2_avb_defconfig`](../../br2-external/configs/bb_pocketbeagle2_avb_defconfig) | every package of the bridge image |
| Overlays | [`board/common`](../../br2-external/board/common/rootfs-overlay) then [`board/bb-pocketbeagle2`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay) | init scripts, `avb.env`, tools |
| Post-build | [`post-build.sh`](../../br2-external/board/bb-pocketbeagle2/post-build.sh#L120) | modules, executable bits, version stamp |
| Build script | [`build-tdm8-uac2-pb2.sh`](../../build-tdm8-uac2-pb2.sh#L2) | kernel, bootloader, `abcard`, `bundle` actions |

Release builds use `./build-tdm8-uac2-pb2.sh bundle`.

See [Versioning](../versioning.md) and [Buildroot external tree](../build/buildroot.md).

## Packages this tree adds

| Package | Installs | Pinned by |
|---|---|---|
| [`flexptp-gptp`](../../br2-external/package/flexptp-gptp/flexptp-gptp.mk) | `flexptpd`, `flexptpd-status` | [`flexptp.pin`](../../br2-external/package/flexptp-gptp/flexptp.pin), no local patches |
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
| The pin is the fork's gptp head; no local patches | [`flexptp-gptp.mk`](../../br2-external/package/flexptp-gptp/flexptp-gptp.mk) |

## Kernel patches

| Set | Path | Notable patches |
|---|---|---|
| CPSW for the Ethernet Cap | [`ethcap-patches/`](../../res/tdm8-pb2/ethcap-patches) | `0011` CBS offload, `0026` strict DMA bins, `0037` admission gate, `0038` boot training |
| USB network | [`ncm-patches/`](../../res/tdm8-pb2/ncm-patches/0004-usb-gadget-ncm-pace-bulk-requests.patch) | `0004` paces bulk requests, at most 50 Mbit/s |
| USB audio | [`uac2-patches/`](../../res/tdm8-pb2/uac2-patches) | channel counts, completion diagnostics |

The kernel command line isolates CPUs 1 to 3.

See `PB2_ETHCAP_APPEND` in [`build-tdm8-uac2-pb2.sh`](../../build-tdm8-uac2-pb2.sh#L141).

## Boot path and A/B slots

![Boot path: ROM, SPL stages, U-Boot, bootchooser, slots](../diagrams/boot-rauc.svg)

*Figure 1. Boot chain and the slot choice.*

| Stage | What happens | Source |
|---|---|---|
| ROM to `tiboot3.bin` | R5 SPL starts | [Boot flow](../build/boot-flow.md) |
| `tispl.bin` | TF-A, OP-TEE, then the A53 SPL | [Boot flow](../build/boot-flow.md) |
| `u-boot.img` | runs the bootchooser script | [`pb2-boot.cmd.in`](../../res/ab/pb2-boot.cmd.in) |
| Bootchooser | first slot in `BOOT_ORDER` with attempts left | [`pb2-boot.cmd.in`](../../res/ab/pb2-boot.cmd.in#L34) |
| Slots | A is `mmcblk1p2`, B is `mmcblk1p3` | [`system.conf`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/rauc/system.conf) |
| Bootloader slot | `boot-mbr-switch`, one sector write | [`system.conf`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/rauc/system.conf) |
| Health | `S99bootgood` runs `rauc status mark-good` | [`S99bootgood`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S99bootgood) |
| Unhealthy boot | `S04watchdog` reboots; three attempts, then the other slot | [`S99bootgood`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S99bootgood) |

## Signing

| Item | Value | Source |
|---|---|---|
| Bundle command | `rauc bundle --cert --key` | [`build-tdm8-uac2-pb2.sh`](../../build-tdm8-uac2-pb2.sh#L781) |
| Default certificate | `res/rauc/rauc-dev.cert.pem` | [`RAUC_CERT`](../../build-tdm8-uac2-pb2.sh#L560) |
| Default key | `res/rauc/rauc-dev.key.pem`, not in the repository | [`RAUC_KEY`](../../build-tdm8-uac2-pb2.sh#L560) |
| Board keyring | `/etc/rauc/keyring.pem` | [`system.conf`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/rauc/system.conf) |
| No RTC on the board | the signing time is used for validity | [`use-bundle-signing-time`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/rauc/system.conf) |

Set `RAUC_CERT` and `RAUC_KEY` to your own pair.

Then ship the matching `keyring.pem` in the overlay.

## Version to USB device revision

| Step | Result | Source |
|---|---|---|
| `VERSION` holds `MAJOR.MINOR.PATCH` | for example `3.96.39` | [`VERSION`](../../VERSION), [Versioning](../versioning.md) |
| `tools/version.py stamp` | writes `VERSION_ID` into `/etc/os-release` | [`version.py`](../../tools/version.py#L27), [`post-build.sh`](../../br2-external/board/bb-pocketbeagle2/post-build.sh#L120) |
| `usb-bcd-device` | packs MINOR and PATCH as `0xMMPP` | [`usb-bcd-device`](../../br2-external/board/common/rootfs-overlay/usr/sbin/usb-bcd-device) |
| The gadget script | writes it to `bcdDevice` | [`tdm8-uac2.sh`](../../br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh#L258) |
| Hosts see | `0x9639` for 3.96.39 | [release v3.96.39](https://github.com/kebag-logic/ti-sitara-am65x-bsp/releases/tag/v3.96.39) |

A changed `bcdDevice` makes hosts reload the audio configuration.

## References

| Source |
|---|
| [Versioning](../versioning.md) |
| [Boot flow](../build/boot-flow.md) |
| [A/B updates and recovery design](../build/safe-update.md) |
| [Owner provisioning](../owner-provisioning.md) |
| [Release v3.96.39 page](https://github.com/kebag-logic/ti-sitara-am65x-bsp/releases/tag/v3.96.39) |
