// SPDX-License-Identifier: Apache-2.0
// An absent optional USB interface must not send the control loop through
// SIOCGIFINDEX's synchronous module loader. Model that loader's observed stall.
#define _GNU_SOURCE
#include "usb_control.h"
#include <stdio.h>
#include <string.h>
#include <sys/epoll.h>
#include <time.h>
#include <unistd.h>

static unsigned module_lookups;
unsigned __wrap_if_nametoindex(const char *name)
{
	if (strcmp(name, "usb0") != 0) return 0;
	++module_lookups;
	usleep(300000);
	return 0;
}

static double seconds(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec + t.tv_nsec / 1e9;
}

int main(void)
{
	struct softfab sf = {.ep_fd = epoll_create1(EPOLL_CLOEXEC)};
	struct adp_entity entity = {.entity_id = 0x020000fffe000001, .mac = 0x020000000001};
	struct usb_control u;
	double begin = seconds();
	usb_control_open(&u, &sf, &entity);
	for (unsigned i = 0; i < 4; ++i) {
		u.refresh = 0;
		usb_control_pump(&u);
	}
	double elapsed = seconds() - begin;
	bool absent = u.fd == -1 && !u.up;
	usb_control_close(&u);
	close(sf.ep_fd);
	printf("absent USB: module-loading lookups %u, service %.3f ms, disconnected %u\n",
	       module_lookups, elapsed * 1000, absent);
	return module_lookups != 0 || !absent;
}
