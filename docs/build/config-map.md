# Configuration map

This page lists every knob that changes a build or a booted board.

For each knob it gives the file that sets it, the code that reads it and when a change takes effect.

There are three layers. Board facts live in `boards/<board>.conf`. Build scripts take environment variables. A booted board reads `/etc/tdm8/tdm8.env`.

## Board facts: boards/*.conf

One file per board: [`pb2.conf`](../../boards/pb2.conf), [`sk.conf`](../../boards/sk.conf) and [`myir.conf`](../../boards/myir.conf). Each holds plain `NAME=VALUE` lines, with paths relative to the BSP.

A fact lives in its board's file and nowhere else. [`check-board-confs.sh`](../../tools/check-board-confs.sh) holds that in `tools/local-ci.sh`.

It fails on a missing key, on a line that would run a command, and on a value copied into a build script.

A script that needs one value of another board's file reads it with [`tools/board-conf.sh`](../../tools/board-conf.sh) `BOARD NAME`.

| Key | What it is | Read by | Takes effect |
|---|---|---|---|
| `UBOOT_TREE` | the U-Boot tree the board builds from: `u-boot-pb` or `u-boot-official` | `build.sh`, the PB2 and SK scripts' `bootloader` check, the MYIR card and flash scripts | next `./build.sh BOARD` |
| `UBOOT_OUT` | the loaders' output folder, `UBOOT_TREE/out_UBOOT_OUT` | the same | next `./build.sh BOARD` |
| `UBOOT_R5_CONFIG`, `UBOOT_A53_CONFIG` | the R5 and A53 U-Boot defconfigs | `build.sh`; `res/uboot/pb2-ab-env.sh` patches the A53 one | next `./build.sh BOARD` |
| `UBOOT_R5_DFU_CONFIG` | the R5 defconfig plus the USB DFU fragment | `dfu-recover.sh` (MYIR) | next `dfu-recover.sh build` |
| `LOADER_TREES` | where TF-A, OP-TEE and the TI firmware come from; empty means `fetch.sh`'s own trees | `build.sh` | next `./build.sh BOARD` |
| `UBOOT_VARIANT` | the security variant the `bootloader` check expects (`hs-fs`) | `build-tdm8-uac2-pb2.sh`, `build-tdm8-uac2-sk.sh` | next `bootloader` phase |
| `STAGE_DIR` | where the kernel's `build` phase stages its modules | the `build-tdm8-uac2*.sh` scripts, each board's `post-build.sh` | next kernel `build`, next Buildroot run |
| `DTB_DIR` | where the `dtb` phase writes the board's device trees | the `build-tdm8-uac2*.sh` scripts | next `dtb` phase |
| `BOOT_DIR` | the staged boot directory for the card builders | the `build-tdm8-uac2*.sh` scripts, `build-spare-sd*.sh` | next `image` or `stage` phase |
| `SSH_HOST` | the default of `BOARD`, the ssh name of a live board | the `build-tdm8-uac2*.sh` scripts | next `deploy` or `config` |
| `KERNEL_DTBS`, `DTB_*` | the board's device trees, one name per tree | the `build-tdm8-uac2*.sh` scripts; the PocketBeagle 2 script also builds the SK's | next `dtb` phase |

The SK runs the PocketBeagle 2's kernel and root file system, so both files name the same `STAGE_DIR`.

## Build-time environment

Each variable is optional; the script's default applies when it is unset. The scripts' headers explain each one in full.

