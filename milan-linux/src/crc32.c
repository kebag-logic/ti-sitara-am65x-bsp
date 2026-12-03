// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// crc32.c - see crc32.h.

#include "crc32.h"

uint32_t crc32(const uint8_t *data, size_t bytes)
{
	uint32_t crc = UINT32_MAX;
	for (size_t n = 0; n < bytes; ++n) {
		crc ^= data[n];
		for (unsigned bit = 0; bit < 8u; ++bit) {
			crc = (crc >> 1) ^ ((0u - (crc & 1u)) & 0xedb88320u);
		}
	}
	return ~crc;
}
