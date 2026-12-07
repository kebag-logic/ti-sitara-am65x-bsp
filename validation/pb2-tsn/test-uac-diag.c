// SPDX-License-Identifier: GPL-2.0+
#include "u_audio_diag.h"
#include <assert.h>
#include <errno.h>
#include <stdio.h>
static struct uac_diag_endpoint endpoints[3];
int main(void)
{
	uac_diag_note(&endpoints[0], -EXDEV, 100);
	uac_diag_note(&endpoints[0], -EXDEV, 200);
	uac_diag_note(&endpoints[1], -ESHUTDOWN, 150);
	uac_diag_note(&endpoints[2], -ECONNRESET, 160);
	assert(endpoints[0].error[EXDEV].count == 2);
	assert(endpoints[0].error[EXDEV].last_ns == 200);
	assert(endpoints[1].error[EXDEV].count == 0);
	assert(endpoints[1].error[ESHUTDOWN].count == 1);
	assert(endpoints[2].error[ECONNRESET].count == 1);
	uac_diag_note(&endpoints[0], 0, 300);
	assert(endpoints[0].error[0].count == 0);
	uac_diag_note(&endpoints[0], -4095, 400);
	assert(endpoints[0].error[4095].count == 1);
	uac_diag_note(&endpoints[0], -2147483647 - 1, 500);
	assert(endpoints[0].invalid.count == 1);
	puts("UAC endpoint/status separation, shutdown/reset errors, last monotonic timestamp PASS");
}
