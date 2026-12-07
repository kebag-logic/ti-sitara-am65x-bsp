// SPDX-License-Identifier: Apache-2.0
#ifndef MILAN_DIAGNOSTICS_H
#define MILAN_DIAGNOSTICS_H
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>

// The bridge launcher sets this once before starting workers.
static inline bool diagnostics_requested(void)
{
    const char *value = getenv("AVB_DIAGNOSTICS");
    return value && strcmp(value, "1") == 0;
}
#endif
