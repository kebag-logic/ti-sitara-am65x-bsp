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

.PHONY: help kernel kernel-myir loaders-pb2 loaders-sk loaders-myir \
	build-pb2 build-sk build-myir rootfs bundle sd sd-sk receipt release check

help:
	@echo 'Development: make dev-config, dev-kernel, dev-dtb, dev-module, dev-pkg, dev-overlay BOARD=pb2|sk|myir'
	@echo '  PB2 and SK only: dev-milan, dev-flexptpd, rollback-slot HOST=alias'
	@echo '  deploy-... adds HOST=alias. See docs/developer/build-one-piece.md. Host loop: make sim'
	@echo 'The release images, in this order (docs/build/reproducible-build.md):'
	@echo '  make kernel            the kernel and device trees of the PocketBeagle 2 and the SK'
	@echo '  make rootfs            the root file system and its host tools (BR2_JLEVEL=N)'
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
	@echo 'Variables: BR_SRC BR_OUT BR_HOST IMAGES LOADERS SK_LOADERS PATCHED_KERNEL FLEXPTP_TREE;'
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

rootfs:
	$(MAKE) -C $(BR_SRC) O=$(BR_OUT) BR2_EXTERNAL=$(CURDIR)/br2-external bb_pocketbeagle2_avb_defconfig
	$(MAKE) -C $(BR_SRC) O=$(BR_OUT) $(if $(BR2_JLEVEL),BR2_JLEVEL=$(BR2_JLEVEL))
	$(MAKE) -C $(BR_SRC) O=$(BR_OUT) host-rauc host-squashfs host-genimage host-dosfstools host-mtools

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
release:
	@test -n "$(LOADERS)" || { echo 'usage: make release LOADERS=DIR [SK_LOADERS=DIR]' >&2; exit 1; }
	$(MAKE) kernel rootfs bundle sd LOADERS=$(LOADERS)
	$(if $(SK_LOADERS),$(MAKE) sd-sk LOADERS=$(SK_LOADERS))
	$(MAKE) receipt LOADERS="$(strip $(LOADERS) $(SK_LOADERS))"

check:
	PATCHED_KERNEL=$(PATCHED_KERNEL) FLEXPTP_TREE=$(FLEXPTP_TREE) tools/local-ci.sh

# Opt in explicitly. Only these targets use BOARD as a profile.
pieces := kernel dtb module pkg milan flexptpd overlay
dev_targets := $(addprefix dev-,$(pieces)) $(addprefix deploy-,$(pieces)) dev-config rollback-slot
.PHONY: $(dev_targets) sim
$(dev_targets):
	@tools/dev-piece.sh $@

sim:
	@cd milan-linux && { test -n "$${MILAN_FPGA:-}" || tools/fetch-milan-fpga.sh; }
	$(MAKE) -C milan-linux O=build all
	milan-linux/tests/run-netns-loop.sh milan-linux/build
