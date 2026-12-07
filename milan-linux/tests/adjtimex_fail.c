// SPDX-License-Identifier: Apache-2.0
// LD_PRELOAD: adjtimex fails, as a kernel that refuses the read would
// (tests/run-netns-wallclock.sh)
#include <errno.h>
#include <sys/timex.h>

int adjtimex(struct timex *t)
{
	(void)t;
	errno = EPERM;
	return -1;
}
