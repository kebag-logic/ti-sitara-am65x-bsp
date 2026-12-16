# br2-external: KL AM62x AVB rootfs

Historical guide: versions, deployment state, and validation claims below describe the original setup. Recheck them against your checkout and hardware before use.

Run repository commands from the repository root. Replace [uppercase placeholders](../README.md#placeholders) with your own configuration; recorded observations are not new validation.

A Buildroot external tree (`BR2_EXTERNAL`) for the AM62x AVB / TDM8 rootfs. It
is rootfs-only — the kernel and bootloaders are built by the BSP `build.sh` and
`build-tdm8-uac2*.sh`, not by Buildroot.

It builds two images: the MYIR board's, and one that the PocketBeagle 2 and
the TI SK-AM62B-P1 both run. They share everything that is not board-specific.

## Layout

```
br2-external/
  external.desc                         # tree name: KL_AM62X
  external.mk                           # pulls in package/*/*.mk
  Config.in                             # sources package Config.in
  configs/myir_am62x_avb_defconfig      # MYIR MYD-YM62X / MYC-YM6254
  configs/bb_pocketbeagle2_avb_defconfig  # PocketBeagle 2 and TI SK-AM62B-P1, one image
  package/pipewire-milan/               # clean recipe for the Milan PipeWire fork
  package/pipewire-upstream/            # official master (module-avb)
  board/common/rootfs-overlay/          # BOARD-INDEPENDENT, applied to both
    usr/sbin/tdm8-uac2.sh               # UAC2 gadget + alsaloop TDM8 bridge
    etc/init.d/S99usb_gadgets           # dispatches on TDM8_ENABLE
    root/setup_gadgets.sh               # the plain composite gadget (TDM8_ENABLE=no)
    root/remove_usb.sh
  board/myir-am62x/
    post-build.sh                       # chmods + bakes .kstage-tdm8 modules in
    rootfs-overlay/etc/avb/avb.env      # AVB_INTERFACE / VLAN id / helper dir
    rootfs-overlay/etc/init.d/S95avb    # boot-time VLAN + shaper + gPTP
    rootfs-overlay/etc/init.d/S99bootgood
    rootfs-overlay/etc/rauc/, etc/fw_env.config   # safe-update A/B
    rootfs-overlay/etc/tdm8/tdm8.env    # TDM8 tunables for this board
  board/ti-sk-am62b/
    post-build.sh                       # the SK's board files -> /usr/share/board/sk-am62b
    board-data/etc/tdm8/tdm8.env        # TDM8 tunables for this board
    rootfs-overlay/usr/sbin/sk-jack-mixer.sh
```

`BR2_ROOTFS_OVERLAY` lists `common` first, then the board's own, so a board can override a shared file. MYIR has two; the PocketBeagle 2 and SK image has three (`common`, `bb-pocketbeagle2`, `ti-sk-am62b`).

If you have an older Buildroot `.config` lying around it still points at the single `board/myir-am62x/rootfs-overlay` path and will silently produce a rootfs with no `tdm8-uac2.sh`: re-run the defconfig target, do not just `make`.

## Build

PocketBeagle 2 and SK, from the BSP root, with the parallel settings below.

The root file system takes the kernel's modules, so run `make kernel` first.

A build without them on purpose sets `KL_MODDIR=none`. The MYIR image takes the modules `build-tdm8-uac2.sh` stages.

```sh
make kernel
make rootfs BR_SRC=/path/to/buildroot BR_OUT=/path/to/new-output
```

MYIR, from the Buildroot folder:

```sh
make BR2_EXTERNAL=/path/to/ti-sitara-am65x-bsp/br2-external myir_am62x_avb_defconfig
make
```

Output: `images/rootfs.ext4` (+ `rootfs.tar.gz`) in `BR_OUT`, or `output/` for MYIR.

Deploy per the BSP
[SD card layout](sd-card.md) / TFTP-NFS instructions, or feed `rootfs.tar.gz` to
`build-spare-sd.sh` (see [MYIR TDM8 and UAC2, section 5](../audio/tdm8-uac2.md#5-build-it-into-the-image) / [TI SK-AM62B TDM8 and UAC2, section 5](../audio/tdm8-sk-am62b.md#5-build-it-into-the-image)).

Give each board, and each change of `BR_PER_PACKAGE` or `KL_DEVELOPER`, its own
output folder (`BR_OUT`, or `O=`): Buildroot keeps what an output folder has
built and does not rebuild it for a new setting.

## Per-package directories and parallel build

### How it works

- The PocketBeagle 2 defconfig (also the SK's image) sets `BR2_PER_PACKAGE_DIRECTORIES=y`.
- Each package builds in its own host and target folders, under `BR_OUT/per-package/PACKAGE/`. Buildroot fills them from the package's declared dependencies only.
- So a package sees only what it declares. Without this, it also sees whatever happened to build before it, and a different build order could give a different image.
- It also lets Buildroot build independent packages at once: `make -jN` at the top.
- `BR_OUT/host` and `BR_OUT/target` are filled only at the end of the build (`target-finalize`). The post-build scripts run after that, on the finished target folder, as before.
- The bundle's and the cards' host tools (`host-rauc`, `host-squashfs`, `host-genimage`, `host-dosfstools`, `host-mtools`) are in the defconfig.
- A lone `make host-rauc` would build into its per-package folder only, not into `BR_OUT/host`.
- Where two packages install one file, the old build kept the later install. The merge keeps the package later in name order.
- That differs once: util-linux and util-linux-libs both install libblkid, libfdisk, libmount, libsmartcols and libuuid. `external.mk` keeps util-linux's copies, as before.

### The numbers

| Setting | Default | What it does |
| --- | --- | --- |
| `CPUS` | `nproc`: the CPUs the build may use (its affinity), whatever `OMP_NUM_THREADS` says | the budget everything below fits |
| `BR_JOBS` | `CPUS`, at most 32 | packages built at once (top-level `make -j`). The package builds' `make` and `ninja` take their jobs from these same slots (make's jobserver) |
| `BR2_JLEVEL` | 1 | the `-j` of the tools that take their own: cmake builds (flexptp-gptp, libubootenv, host-ninja), host-cmake's bootstrap, fix-rpath |
| `BR_PER_PACKAGE` | 1 | 0 builds as before: one package at a time, `BR2_JLEVEL` (default `CPUS`) jobs each |
| `KL_DEVELOPER` | 0 | 1 adds ccache (developer builds only) |

The defaults size the build: `BR_JOBS` x `BR2_JLEVEL` is at most `CPUS`. Values you set yourself can go past it.

With one CPU, `make -j1` offers no shared slots, and ninja then runs its own default number of jobs. The affinity still holds them to that CPU.

`tools/in-container.sh` runs the build on the caller's CPUs (`taskset` in the container), so `nproc` there counts only those.

Example: `taskset -c 8-15 tools/in-container.sh make rootfs` builds on 8 CPUs.

The 32 cap is for very large hosts: glibc's manual build has raced at `-j128`.

### Measured

| Build | CPUs | Kernel step | Root file system step | make release |
| --- | --- | --- | --- | --- |
| Before (`BR_PER_PACKAGE=0`), run 1 | 8 | 686 s | 3009 s (50 min) | 3724 s (62 min) |
| Before (`BR_PER_PACKAGE=0`), run 2 | 8 | 653 s | 3041 s (51 min) | 3722 s (62 min) |
| After (default), run 1 | 8 | 1322 s | 2292 s (38 min) | 3643 s (61 min) |
| After (default), run 2 | 8 | 665 s | 2116 s (35 min) | 2808 s (47 min) |

All four are fresh trees of the same commit, on the same 8 CPUs, in the container, with `make release`.

The kernel step does the same work in every run. The first per-package run's took twice as long: the host was busy. Its `make release` time is not comparable.

The root file system step went from about 50 minutes to 35-38 minutes, 24-30 % less. The serial build kept the 8 CPUs about 59 % busy, the per-package build about 90 %.

The image is the same: both cards and the bundle's payload are byte-identical between the serial and the per-package builds.

### Developer builds: ccache

- `KL_DEVELOPER=1 make rootfs` turns on Buildroot's ccache (`BR2_CCACHE`) after the defconfig.
- The cache is `BR2_CCACHE_DIR`, by default `$HOME/.buildroot-ccache`. In the container `HOME` is `/tmp`, so set `BR2_CCACHE_DIR` to an absolute folder: `tools/in-container.sh` mounts it.
- `make release` takes none of this: it runs under `env -i` with its inputs only, in a new output folder of its own, from clean checkouts at their pins: see [reproducible build](reproducible-build.md#what-make-release-guarantees).
- A reused output folder once shipped a stale package.
- Changing `KL_DEVELOPER` needs another `BR_OUT`: an output folder keeps the compiler wrapper it built with ccache.
- The first developer build in an output folder waits for host-ccache. It needs host-cmake, whose bootstrap runs with `BR2_JLEVEL`, one job.

### A per-package dependency error

1. Symptom: a package fails to configure or link for a header, library, pkg-config file or host program in the image. Or the image differs from a `BR_PER_PACKAGE=0` build.
2. Find what it looked for: the package's `config.log`, `meson-logs/meson-log.txt` or `CMakeCache.txt` in `BR_OUT/build/PACKAGE-VERSION/`.
3. Check its folders: `BR_OUT/per-package/PACKAGE/host/` and its sysroot hold only its dependencies. `make -C "$BR_SRC" O="$BR_OUT" PACKAGE-show-recursive-depends` lists them.
4. Find the package that installs the missing file: grep it in `BR_OUT/build/*/.files-list*.txt`.
5. Add it to `PACKAGE_DEPENDENCIES` in the package's `.mk`, guarded by `ifeq ($(BR2_PACKAGE_X),y)` when optional, as `br2-external/package/pipewire-upstream/pipewire-upstream.mk` does.
6. For a package of Buildroot's own, add it in `br2-external/external.mk`, with an order-only rule on its configure step, as for stress-ng.
7. Rebuild the package alone: `make -C "$BR_SRC" O="$BR_OUT" PACKAGE-dirclean`, then the same `make rootfs` command, with the same `BR_SRC`, `BR_OUT` and settings.
8. To compare with the old behaviour, build with `BR_PER_PACKAGE=0` in another `BR_OUT` and compare the two `rootfs.tar.gz` file lists and hashes.

An optional (`auto`) feature is the quiet case: nothing fails, the feature is just left out. Declare the library, or turn the feature off explicitly.

## PipeWire integration — two options

1. **Bake it in**: both defconfigs select `BR2_PACKAGE_PIPEWIRE_UPSTREAM=y`,
   official master with `module-avb`. `BR2_PACKAGE_PIPEWIRE_MILAN=y` builds the
   Milan fork instead (pinned to the helper's submodule commit). Each conflicts
   with the stock `BR2_PACKAGE_PIPEWIRE`, so only one is selected.
2. **Deploy at runtime**: keep stock Buildroot PipeWire and cross-build + push
   the Milan build with the pipewire-helper `build-and-install` script. Then
   `S95avb` and the helper run scripts drive it from `/opt/pipewire-helper`.

## Notes

- `S95avb` only does the network prep (VLAN + `prepare-traffic-shaper-am62x.sh`
  + `ptp-start.sh`); it expects the helper scripts under `/opt/pipewire-helper`.
- Confirm `AVB_INTERFACE` (eth0 vs eth1) on the running board before relying on
  the default.
