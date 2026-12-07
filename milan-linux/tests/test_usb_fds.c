// SPDX-License-Identifier: Apache-2.0
// The USB link worker observes usb0 for the daemon's whole life. Its descriptor
// count must be steady while it runs (the farm's leak check samples ctrld's fds)
// and must return to the pre-open count once the worker is stopped. The
// worker's 250 ms period is shortened here so many observations are sampled.
#define _GNU_SOURCE
#include "usb_control.h"
#include <dirent.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <sys/epoll.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

static pthread_t main_thread;
static atomic_uint worker_cycles;
int __real_usleep(useconds_t);
int __wrap_usleep(useconds_t usec)
{
	if (!pthread_equal(pthread_self(), main_thread)) {
		atomic_fetch_add(&worker_cycles, 1);
		usec = 200;
	}
	return __real_usleep(usec);
}

static int fd_dir;
static unsigned count_fds(void)
{
	char buf[4096];
	unsigned n = 0;
	lseek(fd_dir, 0, SEEK_SET);
	for (long len; (len = syscall(SYS_getdents64, fd_dir, buf, sizeof buf)) > 0;) {
		for (long off = 0; off < len;) {
			const struct dirent64 *d = (const struct dirent64 *)(buf + off);
			if (d->d_name[0] != '.') ++n;
			off += d->d_reclen;
		}
	}
	return n;
}

static double seconds(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec + t.tv_nsec / 1e9;
}

int main(void)
{
	main_thread = pthread_self();
	fd_dir = open("/proc/self/fd", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
	struct softfab sf = {.ep_fd = epoll_create1(EPOLL_CLOEXEC)};
	struct adp_entity entity = {.entity_id = 0x020000fffe000001, .mac = 0x020000000001};
	struct usb_control u;
	unsigned before = count_fds();
	usb_control_open(&u, &sf, &entity);
	unsigned low = ~0u, high = 0, samples = 0;
	for (double end = seconds() + 1.5; seconds() < end; ++samples) {
		unsigned n = count_fds();
		low = n < low ? n : low;
		high = n > high ? n : high;
	}
	usb_control_close(&u);
	unsigned after = count_fds();
	close(sf.ep_fd);
	printf("USB link worker fds: before %u, running min %u max %u (%u samples, %u cycles), after stop %u\n",
	       before, low, high, samples, atomic_load(&worker_cycles), after);
	return low != high || after != before;
}
