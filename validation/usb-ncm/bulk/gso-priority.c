/* SPDX-License-Identifier: MIT */
/* Submit one UDP_SEGMENT packet containing 32 MTU-sized datagrams. */
#include <arpa/inet.h>
#include <linux/if_packet.h>
#include <net/if.h>
#include <time.h>

#include <netinet/udp.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
int main(void)
{
	char bytes[32 * 1400] = { 0 };
	struct sockaddr_in dst = { .sin_family = AF_INET,
				   .sin_port = htons(38271) };
	int size = 1400, fd = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
	inet_pton(AF_INET, "192.0.2.2", &dst.sin_addr);
	for (unsigned int i = 0; i < 32; ++i)
		bytes[i * 1400] = i;
	unsigned char ctl[60] = { 2, 0,	   0,	 0x12, 0x34, 3,	   2,	0,
				  0, 0x12, 0x34, 1,    0x22, 0xf0, 0xfa };
	memcpy(ctl + 30, "CTL!", 4);
	ctl[35] = 64;
	int ctl_fd = socket(AF_PACKET, SOCK_RAW, htons(0x22f0));
	struct sockaddr_ll to = { .sll_family = AF_PACKET,
				  .sll_protocol = htons(0x22f0),
				  .sll_ifindex = if_nametoindex("cap0"),
				  .sll_halen = 6 };
	struct timespec stamps[3];
	clock_gettime(CLOCK_REALTIME, &stamps[0]);
	if (fd < 0 ||
	    setsockopt(fd, IPPROTO_UDP, UDP_SEGMENT, &size, sizeof(size)) ||
	    sendto(fd, bytes, sizeof(bytes), 0, (void *)&dst, sizeof(dst)) !=
		    sizeof(bytes)) {
		perror("UDP_SEGMENT");
		return 1;
	}
	clock_gettime(CLOCK_REALTIME, &stamps[1]);
	usleep(30000);
	if (sendto(ctl_fd, ctl, sizeof(ctl), 0, (void *)&to, sizeof(to)) !=
	    sizeof(ctl)) {
		perror("ADP");
		return 1;
	}
	clock_gettime(CLOCK_REALTIME, &stamps[2]);
	for (int i = 0; i < 3; i++)
		printf("%d %ld.%09ld\n", i, stamps[i].tv_sec,
		       stamps[i].tv_nsec);
	return close(ctl_fd) || close(fd);
}
