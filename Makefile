# One target per build step. The release build is `make release`: kernel,
# rootfs, bundle, the cards and the receipt, the recipe
# docs/build/reproducible-build.md cites; tools/test_makefile.py holds each
# target to its command lines.
#
# The scripts read their variables (BOARD, RAUC_KEY, KVER, ...) from the
# environment; one given on make's command line gets there too.

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT

SHELL := /bin/bash
.SHELLFLAGS := -euo pipefail -c
.NOTPARALLEL:
# Command-line variables reach the scripts' environment but not the makes the
# scripts start: U-Boot's BOARD and the kernel's VERSION are their own.
MAKEOVERRIDES :=

BR_SRC ?= $(abspath ../buildroot)
BR_OUT ?= $(abspath ../buildroot-pb2)
BR_HOST ?= $(BR_OUT)/host
PATCHED_KERNEL ?= $(abspath linux)
FLEXPTP_TREE ?= $(abspath ../flexptp)
IMAGES ?= $(abspath images)
BSP_VERSION := $(shell python3 tools/version.py version)
RAUCB := $(IMAGES)/bosphorus-$(BSP_VERSION).raucb
SD_WORK := $(IMAGES)/work-$(BSP_VERSION)

# The root file system's build (docs/build/buildroot.md). CPUS is the CPUs this
# build may use: nproc counts the ones its affinity allows (taskset;
# tools/in-container.sh hands the caller's to the container). nproc also obeys
# OMP_NUM_THREADS and OMP_THREAD_LIMIT, which are not for this build.
CPUS := $(shell env -u OMP_NUM_THREADS -u OMP_THREAD_LIMIT nproc)
# With per-package directories (the defconfig), Buildroot builds up to BR_JOBS
# packages at once, and their make and ninja runs take their jobs from the same
# BR_JOBS slots: CPUS, at most 32 (glibc's manual build has raced at -j128).
# BR2_JLEVEL is the -j of the few tools given their own (cmake builds,
# host-cmake's bootstrap, fix-rpath): 1, so BR_JOBS x BR2_JLEVEL <= CPUS.
# BR_PER_PACKAGE=0 builds as before them: one package at a time, BR2_JLEVEL jobs
# each. KL_DEVELOPER=1 adds ccache, for developer builds only: make release
# refuses it.
BR_PER_PACKAGE ?= 1
KL_DEVELOPER ?= 0
ifeq ($(BR_PER_PACKAGE),0)
BR2_JLEVEL ?= $(CPUS)
BR_MAKE_JOBS :=
else
BR_JOBS ?= $(shell echo $$(( $(CPUS) < 32 ? $(CPUS) : 32 )))
BR2_JLEVEL ?= 1
BR_MAKE_JOBS := -j$(BR_JOBS)
endif
BR_CONFIG := $(BR_SRC)/utils/config --file $(BR_OUT)/.config

# make release takes no developer switch from the environment or the command
# line. Buildroot reads any BR2_ symbol its configuration leaves unset (so
# BR2_CCACHE=y would add ccache), <PKG>_OVERRIDE_SRCDIR builds a package from a
# local tree, and the scripts' environment reaches Buildroot. Kept: the download
# and ccache folders, and the job count. tools/release_guard.py then checks the
# values Buildroot builds with, and what it built.
KL_RELEASE_KEEP := BR2_DL_DIR BR2_CCACHE_DIR BR2_JLEVEL
KL_RELEASE_REFUSED := $(sort $(foreach v,$(filter-out $(KL_RELEASE_KEEP),$(filter BR2_% %_OVERRIDE_SRCDIR,$(.VARIABLES))),\
	$(if $(filter environment% command%,$(origin $(v))),$(v))))
ifneq ($(filter release,$(MAKECMDGOALS)),)
ifneq ($(KL_RELEASE_REFUSED),)
$(error make release: $(KL_RELEASE_REFUSED) set in the environment or on the command line: a release takes none)
endif
export CCACHE_DISABLE := 1
endif

.PHONY: help kernel kernel-myir loaders-pb2 loaders-sk loaders-myir \
	build-pb2 build-sk build-myir rootfs bundle sd sd-sk receipt release check

help:
	@echo 'The release images, in this order (docs/build/reproducible-build.md):'
	@echo '  make kernel            the kernel and device trees of the PocketBeagle 2 and the SK'
	@echo '  make rootfs            the root file system and its host tools, BR_JOBS packages at once'
	@echo '                         (BR_JOBS=N, BR2_JLEVEL=N, BR_PER_PACKAGE=0, KL_DEVELOPER=1: docs/build/buildroot.md)'
	@echo '  make bundle            the signed bundle IMAGES/bosphorus-VERSION.raucb (RAUC_KEY=)'
	@echo '  make sd LOADERS=DIR    the PocketBeagle 2 factory card, from the bundle'
	@echo '  make sd-sk LOADERS=DIR the SK factory card, from the bundle'
	@echo '    DIR holds the pinned loaders (res/sdcard/*-loaders.sha256)'
	@echo '  make receipt LOADERS="DIR..."'
	@echo '                         IMAGES/receipt-VERSION.json: inputs, host, tools, image hashes'
	@echo 'make release LOADERS=DIR [SK_LOADERS=DIR]  all of these in one run'
	@echo 'The loaders, ./build.sh BOARD (the cards take the pinned ones):'
	@echo '  make loaders-pb2, loaders-sk, loaders-myir'
	@echo '  make build-pb2, build-sk, build-myir: the loaders, then the kernel'
	@echo 'make kernel-myir  the MYIR kernel and tree, outside the image chain:'
	@echo '                  it reconfigures ./linux, so run make kernel after it;'
	@echo '                  the tree needs the vendor tree MYIR ships (BASE_DTB)'
	@echo 'make check        the host checks, tools/local-ci.sh, on the kernel'
	@echo '                  make kernel patched, or PATCHED_KERNEL=DIR,'
	@echo '                  and a flexPTP fork clone, FLEXPTP_TREE=DIR'
	@echo 'kernel and kernel-myir set BOARD=offline.invalid unless BOARD is given:'
	@echo 'a BOARD that answers ssh gives its own kernel configuration.'
	@echo 'Variables: BR_SRC BR_OUT BR_HOST BR_JOBS BR2_JLEVEL BR_PER_PACKAGE KL_DEVELOPER IMAGES'
	@echo '  LOADERS SK_LOADERS PATCHED_KERNEL FLEXPTP_TREE;'
	@echo 'the scripts read their own: docs/build/config-map.md.'

