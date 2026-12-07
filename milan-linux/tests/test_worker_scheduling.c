// SPDX-License-Identifier: Apache-2.0
// Compile each production worker entry separately, without its daemon main.
#if WORKER == 1
#include "../src/media.c"
#define WORKER_NAME "milan-rx-trace"
#define WORKER_ENTRY trace_main
#elif WORKER == 2
#include "../src/crf_rx.c"
#define WORKER_NAME "milan-crf-mcast"
#define WORKER_ENTRY membership_main
#elif WORKER == 3
#define main mediad_main
#include "../src/milan_mediad.c"
#undef main
#define WORKER_NAME "milan-link"
#define WORKER_ENTRY link_main
#elif WORKER == 4
#include "../src/listener.c"
#define WORKER_NAME "milan-rx-filter"
#define WORKER_ENTRY filter_main
#endif
#include <assert.h>
#include <dirent.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/resource.h>

static int worker_nice(void)
{
	DIR *d = opendir("/proc/self/task");
	assert(d);
	struct dirent *e;
	int value = -100;
	while ((e = readdir(d))) {
		char path[512], name[64];
		snprintf(path, sizeof path, "/proc/self/task/%s/comm", e->d_name);
		FILE *f = fopen(path, "r");
		if (!f) continue;
		if (fgets(name, sizeof name, f) && !strcmp(name, WORKER_NAME "\n")) {
			errno = 0;
			value = getpriority(PRIO_PROCESS, (id_t)strtol(e->d_name, NULL, 10));
			assert(errno == 0);
		}
		fclose(f);
	}
	closedir(d);
	return value;
}

int main(void)
{
	struct sched_param original, fifo = {.sched_priority = 1};
	int original_policy;
	assert(pthread_getschedparam(pthread_self(), &original_policy, &original) == 0);
	int rc = pthread_setschedparam(pthread_self(), SCHED_FIFO, &fifo);
	if (rc == EPERM || rc == EACCES)
		printf("SKIP %s: FIFO creator unavailable (%s); checking ordinary creator\n", WORKER_NAME, strerror(rc));
	else assert(rc == 0);
	int creator_policy;
	struct sched_param creator;
	assert(pthread_getschedparam(pthread_self(), &creator_policy, &creator) == 0);
	assert(rc != 0 || creator_policy == SCHED_FIFO);
	void *arg = NULL;
#if WORKER == 2
	struct crf_rx x = {0};
	atomic_store(&x.membership_fd, -1);
	arg = &x;
#elif WORKER == 3
	opt.ifname = "lo";
#elif WORKER == 4
	struct listener_filter f = {.wake = eventfd(0, EFD_CLOEXEC)};
	assert(f.wake >= 0);
	atomic_init(&f.fd, -1);
	arg = &f;
#endif
	pthread_t worker;
	// Default attributes deliberately reproduce FIFO inheritance.
	assert(pthread_create(&worker, NULL, WORKER_ENTRY, arg) == 0);
	int policy = -1, priority = -100;
	struct sched_param observed;
	for (unsigned i = 0; i < 1000; ++i) {
		assert(pthread_getschedparam(worker, &policy, &observed) == 0);
		priority = worker_nice();
		if (policy == SCHED_OTHER && priority == 10) break;
		usleep(1000);
	}
	assert(policy == SCHED_OTHER && observed.sched_priority == 0);
	assert(priority == 10);
	// The worker must not demote its creator.
	int after;
	assert(pthread_getschedparam(pthread_self(), &after, &creator) == 0);
	assert(after == creator_policy);
	assert(pthread_setschedparam(pthread_self(), original_policy, &original) == 0);
#if WORKER == 1
	atomic_store(&trace_exit, true);
#elif WORKER == 2
	atomic_store(&x.stop, true);
#elif WORKER == 3
	atomic_store(&link_stop, true);
#elif WORKER == 4
	atomic_store(&f.stop, true);
	assert(eventfd_write(f.wake, 1) == 0);
#endif
	assert(pthread_join(worker, NULL) == 0);
	printf("PASS %s: creator=%s worker=SCHED_OTHER nice=10\n", WORKER_NAME,
	       rc == 0 ? "SCHED_FIFO" : "ordinary (FIFO SKIPPED)");
	return 0;
}
