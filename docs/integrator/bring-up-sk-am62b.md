# SK-AM62B-P1 bring-up checklist

> **NOT validated on SK-AM62B-P1 hardware.** Each command below is from this tree. Expected results come from the PocketBeagle 2 release.

Do the steps in order.

Stop at the first step that fails.

## Before the first boot

| # | Step | Verify with | Expect | Source |
|---|---|---|---|---|
| 1 | Apply the changes of the [porting page](porting-sk-am62b.md#what-must-change) | `git diff --stat` | defconfig, overlay, tree, RAUC files changed | [porting page](porting-sk-am62b.md) |
| 2 | Build the tree and check it | `res/tdm8-pb2/check-ethcap-dtb.sh` adapted to the SK tree | exit 0 | [check script](../../res/tdm8-pb2/check-ethcap-dtb.sh) |
| 3 | Set the boot switches for microSD | the board's DIP switches | SD boot selected | [SPRUJ40F](https://www.ti.com/lit/ug/spruj40/spruj40.pdf) 2.1.6.16.2 |
| 3a | Boot the bridge tree | `SK_DEFAULT_LABEL=usb ./build-tdm8-uac2-sk.sh image`, or pick `usb` at the extlinux menu | `cat /proc/device-tree/model` names the USB-to-Milan bridge | [SK build script](../../build-tdm8-uac2-sk.sh) |

## On the board

Log in on `ttyS2`, the XDS110 USB port.

| # | Invariant or item | Verify with | Expect | Source |
|---|---|---|---|---|
| 4 | Image version | `grep VERSION_ID /etc/os-release` | the content of `VERSION` | [`version.py`](../../tools/version.py#L31) |
| 5 | Four cores up | `nproc` | `4` | [`S99bootgood`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S99bootgood) |
| 6 | Strict CPSW tree | `ls /proc/device-tree/bus@f0000/ethernet@8000000/ti,tx-dma-strict-priority` | the file exists | [`S95avb`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L31) |
| 7 | One AVB port | `ls /sys/class/net` | `eth0`, `usb0`, `lo`, no `eth1` | [`0037` port check](../../res/tdm8-pb2/ethcap-patches/0037-am65-cpsw-hold-strict-port-until-policy-admission.patch#L426) |
| 8 | Port admitted | `/usr/sbin/avb-shaper.sh admitted && echo admitted` | `admitted` | [`avb-shaper.sh`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-shaper.sh#L553) |
| 9 | Strict order | `check-prio.sh`, copied from `validation/pb2-tsn/` | every check passes | [`check-prio.sh`](../../validation/pb2-tsn/check-prio.sh), [Traffic priority](../traffic-priority.md#verification) |
| 10 | CBS on class A only | `tc qdisc show dev eth0` and `/usr/sbin/avb-shaper.sh verify` | one `cbs` qdisc, verify exits 0 | [`avb-shaper.sh`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-shaper.sh#L553) |
| 11 | PAUSE and EEE off | `/usr/sbin/avb-link.sh check` | exit 0 | [Link policy](../link-policy.md) |
| 12 | usb0 cap | `cat /sys/kernel/config/usb_gadget/g/functions/ncm.*/bulk_mbps` | `50` | [`tdm8-uac2.sh`](../../br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh#L338) |
| 13 | Diagnostics off | `avb-diag enabled; echo $?` | `1` | [`avb-diag`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-diag) |
| 14 | gPTP running | `milan-dp -g` | `port_state=SLAVE`, then `locked=1` | [`milan_dp.c`](../../milan-linux/src/milan_dp.c#L52) |
| 15 | Bridge daemons | `/etc/init.d/S95avb status` | interrupts, shaper, gPTP and stack sections, no errors | [`S95avb`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S95avb#L188) |
| 15a | Identify key | `cat /proc/bus/input/devices`, then a short SW5 press | a `tps65219-pwrbutton` device; the press blinks LD11 and toggles Identify. Never hold SW5 for 7 s: the PMIC powers the board off | [Identify](../../milan-linux/IDENTIFY.md#sk-am62b-p1-sw5-and-ld11) |
| 15b | Only if 15a sees the device but no press | `i2cget -f -y 0 0x30 0x25`, from i2c-tools (not in the image) | bit 7, `MASK_INT_FOR_PB`, clear; set in the PMIC's NVM, it never interrupts for SW5 | TPS65219 datasheet SLVSGA0D, `MASK_CONFIG` |

Step 9 uses port 2 register addresses by default, the SK bridge's port as the cap's.

## From the USB host

| # | Invariant or item | Verify with | Expect | Source |
|---|---|---|---|---|
| 16 | USB device revision | `lsusb -v -d 1d6b:0104` | `bcdDevice` matches `VERSION` | [Image build](image-build.md#version-to-usb-device-revision) |
| 17 | 32 x 32 audio | the host's audio settings | 32 channels each way | [`AVB_USB_CHANNELS`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env#L145) |
| 18 | Entity under 20 s | stopwatch from power-on to the entity in a controller app | every one of ten boots under 20 s | [release page](https://github.com/kebag-logic/ti-sitara-am65x-bsp/releases/tag/v3.96.39), known issues |
| 19 | Entity without a link | unplug Ethernet, refresh the controller | the entity stays listed | [USB entity visibility](../usb-entity-visibility.md) |

## Update path

| # | Item | Verify with | Expect | Source |
|---|---|---|---|---|
| 20 | Slots known | `rauc status` | two rootfs slots, one booted | [`system.conf`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/rauc/system.conf) |
| 21 | Update and commit | `rauc install <bundle> && reboot`, then `rauc status` | the other slot booted and marked good | [`S99bootgood`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/init.d/S99bootgood) |

## References

| Source |
|---|
| [Porting to SK-AM62B-P1](porting-sk-am62b.md) |
| [Invariants](invariants.md) |
| [Developer guide: classic issues](../developer/classic-issues.md) |
| TI SPRUJ40F, *AM62x SK EVM User's Guide*: [PDF](https://www.ti.com/lit/ug/spruj40/spruj40.pdf) |
| [Release v3.96.39 page](https://github.com/kebag-logic/ti-sitara-am65x-bsp/releases/tag/v3.96.39) |
