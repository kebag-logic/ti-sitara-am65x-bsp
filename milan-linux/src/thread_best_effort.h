// SPDX-License-Identifier: Apache-2.0
#ifndef MILAN_THREAD_BEST_EFFORT_H
#define MILAN_THREAD_BEST_EFFORT_H

#include <errno.h>
#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <sys/resource.h>

// Call once at worker entry, before any work. A default pthread inherits its
// creator's FIFO policy; nice alone cannot demote that policy. On Linux, zero
// selects the calling thread for setpriority, leaving class A threads alone.
static inline void thread_make_best_effort(const char *name)
{
	(void)pthread_setname_np(pthread_self(), name);
	struct sched_param sp = {.sched_priority = 0};
	int policy_error = pthread_setschedparam(pthread_self(), SCHED_OTHER, &sp);
	errno = 0;
	int priority_error = setpriority(PRIO_PROCESS, 0, 10) == -1 ? errno : 0;
	if (policy_error || priority_error)
		fprintf(stderr, "%s: best-effort scheduling failed: policy=%s, nice=%s\n",
			name, policy_error ? strerror(policy_error) : "ok",
			priority_error ? strerror(priority_error) : "ok");
}

#endif
