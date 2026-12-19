# Buildroot external tree

[buildroot.pin](../../buildroot.pin) identifies the source revision. Use the [release recipe](reproducible-build.md#build-from-the-tag) for checkout and host requirements.

Run `make kernel` before `make rootfs`. The latter installs the staged modules, builds the target archive and prepares the packaging tools.

| Configuration | Included files |
|---|---|
| [Shared image](../../br2-external/configs/bb_pocketbeagle2_avb_defconfig) | Common, PB2 and SK overlays, Milan profiles and flexPTP |
| [MYIR](../../br2-external/configs/myir_am62x_avb_defconfig) | Common and MYIR overlays. Separate from the release image. |

[Build settings](config-map.md) describe the source, output and host directories. [Image build](../integrator/image-build.md) follows the files onto the card.

A build without the kernel's modules on purpose sets `KL_MODDIR=none`.

Give each change of `BR_PER_PACKAGE` or `KL_DEVELOPER` its own output folder (`BR_OUT`): Buildroot keeps what an output folder has built and does not rebuild it for a new setting.

## Per-package directories and parallel build

### How it works

- The PocketBeagle 2 defconfig (also the SK's image) sets `BR2_PER_PACKAGE_DIRECTORIES=y`.
- Each package builds in its own host and target folders, under `BR_OUT/per-package/PACKAGE/`. Buildroot fills them from the package's declared dependencies only.
- So a package sees only what it declares. Without this, it also sees whatever happened to build before it, and a different build order could give a different image.
- It also lets Buildroot build independent packages at once: `make -jN` at the top.
- `BR_OUT/host` and `BR_OUT/target` are filled only at the end of the build (`host-finalize` and `target-finalize`). The post-build scripts run after that, on the finished target folder, as before.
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