define kernel_steps
BOARD=$${BOARD:-offline.invalid} ./$(1) config
./$(1) dtb
./$(1) build
endef

kernel:
	$(call kernel_steps,build-tdm8-uac2-pb2.sh)

kernel-myir:
	$(call kernel_steps,build-tdm8-uac2.sh)

loaders-pb2:
	./build.sh PB2

loaders-sk:
	./build.sh SK

loaders-myir:
	./build.sh MYIR

build-pb2: loaders-pb2 kernel
build-sk: loaders-sk kernel
build-myir: loaders-myir kernel-myir

# The defconfig names the bundle's and the cards' host tools too, so one make
# builds them all into $(BR_HOST).
rootfs:
	$(MAKE) -C $(BR_SRC) O=$(BR_OUT) BR2_EXTERNAL=$(CURDIR)/br2-external bb_pocketbeagle2_avb_defconfig
	$(if $(filter 0,$(BR_PER_PACKAGE)),$(BR_CONFIG) --disable PER_PACKAGE_DIRECTORIES)
	$(if $(filter 1,$(KL_DEVELOPER)),$(BR_CONFIG) --enable CCACHE)
	$(if $(filter 0,$(BR_PER_PACKAGE))$(filter 1,$(KL_DEVELOPER)),$(MAKE) -C $(BR_SRC) O=$(BR_OUT) olddefconfig)
	$(if $(filter 1,$(KL_RELEASE)),python3 tools/release_guard.py vars "$(BR_SRC)" "$(BR_OUT)")
	$(strip $(MAKE) -C $(BR_SRC) O=$(BR_OUT) $(BR_MAKE_JOBS) BR2_JLEVEL=$(BR2_JLEVEL))

bundle:
	BR_HOST=$(BR_HOST) ROOTTAR=$(BR_OUT)/images/rootfs.tar.gz ./build-tdm8-uac2-pb2.sh bundle $(RAUCB)

# The work folders are cleared first, so a stopped run can be run again; the
# card itself is never overwritten.
sd:
	@test -n "$(LOADERS)" || { echo 'usage: make sd LOADERS=DIR' >&2; exit 1; }
	rm -rf $(SD_WORK)
	mkdir -p $(SD_WORK)
	$(BR_HOST)/bin/unsquashfs -d $(SD_WORK)/raucb $(RAUCB)
	BR_HOST=$(BR_HOST) ./build-tdm8-uac2-pb2.sh bootdir $(LOADERS) $(SD_WORK)/boot
	fakeroot python3 res/sdcard/build-sdcard.py --genimage $(BR_HOST)/bin/genimage \
		--rootfs-tar $(SD_WORK)/raucb/rootfs.tar.gz --boot-dir $(SD_WORK)/boot \
		--work-dir $(SD_WORK)/card --output-dir $(IMAGES)/sd
	xz -T8 -2 -k $(IMAGES)/sd/sdcard-$(BSP_VERSION).img

sd-sk:
	@test -n "$(LOADERS)" || { echo 'usage: make sd-sk LOADERS=DIR' >&2; exit 1; }
	./build-tdm8-uac2-sk.sh sdcard $(RAUCB) $(LOADERS) $(IMAGES)/sk

receipt:
	python3 tools/build-receipt.py --version "$(BSP_VERSION)" --images $(IMAGES) \
		--br-src $(BR_SRC) --br-host $(BR_HOST) --loaders $(LOADERS)

# One run, so the receipt records the host and tools that built the images.
# Every package is built for it from its pinned source, in an output folder no
# earlier build has touched, and without ccache: a reused tree kept a stale
# package once. The checks (tools/release_guard.py) run before the kernel,
# before the first package and before the bundle.
release:
	@test -n "$(LOADERS)" || { echo 'usage: make release LOADERS=DIR [SK_LOADERS=DIR]' >&2; exit 1; }
	@test "$(KL_DEVELOPER)" != 1 || { echo 'make release: KL_DEVELOPER=1 is for developer builds' >&2; exit 1; }
	python3 tools/release_guard.py claim "$(BR_OUT)" "$(BR_SRC)"
	$(MAKE) kernel rootfs KL_RELEASE=1
	python3 tools/release_guard.py built "$(BR_OUT)"
	$(MAKE) bundle sd LOADERS=$(LOADERS)
	$(if $(SK_LOADERS),$(MAKE) sd-sk LOADERS=$(SK_LOADERS))
	$(MAKE) receipt LOADERS="$(strip $(LOADERS) $(SK_LOADERS))"

check:
	PATCHED_KERNEL=$(PATCHED_KERNEL) FLEXPTP_TREE=$(FLEXPTP_TREE) tools/local-ci.sh
