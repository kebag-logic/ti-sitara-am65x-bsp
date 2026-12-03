// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// cushion.c - see cushion.h.

#include "cushion.h"

unsigned cushion_max(unsigned target, unsigned max, unsigned long buffer, unsigned fpp)
{
	if (buffer != 0) {
		unsigned long room = buffer > CUSHION_SPARE ? buffer - CUSHION_SPARE : 0;
		if (max > room) {
			max = (unsigned)room;
		}
	}
	return max > target + fpp ? max : 0;
}
