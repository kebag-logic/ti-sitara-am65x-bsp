// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// thread_end.h - a worker's end, which the thread that joins it can wait for
// to a deadline. pthread_join has no bound, and a best-effort worker that CPU 0
// under load does not run may end seconds after it was told to stop: milan-
// ctrld's exit, which must end inside milan-bridge.sh's grace with its
// departure summary logged, then leaves it running (the process is exiting)
// instead of waiting for it.
//
// The worker calls thread_end_mark as the last thing it does; the joiner calls
// thread_join_within. The lock inherits the waiter's priority, so a real-time
// joiner never waits on a preempted best-effort worker's mark.
//
// With a bound, the joiner never calls pthread_join: past its mark the worker
// still unlocks e and exits, and CPU 0 may not run it for that either (the
// kernel's wait for a thread's exit has no priority inheritance). It is
// detached instead, as it is when its mark does not come in time. So whatever
// a worker may still touch after a bounded join, e included, must outlive the
// process: static, never on a stack, never freed (milan-ctrld's usb, blog,
// maap_saved; identify's worker_end).

#ifndef MILAN_THREAD_END_H
#define MILAN_THREAD_END_H

#include <errno.h>
#include <limits.h>
#include <pthread.h>
#include <stdbool.h>
#include <time.h>

#define THREAD_END_FOREVER UINT_MAX     // thread_join_within: no bound

struct thread_end {
	pthread_mutex_t mu;
	pthread_cond_t cv;              // on CLOCK_MONOTONIC
	bool done;
};

// Before the worker starts. 0, or an errno value.
static inline int thread_end_init(struct thread_end *e)
{
	e->done = false;
	pthread_mutexattr_t ma;
	pthread_mutexattr_init(&ma);
	pthread_mutexattr_setprotocol(&ma, PTHREAD_PRIO_INHERIT);
	int rc = pthread_mutex_init(&e->mu, &ma);
	pthread_mutexattr_destroy(&ma);
	if (rc != 0) {
		return rc;
	}
	pthread_condattr_t ca;
	pthread_condattr_init(&ca);
	pthread_condattr_setclock(&ca, CLOCK_MONOTONIC);
	rc = pthread_cond_init(&e->cv, &ca);
	pthread_condattr_destroy(&ca);
	if (rc != 0) {
		pthread_mutex_destroy(&e->mu);
	}
	return rc;
}

// The worker's last act.
static inline void thread_end_mark(struct thread_end *e)
{
	pthread_mutex_lock(&e->mu);
	e->done = true;
	pthread_cond_broadcast(&e->cv);
	pthread_mutex_unlock(&e->mu);
}

// Wait at most budget_ms for t to mark its end: 0 once it has, -ETIMEDOUT if
// it has not; either way t is detached and goes on, with e and everything it
// uses, until the process exits. THREAD_END_FOREVER waits however long, then
// joins t and destroys e: e can be made again (thread_end_init).
static inline int thread_join_within(pthread_t t, struct thread_end *e, unsigned budget_ms)
{
	struct timespec until;
	clock_gettime(CLOCK_MONOTONIC, &until);
	until.tv_sec += budget_ms / 1000u;
	until.tv_nsec += (long)(budget_ms % 1000u) * 1000000L;
	if (until.tv_nsec >= 1000000000L) {
		until.tv_sec++;
		until.tv_nsec -= 1000000000L;
	}
	pthread_mutex_lock(&e->mu);
	while (!e->done) {
		if (budget_ms == THREAD_END_FOREVER) {
			pthread_cond_wait(&e->cv, &e->mu);
		} else if (pthread_cond_timedwait(&e->cv, &e->mu, &until) != 0) {
			break;
		}
	}
	bool done = e->done;
	pthread_mutex_unlock(&e->mu);
	if (budget_ms != THREAD_END_FOREVER) {
		pthread_detach(t);
		return done ? 0 : -ETIMEDOUT;
	}
	pthread_join(t, NULL);
	pthread_cond_destroy(&e->cv);
	pthread_mutex_destroy(&e->mu);
	return 0;
}

#endif // MILAN_THREAD_END_H
