// SPDX-License-Identifier: Apache-2.0
// Interface enumeration may wait for RTNL. Inject that wait after startup;
// the active control loop must not perform the blocking operation.
#define _GNU_SOURCE
#include "usb_control.h"
#include <sys/socket.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdio.h>
#include <sys/epoll.h>
#include <unistd.h>

static pthread_t main_thread;
static atomic_bool serving;
static atomic_uint blocked_main;
ssize_t __real_recvmsg(int, struct msghdr *, int);
ssize_t __wrap_recvmsg(int fd, struct msghdr *msg, int flags)
{
	if (atomic_load(&serving)) {
		if (pthread_equal(pthread_self(), main_thread)) atomic_fetch_add(&blocked_main, 1);
		usleep(300000);
	}
	return __real_recvmsg(fd, msg, flags);
}
int main(void)
{
	main_thread = pthread_self();
	struct softfab sf = {.ep_fd = epoll_create1(EPOLL_CLOEXEC)};
	struct adp_entity entity = {.entity_id = 0x020000fffe000001, .mac = 0x020000000001};
	struct usb_control u;
	usb_control_open(&u, &sf, &entity);
	atomic_store(&serving, true);
	for (unsigned i = 0; i < 4; ++i) {
		u.refresh = 0;
		usb_control_pump(&u);
	}
	unsigned blocked = atomic_load(&blocked_main);
	usb_control_close(&u);
	close(sf.ep_fd);
	printf("USB refresh: blocking enumerations on active control loop %u\n", blocked);
	return blocked != 0;
}
