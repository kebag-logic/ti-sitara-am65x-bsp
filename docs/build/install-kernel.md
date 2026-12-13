# Getting started: AM62x (AM65/CPSW3g) kernel — build, install, run

Historical guide: versions, deployment state, and validation claims below describe the original setup. Recheck them against your checkout and hardware before use.

Run repository commands from the repository root. Replace [uppercase placeholders](../README.md#placeholders) with your own configuration; recorded observations are not new validation.

The MYIR MYD-YM62x (AM6254) runs a **mainline Linux** kernel (no vendor tree).

The recorded flow rebuilds from the board's configuration and deploys over the network without JTAG.

A new `extlinux` entry holds the new kernel. The original remains a serial-selectable fallback, preserving the existing SD boot path.

> One command does all of it: `./build-am62-kernel.sh all`
> (steps: `fetch` -> `shim` -> `config` -> `build` -> `deploy`; env: `KVER`, `BOARD`,
> `JOBS`, `DTB`).

## 0. Prerequisites (dev host)

- aarch64 toolchain `aarch64-linux-gnu-` (gcc 15/16 both fine — build out-of-tree
  modules with the *same* gcc as the kernel).
- `bc` and `dtc` (Arch: `sudo pacman -S bc dtc`). **No pahole** — the board config
  has no `CONFIG_DEBUG_INFO_BTF`.
- Board reachable as `ssh TARGET` (ProxyJump via JUMP_HOST) — see [MYIR AM62x hardware facts](../boards/myir-am62x.md).

## 1. Source — mainline, into `linux/`

The `linux` submodule's `.gitmodules` URL is a placeholder self-ref; clone mainline
directly into it. Current target is **`v7.1`** (the latest stable 7.x — Linus
renamed `6.19-rc` to `v7.0`, then released `v7.1`).
```sh
git clone --depth 1 --branch v7.1 \
  https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git linux
```

### 1.1 Stage this BSP's kernel patches - **not optional**

A freshly cloned `linux/` is pristine mainline and is missing the SoC-level
fixes this BSP needs on AM62x. Stage them before configuring:

```sh
./res/tdm8/apply-tdm8-kernel.sh linux
```

That script applies every `res/tdm8/patches/*.patch` in lexical order and also copies in the TDM8 codec shim.

The shim is inert here: `SND_SOC_KL_TDM8_DUMMY` is a new symbol, so `olddefconfig` in step 2 leaves it off. The patches are not.

Today's series is one entry, `0001-dmaengine-ti-k3-udma-count-bcdma-cyclic-rx-static-tr-z-in-bursts.patch`: without it any cyclic RX transfer on the BCDMA (McASP capture in particular) stops after exactly one period with `Input/output error`.

[PocketBeagle 2 TDM8 and UAC2, section 3](../audio/tdm8-pb2.md#3-what-this-adds-to-the-bsp) has the full write-up, including why the earlier EOP-off workaround was replaced.

It is idempotent: an already-applied patch is recognised and skipped, and a patch that no longer applies stops with its name rather than half-patching the tree.

Re-run it freely after a re-clone or a kernel bump. Never edit `linux/` by hand and never commit into that submodule; the BSP never does.

`./build-am62-kernel.sh shim` is the same thing via the build script, and the
`config`, `build` and `all` phases run it for you.

## 2. Config — **reuse the board's own config**

Do not hand-write a defconfig; take the exact config the board is running and let
the new version adapt it:
```sh
ssh TARGET 'zcat /proc/config.gz' > linux/.config
make -C linux ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- olddefconfig
make -C linux ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- -s kernelrelease   # e.g. 7.1.0
```
This keeps every AVB/TSN option the board needs: `TI_K3_AM65_CPSW_NUSS`,
`TI_AM65_CPSW_QOS` (CBS/taprio), `TI_K3_AM65_CPTS` (PTP HW timestamping),
`NET_SCH_CBS/ETF/TAPRIO`, `PREEMPT`.

## 3. Build — Image + modules

```sh
make -C linux ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- -j$(nproc) Image.gz modules
make -C linux ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- \
     INSTALL_MOD_PATH=../.kstage INSTALL_MOD_STRIP=1 modules_install
```

## 4. Device tree — reuse the on-SD blob

Mainline has **no MYIR DTS** (only sk/beagleplay/verdin/phyboard). The board boots `/ti/k3-am625x-myd-6254.dtb` from the FAT boot partition; **reuse it as-is** (it is ABI-stable with a mainline Image).

If you must edit it, decompile and recompile:
```sh
ssh TARGET 'mount -o ro /dev/mmcblk1p1 /mnt/bootp; cat /mnt/bootp/ti/k3-am625x-myd-6254.dtb; umount /mnt/bootp' > myd.dtb
dtc -I dtb -O dts myd.dtb > res/k3-am625x-myd-6254.dts   # edit, then dtc -I dts -O dtb back
```
Note: setting `port@2 mac-address` in the DT is **futile** — U-Boot overwrites
eth1's MAC with a fresh random value each boot. A stable MAC must go in the U-Boot
env, not here.

## 5. Deploy — over ssh, with a fallback (SD stays bootable)

The board's `tar` is BusyBox (**no `-z`**) → use `gzip -dc | tar`. Modules install
to a **versioned** dir so kernels coexist; the new Image is a **new file** and the
original `Image.gz` is untouched.
```sh
REL=7.1.0
tar -C .kstage/lib/modules -czf /tmp/kmods.tgz $REL
scp linux/arch/arm64/boot/Image.gz TARGET:/tmp/Image-$REL.gz
scp /tmp/kmods.tgz TARGET:/tmp/
ssh TARGET 'gzip -dc /tmp/kmods.tgz | tar -C /lib/modules -xf -
  mount /dev/mmcblk1p1 /mnt/bootp
  cp /tmp/Image-'$REL'.gz /mnt/bootp/Image-'$REL'.gz'   # then add an extlinux entry (below) and umount
```
`extlinux.conf` (keep the original as the `linux` fallback, new as default):
```
timeout 30
prompt 1
default rebuilt
label rebuilt
    kernel /Image-7.1.0.gz
    fdt /ti/k3-am625x-myd-6254.dtb
    append console=ttyS2,115200n8 earlycon=ns16550a,mmio32,0x02800000 root=/dev/mmcblk1p2 ro rootfstype=ext4 rootwait net.ifnames=0
label linux
    kernel /Image.gz
    fdt /ti/k3-am625x-myd-6254.dtb
    append console=ttyS2,115200n8 earlycon=ns16550a,mmio32,0x02800000 root=/dev/mmcblk1p2 ro rootfstype=ext4 rootwait net.ifnames=0
```
`prompt 1 timeout 30` (3 s) lets you pick `linux` on the serial console if the new
kernel fails — there is no JTAG to recover otherwise.

## 6. Reboot + verify (proven 2026-06-15 with v7.1)

```sh
ssh TARGET 'sync; reboot'      # comes back on eth1 (dhcpcd static), ~13 s
ssh TARGET 'uname -a'          # Linux buildroot 7.1.0 ... SMP PREEMPT aarch64
ssh TARGET 'for m in sch_cbs sch_taprio sch_etf; do modprobe $m && echo "$m ok"; done'
```
AVB then validates green (listener `FRAMES_RX` ~8000/s media-locked).

Recorded caveats:

- am65-cpsw does not implement `/sys/.../statistics/multicast`; it stays zero despite working multicast reception. Check `rx_packets` instead.
- `/tmp` is tmpfs; copy controller scripts again after reboot.

## Module / header install (cross)

```
make -C linux ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- INSTALL_MOD_STRIP=1 \
     INSTALL_MOD_PATH=<dst> modules_install
```
