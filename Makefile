# Entry points over the build scripts. Each target runs the commands the docs
# give (docs/build/reproducible-build.md, docs/integrator/image-build.md), so
# the scripts stay the source of truth. Targets do not depend on each other:
# run them in the order `make help` lists.
#
# Make passes a variable set on its command line to the scripts too, so this
# file names none that a script reads otherwise (BOARD, VERSION, OUT).

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT

SHELL := /bin/bash
.SHELLFLAGS := -euo pipefail -c

BR_SRC ?= $(abspath ../buildroot)
BR_OUT ?= $(abspath ../buildroot-pb2)
BR_HOST ?= $(BR_OUT)/host
PATCHED_KERNEL ?= $(abspath linux)
IMAGES ?= $(abspath images)
BSP_VERSION = $(shell python3 tools/version.py version)
RAUCB = $(IMAGES)/bosphorus-$(BSP_VERSION).raucb

.PHONY: help build-pb2 build-sk build-myir rootfs bundle sd sd-sk check

help:
	@echo 'make build-pb2   loaders (./build.sh PB2), then the one kernel and the'
	@echo '                 device trees of the PocketBeagle 2 and the SK'
	@echo 'make build-sk    loaders (./build.sh SK), then the same kernel and trees'
	@echo 'make build-myir  loaders (./build.sh MYIR), then the MYIR kernel and tree'
	@echo 'make rootfs      the root file system and its host tools, after the kernel'
	@echo 'make bundle      the signed RAUC bundle, IMAGES/bosphorus-VERSION.raucb'
	@echo 'make sd LOADERS=DIR     the PocketBeagle 2 factory card, from the bundle'
	@echo 'make sd-sk LOADERS=DIR  the SK factory card, from the bundle'
	@echo '                 DIR holds the pinned loaders (res/sdcard/*-loaders.sha256)'
	@echo 'make check       the host checks, tools/local-ci.sh'
	@echo 'Variables: BR_SRC BR_OUT BR_HOST IMAGES LOADERS PATCHED_KERNEL.'
	@echo 'The scripts read their own: docs/build/config-map.md.'

build-pb2:
	./build.sh PB2
	./build-tdm8-uac2-pb2.sh config
	./build-tdm8-uac2-pb2.sh dtb
	./build-tdm8-uac2-pb2.sh build

build-sk:
	./build.sh SK
	./build-tdm8-uac2-sk.sh config
	./build-tdm8-uac2-sk.sh dtb
	./build-tdm8-uac2-sk.sh build

build-myir:
	./build.sh MYIR
	./build-tdm8-uac2.sh config
	./build-tdm8-uac2.sh dtb
	./build-tdm8-uac2.sh build

rootfs:
	$(MAKE) -C $(BR_SRC) O=$(BR_OUT) BR2_EXTERNAL=$(CURDIR)/br2-external bb_pocketbeagle2_avb_defconfig
	$(MAKE) -C $(BR_SRC) O=$(BR_OUT)
	$(MAKE) -C $(BR_SRC) O=$(BR_OUT) host-rauc host-squashfs host-genimage host-dosfstools host-mtools

bundle:
	BR_HOST=$(BR_HOST) ./build-tdm8-uac2-pb2.sh bundle $(RAUCB)

sd:
	@test -n "$(LOADERS)" || { echo 'usage: make sd LOADERS=DIR' >&2; exit 1; }
	$(BR_HOST)/bin/unsquashfs -d $(IMAGES)/x $(RAUCB)
	BR_HOST=$(BR_HOST) ./build-tdm8-uac2-pb2.sh bootdir $(LOADERS) $(IMAGES)/boot
	fakeroot python3 res/sdcard/build-sdcard.py --genimage $(BR_HOST)/bin/genimage \
		--rootfs-tar $(IMAGES)/x/rootfs.tar.gz --boot-dir $(IMAGES)/boot \
		--work-dir $(IMAGES)/w --output-dir $(IMAGES)/sd
	xz -T8 -2 -k $(IMAGES)/sd/sdcard-$(BSP_VERSION).img

sd-sk:
	@test -n "$(LOADERS)" || { echo 'usage: make sd-sk LOADERS=DIR' >&2; exit 1; }
	BR_SRC=$(BR_SRC) BR_OUT=$(BR_OUT) ./build-tdm8-uac2-sk.sh sdcard $(RAUCB) $(LOADERS) $(IMAGES)/sk

check:
	PATCHED_KERNEL=$(PATCHED_KERNEL) tools/local-ci.sh
