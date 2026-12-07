/* SPDX-License-Identifier: Apache-2.0
 * SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
 * M4F memory map: code in IRAM, the command block at the DRAM base, the
 * remoteproc resource table at the base of the M4F's DDR carve-out. */
ENTRY(reset)
MEMORY {
    IRAM (rx) : ORIGIN = 0x00000000, LENGTH = 192K
    DRAM (rw) : ORIGIN = 0x00030000, LENGTH = 64K
    RSC (r)   : ORIGIN = 0x9cc00000, LENGTH = 4K
}
SECTIONS {
    .vectors : { KEEP(*(.vectors)) } > IRAM
    .text : { *(.text*) *(.rodata*) } > IRAM
    .cmdblk (NOLOAD) : { KEEP(*(.cmdblk)) } > DRAM
    .data : { *(.data*) } > DRAM
    .bss (NOLOAD) : {
        . = ALIGN(4); __bss_start__ = .;
        *(.bss*) *(COMMON)
        . = ALIGN(4); __bss_end__ = .;
    } > DRAM
    .resource_table : { KEEP(*(.resource_table)) } > RSC
    /DISCARD/ : { *(.ARM.exidx*) *(.ARM.extab*) }
    __stack_top__ = ORIGIN(DRAM) + LENGTH(DRAM);
    ASSERT(ADDR(.cmdblk) == 0x30000, "cmdblk must be at the DRAM base")
    ASSERT(SIZEOF(.data) == 0, "no initialised data: nothing copies it")
    ASSERT(__bss_end__ + 4096 <= __stack_top__, "M4F stack budget exceeded")
}
