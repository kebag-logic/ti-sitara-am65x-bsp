# Configuration map

This page covers the build: the knobs that change what the scripts build. It also covers the shape of the TDM8 gadget on a booted board.

For each knob it gives the file that sets it, the code that reads it and when a change takes effect.

There are three layers. Board facts live in `boards/<board>.conf`. Build scripts take environment variables. A board booted with a TDM8 label reads `/etc/tdm8/tdm8.env`.

The shipped default boot label reads two other files instead, covered in [The default boot label](#the-default-boot-label-etcavb).

## Board facts: boards/*.conf

One file per board: [`pb2.conf`](../../boards/pb2.conf), [`sk.conf`](../../boards/sk.conf) and [`myir.conf`](../../boards/myir.conf). Each holds plain `NAME=VALUE` lines, with paths relative to the BSP.

`boards/` holds what the build scripts need to know about a board. `br2-external/board/` holds what Buildroot puts into its root file system.

A script that sources no conf reads one value with [`tools/board-conf.sh`](../../tools/board-conf.sh) `BOARD NAME`. The value comes from the conf alone, never from the caller's environment.

| Key | What it is | Read by | Takes effect |
|---|---|---|---|
| `UBOOT_TREE` | the U-Boot tree the board builds from: `u-boot-pb` or `u-boot-official` | `build.sh`, `dfu-recover.sh` (MYIR), `res/ab/test-pb2-bootchooser.sh` (its sandbox build) | next `./build.sh BOARD` |
| `UBOOT_OUT` | the name of the loaders' output folder, `out_UBOOT_OUT` in `UBOOT_TREE` | `build.sh`, through `UBOOT_BUILD` | next `./build.sh BOARD` |
| `UBOOT_BUILD` | that output folder, `UBOOT_TREE/out_UBOOT_OUT`, made from the two keys above | `build.sh`; the PB2 and SK scripts' `bootloader` phase; `res/uboot/check-bootloader.sh` and `res/ab/test-pb2-bootchooser.sh` by default; the MYIR card, DFU and flash scripts | next `./build.sh BOARD` |
| `UBOOT_R5_CONFIG`, `UBOOT_A53_CONFIG` | the R5 and A53 U-Boot defconfigs | `build.sh`; `dfu-recover.sh` (MYIR) adds the USB DFU fragment to each; `res/uboot/pb2-ab-env.sh` patches the PB2's and SK's A53 one | next `./build.sh BOARD` |
| `UBOOT_R5_IMAGE` | the R5 loader file of the SK and MYIR, `tiboot3*.bin`; the PB2 script names its own from `UBOOT_VARIANT` | the SK's `loaders` phase; the MYIR card, DFU and flash scripts | next card or `loaders` run |
| `LOADER_TREES` | where TF-A, OP-TEE and the TI firmware come from; empty means `fetch.sh`'s own trees | `build.sh`; the SK script's `bootloader` check, for the firmware | next `./build.sh BOARD` |
| `UBOOT_VARIANT` | PB2 and SK: the security variant the `bootloader` check expects (`hs-fs`) | the PB2 and SK scripts; `res/uboot/check-bootloader.sh` by default | next `bootloader` phase |
| `STAGE_DIR` | PB2 and MYIR: where the kernel's `build` phase stages its modules | `build-tdm8-uac2-pb2.sh`, `build-tdm8-uac2.sh`, each board's `post-build.sh`, `tools/test_boot_tree.py`; the SK script reads the PB2's | next kernel `build`, next Buildroot run |
| `DTB_DIR` | where the `dtb` phase writes the board's device trees | the three `build-tdm8-uac2*.sh` scripts; `res/tdm8/mk-tdm8-dtb.py` by default (MYIR) | next `dtb` phase |
| `BOOT_DIR` | the staged boot directory for the card builders | the three `build-tdm8-uac2*.sh` scripts, `build-spare-sd.sh`, `build-spare-sd-ab.sh`, `build-rauc-bundle.sh`, `res/tdm8/mk-tdm8-dtb.py`, `tools/test_boot_tree.py` | next `image` or `stage` phase |
| `SSH_HOST` | the default of `BOARD`, the ssh name of a live board | the three `build-tdm8-uac2*.sh` scripts; for MYIR also `flash-uboot-sd.sh`, `build-am62-kernel.sh`, `validate-ab.sh` | next `deploy` or `config` |
| `KERNEL_DTBS` | PB2 and SK: every device tree the kernel's `dtb` phase builds, in order | the PB2 script, which builds the SK's too; the SK script; `validation/pb2-tsn/test-built-dtb.py` | next `dtb` phase |
| `DTB_*_NAME`, `DTB_STOCK` | the board's device trees, one name per tree | the board's `build-tdm8-uac2*.sh` script; the PocketBeagle 2's Ethernet Cap tree is also `res/sdcard/build-sdcard.py`'s default | next `dtb` phase |
| `DTB_BASE_NAME` | MYIR: the vendor tree the TDM8 tree is made from | `build-tdm8-uac2.sh`, `res/tdm8/mk-tdm8-dtb.py`, `build-am62-kernel.sh` | next `dtb` phase |
| `DTB_SLOT_NAME` | MYIR: the vendor tree an A/B slot boots | `build-spare-sd-ab.sh`, `build-rauc-bundle.sh` | next A/B card or bundle |

The SK runs the PocketBeagle 2's kernel and root file system, so `sk.conf` has no `STAGE_DIR`.

### What the check holds

[`tools/check_board_confs.py`](../../tools/check_board_confs.py) runs in `tools/local-ci.sh`. It never sources a conf. It fails on:

- a line that is not a comment or a plain `NAME=VALUE`: one unquoted word or one double-quoted string, expanding only names set above it;
- a key set twice, an empty value other than `LOADER_TREES`, or a `STAGE_DIR` outside `.kstage*`, which `.gitignore` ignores;
- a key a script reads that its board's conf does not set, and a key no script reads;
- a copy of a conf value in a code line of any tracked shell or Python script.

The copies it looks for are `STAGE_DIR`, `BOOT_DIR`, the two defconfigs, `UBOOT_R5_IMAGE` and the `out_UBOOT_OUT` folder. Device tree names count in the top-level scripts only.

It does not search `UBOOT_TREE` and `LOADER_TREES`, the clones `fetch.sh` makes, which the U-Boot fix scripts in `res/uboot/` name too.

`DTB_DIR` is also the folder of the scripts in it, and `UBOOT_VARIANT` and `SSH_HOST` are common words: not searched either.

It sees a read through `board-conf.sh` with a literal board name, or through a helper named after the board.

It does not see a read with a board name chosen at run time, as in `pb2-ab-env.sh`.

### Copies that stay

These files name a board fact a second time, where no build script can supply the value:

- the default device tree in the boot templates and factory environments: [`res/ab/pb2-boot.cmd.in`](../../res/ab/pb2-boot.cmd.in), [`res/ab/sk-boot.sed`](../../res/ab/sk-boot.sed), [`res/sdcard/factory-env.txt`](../../res/sdcard/factory-env.txt), [`res/sdcard/sk-factory-env.txt`](../../res/sdcard/sk-factory-env.txt). U-Boot reads them on the board;
- the MYIR slot tree in [`res/ab/boot.cmd`](../../res/ab/boot.cmd), a U-Boot script;
- device tree lists in the `res/` kernel patch scripts and tests, which name the kernel's own files;
- the clone names in `fetch.sh` and in the defaults of the U-Boot tools in `res/uboot/`.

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
| `KVER`, `JOBS`, `CROSS_COMPILE` | `build-tdm8-uac2*.sh`; `KVER` and `JOBS` also `build-am62-kernel.sh` | the kernel tag, parallel jobs and cross-compiler |
| `KSRC` | `build-tdm8-uac2-pb2.sh` | the kernel tree |
| `BOARD` | `build-tdm8-uac2*.sh`, `build-am62-kernel.sh`, `flash-uboot-sd.sh`, `validate-ab.sh` | the ssh name of a live board, for `deploy`; for the MYIR board also for `config` |
| `PB2_DEFAULT_LABEL`, `SK_DEFAULT_LABEL` | the PB2 and SK scripts | the boot menu entry chosen when nobody touches the console; `TDM8_DEFAULT_LABEL`, the old name, still works |
| `PB2_ETHCAP_APPEND`, `SK_USB_APPEND` | the PB2 and SK scripts | the extra kernel arguments of the Ethernet Cap and USB labels; empty boots without CPU isolation |
| `PB2_CMDLINE_SLOT`, `PB2_CMDLINE_BOOTVER` | `build-tdm8-uac2-pb2.sh` | builds a kernel that boots one slot with its own command line |
| `UBOUT_PB2`, `UBOUT_SK` | the PB2 and SK scripts | where the `bootloader` check and the loaders look |
| `UB_VARIANT` | `build-tdm8-uac2-pb2.sh` | the variant the `bootloader` check expects; the SK script always takes its conf's |
| `ROOTTAR`, `ROOT_OVERLAY`, `BR_HOST`, `RAUC_KEY`, `RAUC_CERT` | the PB2 and SK scripts | the bundle and card inputs: root archive, overlay, Buildroot host tools, signing key and certificate |
| `AB_BOOT_MB`, `AB_SLOT_MB`, `AB_DATA_MB` | `build-tdm8-uac2-pb2.sh` | the sizes of the A/B card's boot, slot and data partitions |
| `BR_SRC`, `BR_OUT` | `build-tdm8-uac2-sk.sh`, the `Makefile` | the Buildroot tree and its output directory |
| `SK_LOADERS`, `FW` | `build-tdm8-uac2-sk.sh`, `make release` | a directory of loaders for the card instead of building them; the TI firmware the `bootloader` check compares with |
| `BASE_DTB` | `build-tdm8-uac2.sh` | the MYIR device tree the TDM8 tree is made from |
| `DTB` | `build-am62-kernel.sh` | the MYIR device tree it builds and deploys |
| `BOOTSRC`, `UBOUT`, `R5_NAME`, `R5`, `TISPL`, `UB`, `KIMG_NAME` | `build-spare-sd.sh` | the MYIR card's boot files, U-Boot output, loaders and kernel name |
| `KIMG`, `DTB`, `DTB_NAME`, `MODDIR`, `ROOTTAR` | `build-spare-sd-ab.sh`, `build-rauc-bundle.sh` | the MYIR A/B card's and bundle's kernel, device tree, modules and root archive |
| `SIZE_MB`, `BOOT_MB`, `SLOT_MB` | `build-spare-sd.sh`, `build-spare-sd-ab.sh` | the MYIR card's size and partition sizes |
| `VERSION` | `build-rauc-bundle.sh`, `build-tdm8-uac2-pb2.sh` | the bundle's version string |
| `BOOT_MOUNT` | `deploy_sd.sh` | the mounted boot partition it copies the MYIR loaders to; required |
| `DFU_HOST`, `DDIR` | `dfu-recover.sh` | the host wired to the MYIR's USB port, and its staging folder |
| `MNT`, `PART` | `flash-uboot-sd.sh` | the boot partition on the MYIR and where it is mounted |
| `JUMP`, `BOARDIP` | `validate-ab.sh` | the ssh jump host and the board's address; `BOARDIP` is required |
| `SOC`, `VARIANT`, `FW` | `res/uboot/check-bootloader.sh` | the SoC, the security variant and the TI firmware it compares the loaders with |
| `BOOT_BOARD`, `UBOUT`, `SANDBOX_O` | `res/ab/test-pb2-bootchooser.sh` | the board whose boot flow it tests (`pb2` or `sk`), its U-Boot output and the sandbox build folder |
| `KL_MODDIR`, `KL_KERNEL_TREE`, `KL_MODDIR_OPTIONAL` | `post-build.sh` via [`install-kernel-modules.sh`](../../br2-external/board/common/install-kernel-modules.sh) | which staged modules go into the root file system, and whether a missing or stale stage stops the build |

The Buildroot defconfig, `br2-external/configs/bb_pocketbeagle2_avb_defconfig`, sets the root file system's packages. It takes effect on the next Buildroot run.

## Kernel configuration

One kernel runs on the PocketBeagle 2 and the SK. `build-tdm8-uac2-pb2.sh config` builds its configuration from these files alone:

| File | What it holds |
|---|---|
| [`bosphorus_am62x_defconfig`](../../res/kernel/bosphorus_am62x_defconfig) | what every AM62x board needs, with the user of each group |
| [`board-pb2-sk.config`](../../res/kernel/board-pb2-sk.config) | what these two boards add: PHY, expander, codec, power button, USB-C controller |
| [`developer.config`](../../res/kernel/developer.config) | tracers, perf, debugfs and the crash log, only with `KL_DEVELOPER=1`; never in a release |

A board's drivers are built in. Only the M4F's and the PRUs' drivers, the SK's USB-C controller and USB host network adapters are modules.

USB mass storage, USB serial adapters and TUN devices have no driver: nothing in the image uses them.

To add an option:

1. Put it in the shared file when every board needs it, else in the board's part, with a comment that names its user.
2. Write `=y`. Use `=m` only for what must not load at boot by itself.
3. Run `./build-tdm8-uac2-pb2.sh config`. It stops and names each line that did not survive: a dependency is missing.

The MYIR kernel still starts from the running board's configuration, with [`kl-tdm8-uac2.config`](../../res/kl-tdm8-uac2.config) over it.

## Make variables

The top-level [`Makefile`](../../Makefile) passes these to its targets. A script variable given on make's command line also reaches the scripts, but not the makes they start.

| Variable | Default | What it changes |
|---|---|---|
| `BR_SRC`, `BR_OUT` | `../buildroot`, `../buildroot-pb2` | the Buildroot tree and its output directory, for `rootfs`, `bundle`, `sd` and `sd-sk` |
| `BR_HOST` | `BR_OUT/host` | the Buildroot host tools; the scripts' own default is the same, `../buildroot-pb2/host` |
| `BR_JOBS` | the CPUs the build may use (`nproc`), at most 32 | the packages `rootfs` builds at once; their make and ninja jobs share these slots ([parallel build](buildroot.md#per-package-directories-and-parallel-build)) |
| `BR2_JLEVEL` | 1; the CPUs with `BR_PER_PACKAGE=0` | the jobs of each tool that takes its own, such as a cmake build, for `rootfs` |
| `BR_PER_PACKAGE` | 1 | 0 builds `rootfs` one package at a time, without per-package directories |
| `KL_DEVELOPER` | 0 | 1 adds ccache to `rootfs`, in `BR2_CCACHE_DIR`, and [`developer.config`](../../res/kernel/developer.config) to `kernel`; `release` refuses it ([what make release guarantees](reproducible-build.md#what-make-release-guarantees)) |
| `KL_RELEASE_ROOT` | `../release` | where `release` makes its own new output folder, outside the checkouts |
| `IMAGES` | `images` | where the bundle and the cards go |
| `LOADERS` | none | the folder of pinned loaders `sd` and `sd-sk` require |
| `PATCHED_KERNEL` | `linux` | the patched kernel tree `check` tests |
| `FLEXPTP_TREE` | `../flexptp` | the flexPTP fork clone `check` patches and tests |
| `BOARD` | `offline.invalid` for `kernel` and `kernel-myir` | the scripts' `BOARD`: for `kernel-myir`, a name that answers ssh gives the base configuration |

## The default boot label: /etc/avb

The PocketBeagle 2's and the SK's default label boots the Ethernet Cap or USB tree, with `eth0`. Then `S99usb_gadgets` builds the gadget from the profile `avb.env` names.

[`/etc/avb/avb.env`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/avb.env) holds the Milan settings of the booted board. Its `AVB_GADGET_ENV` names the gadget profile, [`/etc/avb/uac2-milan.env`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/uac2-milan.env).

Each file explains its settings. A change takes effect at the next boot. `check-tdm8-env.sh` does not read them.

## TDM8 labels: /etc/tdm8/tdm8.env

`S99usb_gadgets` and `tdm8-uac2.sh` source it at boot. Each board has its own copy: the PocketBeagle 2's and MYIR's in their root file system overlays, the SK's in `board-data/`.

[`check-tdm8-env.sh`](../../tools/check-tdm8-env.sh) runs in `tools/local-ci.sh`. It fails on a name neither reader uses and on a value `tdm8-uac2.sh` refuses on its own.

Other checks between settings, such as how many channels `TDM8_OUT_CHMASK` locates, are made at boot only.

It is stricter than the shell: a value is one unquoted word, or `${NAME:-}`. A quoted value and a trailing comment fail, though the shell accepts both.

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
