# Build and deploy one piece

Use a development checkout. Run commands from its root. Start with one change, then run its build and deploy targets together.

```sh
make dev-dtb BOARD=sk
make dev-milan BOARD=pb2
make dev-overlay BOARD=sk FILE=usr/sbin/sk-jack-mixer.sh
```

Only `deploy-*` and `rollback-slot` contact a board. Supply `HOST` as a root SSH alias. Check the alias and arrange independent console access before interrupting audio.

## Which file do I edit?

| Change | PB2 with Ethernet Cap | SK-AM62B-P1 | MYIR MYD-AM62x |
|---|---|---|---|
| Select build script, default DT, PHY, defconfig, overlay and board identity | [pb2.conf](../../boards/pb2.conf) | [sk.conf](../../boards/sk.conf) | [myir.conf](../../boards/myir.conf) |
| Change device wiring | [Ethernet Cap DTS](../../res/tdm8-pb2/k3-am62-pocketbeagle2-ethcap.dts) | [USB bridge DTS](../../res/tdm8-sk/k3-am625-sk-usb.dts) | [TDM8 nodes](../../res/tdm8/k3-am625x-myd-6254-tdm8.dtsi) injected into the vendor blob |
| Change kernel preparation | [PB2 phases](../../build-tdm8-uac2-pb2.sh) | [SK phases](../../build-tdm8-uac2-sk.sh) forward kernel work to PB2 | [MYIR phases](../../build-tdm8-uac2.sh) |
| Select packages | [Shared defconfig](../../br2-external/configs/bb_pocketbeagle2_avb_defconfig) | Same | [MYIR defconfig](../../br2-external/configs/myir_am62x_avb_defconfig) |
| Change startup or audio defaults | [PB2 overlay](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay) | PB2 base plus [generated board data](../../br2-external/board/ti-sk-am62b/post-build.sh) and [jack setup](../../br2-external/board/ti-sk-am62b/rootfs-overlay/usr/sbin/sk-jack-mixer.sh) | [MYIR overlay](../../br2-external/board/myir-am62x/rootfs-overlay) |
| Change the entity | [PB2 profile](../../milan-linux/config/endstation_pb2_bridge.yaml) | [SK profile](../../milan-linux/config/sk-am62b/endstation_sk_am62b_bridge.yaml) | Pending port |

The [shared overlay](../../br2-external/board/common/rootfs-overlay) supplies the gadget script. Edit [Milan source](../../milan-linux/src) for daemon logic. Regenerate changed profiles with the [generator](../../milan-linux/tools/gen-config.sh).

See the [configuration map](../build/config-map.md) for kernel settings and [shared helpers](../../scripts/lib/board-build.sh) for compilation and staging. Edit DTS files in the BSP. The DT phase refreshes their copies under Linux.

## Kernel, tree or module

Use a separate checkout for MYIR. Keep `linux/` and the module stage in the development checkout. Install the [cross tools](../build/container.md) or use the build container.

| Build from the repository root | Output and time scale | Deploy the result |
|---|---|---|
| `make dev-kernel BOARD=pb2` or `make dev-kernel BOARD=sk` | Shared `linux/arch/arm64/boot/Image` and `Image.gz`, both sets of DTBs in their source folders, modules in PB2's `STAGE_DIR`. Allow minutes for compilation. | `make deploy-kernel BOARD=pb2 HOST=target` or use `BOARD=sk` |
| `make dev-dtb BOARD=pb2` or `make dev-dtb BOARD=sk` | One bridge DTB beside its DTS, checked against the selected PHY. Seconds with a prepared tree. | `make deploy-dtb BOARD=sk HOST=target` or use `BOARD=pb2` |
| `make dev-kernel BOARD=myir BASE_DTB=vendor.dtb` | Separate Image, compressed image, TDM8 tree and modules in MYIR's stage. Allow minutes. | Legacy extlinux only, below |
| `make dev-dtb BOARD=myir BASE_DTB=vendor.dtb` | Injects nodes into a copy under `res/tdm8`. No Linux rebuild. | Use the complete legacy kernel deployment. |
| `make dev-module BOARD=sk MODULE=drivers/net/usb/r8152.ko` or `BOARD=pb2` | One kernel-relative target under `linux/`, usually seconds after a full kernel. | `make deploy-module BOARD=sk MODULE=drivers/net/usb/r8152.ko HOST=target` |
| `make dev-module BOARD=myir MODULE=drivers/usb/gadget/function/u_audio.ko` | The same on MYIR's configured tree. | `make deploy-module BOARD=myir MODULE=drivers/usb/gadget/function/u_audio.ko HOST=target` |

The first shared kernel or DT build runs the offline configuration phase. Use `make dev-config BOARD=pb2` after changing config inputs or `KL_DEVELOPER`. It replaces `linux/.config`. Rebuild the kernel before individual modules.

Check `git status` after building trees. Output goes to `res/tdm8-pb2/` and `res/tdm8-sk/`. Some PB2 blobs are tracked. Keep locally generated DTBs out of commits.

PB2 and SK have most drivers built in, the USB gadget's included. Change one of those with `dev-kernel` and `deploy-kernel`.

For module work edit the configured kernel source. Preserve the final change in the corresponding BSP patch or shim. Keep the running kernel ABI and module dependencies identical.

## One package or script

