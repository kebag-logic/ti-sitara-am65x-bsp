// SPDX-License-Identifier: Apache-2.0
// A delayed driver ioctl must not delay the publisher's link-rate read.
#define main mediad_main
#define ioctl delayed_ioctl
#include "../src/milan_mediad.c"
#undef ioctl
#undef main
#include <assert.h>
static unsigned calls;
int delayed_ioctl(int fd, unsigned long req, ...)
{
 (void)fd; (void)req; calls++; usleep(200000); errno=EIO; return -1;
}
int64_t talker_pace_ns(uint64_t bps) { return 1522ULL*8*1000000000ULL/bps; }
int main(void)
{
 opt.ifname="lo";
 struct timespec a,b;
 clock_gettime(CLOCK_MONOTONIC,&a);
 int64_t pace=0; pace_from_link(&pace);
 clock_gettime(CLOCK_MONOTONIC,&b);
 long elapsed=(b.tv_sec-a.tv_sec)*1000000000L+b.tv_nsec-a.tv_nsec;
 printf("publisher pace read: %ld ns, ioctl calls %u\n",elapsed,calls);
 assert(calls==0); assert(elapsed<100000000);
 return 0;
}