| Variable | Script | What it changes |
|---|---|---|
| `VERBOSE=1` | `build.sh` | traces every command |
| `CC32`, `CC64` | `build.sh` | the 32-bit and 64-bit Arm cross-compiler prefixes |
| `PB2_CONSOLE_ON_P1` | `build.sh` | `off` keeps the PocketBeagle 2's stock split of the boot log over two UARTs |
| `PB2_AB_ENV`, `SK_AB_ENV` | `build.sh` | `off` leaves out the A/B U-Boot environment that RAUC's bootchooser keeps its state in |
| `OPTEE_EXTRA_ARGS` | `build.sh` | extra `make` arguments for OP-TEE |
| `SOURCE_DATE_EPOCH` | every build script | the date every build writes; by default the commit's ([reproducible build](reproducible-build.md)) |
| `KVER`, `JOBS`, `CROSS_COMPILE` | `build-tdm8-uac2*.sh` | the kernel tag, parallel jobs and cross-compiler |
| `KSRC` | `build-tdm8-uac2-pb2.sh` | the kernel tree |
| `BOARD` | `build-tdm8-uac2*.sh` | the ssh name of a live board, for `config` and `deploy` |
| `PB2_DEFAULT_LABEL`, `SK_DEFAULT_LABEL` | the PB2 and SK scripts | the boot menu entry chosen when nobody touches the console |
| `PB2_ETHCAP_APPEND`, `SK_USB_APPEND` | the PB2 and SK scripts | the extra kernel arguments of the Ethernet Cap and USB labels; empty boots without CPU isolation |
| `PB2_CMDLINE_SLOT`, `PB2_CMDLINE_BOOTVER` | `build-tdm8-uac2-pb2.sh` | builds a kernel that boots one slot with its own command line |
| `UBOUT_PB2`, `UBOUT_SK`, `UB_VARIANT` | the PB2 and SK scripts | where the `bootloader` check looks, and the variant it expects |
| `ROOTTAR`, `ROOT_OVERLAY`, `BR_HOST`, `RAUC_KEY`, `RAUC_CERT` | the PB2 and SK scripts | the bundle and card inputs: root archive, overlay, Buildroot host tools, signing key and certificate |
| `BR_SRC`, `BR_OUT` | `build-tdm8-uac2-sk.sh` | the Buildroot tree and its output directory |
| `BASE_DTB` | `build-tdm8-uac2.sh` | the MYIR device tree the TDM8 tree is made from |
| `KL_MODDIR`, `KL_KERNEL_TREE`, `KL_MODDIR_OPTIONAL` | `post-build.sh` via [`install-kernel-modules.sh`](../../br2-external/board/common/install-kernel-modules.sh) | which staged modules go into the root file system, and whether a missing or stale stage stops the build |

The Buildroot defconfig, `br2-external/configs/bb_pocketbeagle2_avb_defconfig`, sets the root file system's packages. It takes effect on the next Buildroot run.

## On the board: /etc/tdm8/tdm8.env

`S99usb_gadgets` and `tdm8-uac2.sh` source it at boot. Each board has its own copy: the PocketBeagle 2's and MYIR's in their root file system overlays, the SK's in `board-data/`.

[`check-tdm8-env.sh`](../../tools/check-tdm8-env.sh) runs in `tools/local-ci.sh`. It fails on a name neither reader uses, and on a value `tdm8-uac2.sh` would refuse.

| Knob | Default | What it sets |
|---|---|---|
| `TDM8_ENABLE` | `yes` | `S99usb_gadgets` builds the TDM8 gadget and bridge at boot instead of the plain composite gadget |
| `TDM8_DIRECTION` | `duplex` (SK: `capture`) | which half of the link is wired, which matches the booted device tree |
| `TDM8_RATE`, `TDM8_CHANNELS` | `48000`, `8` | the TDM link; must match the FPGA, the clock master |
| `TDM8_FORMAT` | `S32_LE` | the sample format; must match `dai-tdm-slot-width` in the device tree |
| `TDM8_CARD_ID`, `TDM8_GADGET_CARD_ID` | `TDM8`, `UAC2Gadget` | the ALSA card ids of the McASP card and the gadget card |
| `TDM8_SYNC` | `samplerate` | the `alsaloop --sync` mode, which absorbs the drift between the FPGA's and the host's clocks |
| `TDM8_LATENCY_US` | `8000` | the target latency per direction, in microseconds |
| `TDM8_WAIT_CARDS` | `20` | seconds to wait at boot for both ALSA cards |
| `TDM8_UDC` | empty | the USB device controller; empty takes the first in `/sys/class/udc` |
| `TDM8_REQ_NUMBER`, `TDM8_FB_MAX` | `4`, `5` | USB requests per direction, and the most extra bandwidth the feedback endpoint may ask for |
| `TDM8_ECM` | `yes` | keeps the ECM management link, ssh over the same cable |
| `TDM8_USB0_IP`, `TDM8_ECM_DEV_ADDR`, `TDM8_ECM_HOST_ADDR` | empty | the management link's address and MAC addresses, per device through `TDM8_IDENTITY_ENV` |

A change takes effect at the next boot, or at `tdm8-uac2.sh gadget-down` then `gadget-up`. `tdm8-uac2.sh` reads more `TDM8_*` names than the files set; its header lists them.

## References

| Source |
|---|
| [Rebuilding a release from its tag](reproducible-build.md) |
| [How the image is built](../integrator/image-build.md) |
| [U-Boot build and recovery](uboot.md) |
