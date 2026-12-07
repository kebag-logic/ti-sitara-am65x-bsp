# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
#
# milan-obs: PRU and M4F firmware, the Linux tool, host tests.
#   make [O=dir] fw tools      PRU_PREFIX=pru-elf-  M4_PREFIX=arm-none-eabi-  CC=<target cc>
#   make [O=dir] test          host tests (host cc, python3, dtc/fdtoverlay)
#   make install DESTDIR=...   /usr/sbin/milan-obs, /lib/firmware/milan-obs/*

O ?= build
PRU_PREFIX ?= pru-elf-
M4_PREFIX ?= arm-none-eabi-
CC ?= cc
HOSTCC ?= cc
CFLAGS ?= -O2
DTC ?= dtc
WARN = -Wall -Wextra -Werror
M4_CFLAGS = -std=c11 -O2 $(WARN) -mcpu=cortex-m4 -mthumb -mfloat-abi=soft -ffreestanding \
	-fno-builtin -fno-tree-loop-distribute-patterns -Iinclude -Ifw/m4f

FW = $(O)/obs-pru0.elf $(O)/obs-pru1.elf $(O)/obs-m4f.elf
TOOL_SRC = tools/milan-obs.c tools/obs_lib.c

all: fw tools
fw: $(FW)
tools: $(O)/milan-obs
dtbo: $(O)/k3-am62-pocketbeagle2-milan-obs.dtbo

$(O):
	mkdir -p $@

$(O)/obs-pru%.elf: fw/pru/obs_pru.S fw/pru/pru.ld | $(O)
	$(PRU_PREFIX)as --defsym PRU_ID=$* -o $(O)/obs-pru$*.o $<
	$(PRU_PREFIX)ld -T fw/pru/pru.ld -o $@ $(O)/obs-pru$*.o

$(O)/obs-m4f.elf: fw/m4f/obs_m4f.c fw/m4f/collect.c fw/m4f/collect.h fw/m4f/m4f.ld include/milan_obs.h | $(O)
	$(M4_PREFIX)gcc $(M4_CFLAGS) -nostdlib -Wl,--build-id=none -T fw/m4f/m4f.ld \
		fw/m4f/obs_m4f.c fw/m4f/collect.c -o $@

$(O)/milan-obs: $(TOOL_SRC) tools/obs_lib.h include/milan_obs.h | $(O)
	$(CC) -std=gnu11 $(CFLAGS) $(WARN) -Iinclude $(LDFLAGS) -o $@ $(TOOL_SRC)

$(O)/k3-am62-pocketbeagle2-milan-obs.dtbo: dts/k3-am62-pocketbeagle2-milan-obs.dtso | $(O)
	$(DTC) -@ -I dts -O dtb -o $@ $<

test: | $(O)
	$(HOSTCC) -std=gnu11 -O2 $(WARN) -fsanitize=address,undefined -Iinclude -Ifw/m4f -Itools \
		-o $(O)/test-collect tests/test_collect.c fw/m4f/collect.c tools/obs_lib.c
	$(O)/test-collect
	python3 tests/test_abi.py
	python3 tests/test_ab_compare.py
	python3 tests/test_block_order.py
	python3 tests/test_memops.py
	sh tests/test_dtbo.sh $(O)
	sh tests/test_init.sh

install: all
	install -D -m 0755 $(O)/milan-obs $(DESTDIR)/usr/sbin/milan-obs
	install -D -m 0644 $(O)/obs-pru0.elf $(DESTDIR)/lib/firmware/milan-obs/obs-pru0.elf
	install -D -m 0644 $(O)/obs-pru1.elf $(DESTDIR)/lib/firmware/milan-obs/obs-pru1.elf
	install -D -m 0644 $(O)/obs-m4f.elf $(DESTDIR)/lib/firmware/milan-obs/obs-m4f.elf
	install -D -m 0755 init/S97milan-obs $(DESTDIR)/etc/init.d/S97milan-obs
	install -D -m 0644 init/milan-obs.env $(DESTDIR)/etc/milan-obs/milan-obs.env

clean:
	rm -rf $(O)

.PHONY: all fw tools dtbo test install clean