Check out the [pinned Buildroot](../build/reproducible-build.md#build-from-the-tag) at `../buildroot` or set `BR_SRC`. The first package also builds missing dependencies and a cross toolchain. Allow tens of minutes.

Choose a dedicated absolute `BR_OUT`. By default the host uses `../buildroot-dev-bb_pocketbeagle2_avb` for PB2 and SK, or `../buildroot-dev-myir_am62x_avb` for MYIR.

```sh
export BR_OUT="$PWD/../buildroot-dev-shared"
tools/in-container.sh make dev-pkg BOARD=pb2 PKG=ethtool
```

Keep that export for deployment on the host. Pass `BOARD` on make's command line inside the [container](../build/container.md). Use a new output directory after changing defconfig or package patches.

| Piece | Build | Output under BR_OUT and warm time scale | Deploy |
|---|---|---|---|
| One enabled package, all boards | `make dev-pkg BOARD=myir PKG=ethtool` | Runs `ethtool-reconfigure`, which rebuilds and reinstalls ethtool. Installed files in the package's target folder, below. Seconds to minutes, depending on package. | `make deploy-pkg BOARD=myir PKG=ethtool FILE=usr/sbin/ethtool HOST=target` |
| Milan on PB2 or SK | `make dev-milan BOARD=sk` | Rebuilds `milan-bridge` for both profiles. Seconds to minutes. Under `per-package/milan-bridge/target/`, PB2 uses `usr/sbin`, SK uses `usr/share/board/sk-am62b/usr/sbin`. | `make deploy-milan BOARD=sk HOST=target` |
| Clock on PB2 or SK | `make dev-flexptpd BOARD=pb2` | Rebuilds `flexptp-gptp`. Seconds to minutes. See `usr/sbin/flexptpd` and `usr/bin/flexptpd-status` under `per-package/flexptp-gptp/target/`. | `make deploy-flexptpd BOARD=pb2 HOST=target` |
| Overlay on any board | `make dev-overlay BOARD=pb2 FILE=usr/sbin/avb-gptp.sh` | Immediate syntax check and source path for shell scripts. No image build. | `make deploy-overlay BOARD=pb2 FILE=usr/sbin/avb-gptp.sh HOST=target` |

For SK try `FILE=usr/sbin/sk-jack-mixer.sh`. For MYIR try `FILE=usr/sbin/setup-uac2-gadget.sh`. Use the same board and file for both targets. MYIR has no shared Milan or flexptpd package profile.

The shared image gives each package its own target folder ([per-package directories](../build/buildroot.md#per-package-directories-and-parallel-build)). MYIR's packages install into `target/`.

Developer targets rerun package configuration to record installed files. A plain `make ethtool-rebuild` can leave an empty file list and block deployment.

Edit the extracted clock source under `build/flexptp-gptp-*/linux` for a quick experiment. Keep permanent patches in the [package](../../br2-external/package/flexptp-gptp). A rebuild alone skips patch application.

## What changes on a live board?

**User space and single modules** use temporary bind mounts over existing regular files. Reboot for rollback. A second deployment adds another mount. No persistent image is written.

- Milan replaces both daemons and `milan-dp`. Clock deployment replaces the daemon and status tool. Both run `/etc/init.d/S95avb restart`. Ethernet access can drop. Use independent management.
- A generic package deploys one installed file. Overlay scripts take effect on their next invocation. Restart only their owning service when appropriate. Avoid restarting the gadget over USB management.
- A module mount changes the next load. It leaves loaded code running. Never unload an active audio driver. Use a slot build to test boot-time modules.
- For changed profiles, dependent libraries or generated SK configuration, rebuild the complete image. Temporary binary swaps assume compatible data and settings.

**PB2 and SK kernel or DT** require an independent, populated, unmounted spare root on the factory A/B card. Keep a recoverable card copy. Stop other updates first.

The [installer](../../tools/dev-remote.sh) cross-checks the boot slot and root device, saves replaced files on the spare and stages the selected DTB there. Kernel deployment also replaces Image.gz and matching modules.

A complete `dev-kernel` leaves checksums beside the module stage: the image's, both boards' device trees' and every module file's.

The installer checks each file before it replaces any.

After a build that stopped, or a change to any of these files, run `dev-kernel` again before `deploy-kernel`. `deploy-dtb` sends a device tree alone.

Boot selection and loader environment stay unchanged. A reboot alone need not select the spare. Use an existing bench boot selection procedure with console recovery available.

From the original slot run `make rollback-slot BOARD=pb2 HOST=target` or substitute `sk`. Restore before staging again.

### Interrupted staging or rollback

Stay on the original slot. An ordinary failure removes the current upload. Power loss may leave files on the spare.

1. With updates stopped, identify the spare from the boot slot and root device. Inspect it offline. Leave `.bsp-previous` intact. Discard a `.bsp-upload.*` directory after confirming it belongs to the interrupted transfer.
2. Unmount the spare. If a matching backup exists, run `rollback-slot` from the original slot. Retry it even if the spare lacks `boot/Image.gz` after an interrupted move.
3. Check the original image, DTB and modules against the card copy before another trial. If recovery fails or contents are uncertain, restore the card copy before booting the spare.

### MYIR kernel

MYIR needs its vendor blob and an existing extlinux card. Back up the boot files, menu and matching modules first.

The shared slot port is pending. The legacy deploy checks the MYIR RAUC identity first.

`make deploy-kernel BOARD=myir EXTLINUX=yes HOST=target` calls the [legacy deploy phase](../../build-tdm8-uac2.sh). It changes the menu default. Select `linux` at the console for fallback and restore the backups.

## Release boundary

Use a fresh checkout and fresh Buildroot output for [release builds](../build/reproducible-build.md). Leave `BOARD` unset. Existing release scripts interpret it as an SSH destination.
