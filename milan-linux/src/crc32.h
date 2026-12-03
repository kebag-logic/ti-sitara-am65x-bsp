// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// crc32.h - CRC-32/ISO-HDLC (the AEM image manifest's, and the binding log's
// records', binding_log.h): reflected polynomial 0xEDB88320, initial value and
// final XOR 0xFFFFFFFF.

#ifndef MILAN_CRC32_H
#define MILAN_CRC32_H

#include <stddef.h>
#include <stdint.h>

uint32_t crc32(const uint8_t *data, size_t bytes);

#endif // MILAN_CRC32_H
