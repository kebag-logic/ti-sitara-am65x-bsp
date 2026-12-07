/* SPDX-License-Identifier: Apache-2.0
 * SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
 * PRU image: code only; the data RAM block is written by Linux at run time. */
ENTRY(_start)
SECTIONS {
  .text 0x0 : { *(.text*) }
  /DISCARD/ : { *(.data*) *(.bss*) }
}
