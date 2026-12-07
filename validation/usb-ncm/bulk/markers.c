/* SPDX-License-Identifier: MIT */
/* Send identifiable Ethernet test frames to the other end of the dummy bus.
 * Per round all BE frames enter first, then ADP/AECP/ACMP, then rejects.
 * The receiver can therefore distinguish priority service from FIFO.
 */
#include <arpa/inet.h>
#include <errno.h>
#include <linux/if_ether.h>
#include <linux/if_packet.h>
#include <net/if.h>
#include <netinet/ether.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <unistd.h>

static void fail(const char *msg)
{
	perror(msg);
	exit(1);
}

/* Mirror the production controller's protocol-specific socket. ETH_P_ALL
 * capture alone leaves these packets without an EtherType consumer.
 */
static int receive_control(const char *dev)
{
	struct sockaddr_ll addr = {.sll_family = AF_PACKET, .sll_protocol = htons(0x22f0),
				   .sll_ifindex = if_nametoindex(dev)};
	unsigned char frame[ETH_FRAME_LEN];
	int fd = socket(AF_PACKET, SOCK_RAW, addr.sll_protocol);
	int received = 0;

	if (fd < 0 || bind(fd, (struct sockaddr *)&addr, sizeof(addr)))
		fail("bind AVDECC");
	alarm(30);
	while (received < 18) {
		ssize_t len = recv(fd, frame, sizeof(frame), 0);

		if (len < 0)
			fail("recv AVDECC");
		if (len >= 36 && !memcmp(frame + 30, "CTL!", 4) &&
		    frame[35] >= 64 && frame[35] <= 66)
			received++;
	}
	return close(fd) < 0;
}

int main(int argc, char **argv)
{
	unsigned char frame[ETH_FRAME_LEN] = {0};
	struct sockaddr_ll to = {.sll_family = AF_PACKET, .sll_halen = ETH_ALEN};
	struct ifreq ifr = {0};
	struct ether_addr dst;
	int fd;

	if (argc == 3 && !strcmp(argv[2], "receive"))
		return receive_control(argv[1]);
	if ((argc != 3 && (argc != 4 || strcmp(argv[3], "control"))) || strlen(argv[1]) >= IFNAMSIZ || !ether_aton_r(argv[2], &dst))
		return 2;
	fd = socket(AF_PACKET, SOCK_RAW, htons(ETH_P_ALL));
	if (fd < 0)
		fail("socket");
	strcpy(ifr.ifr_name, argv[1]);
	if (ioctl(fd, SIOCGIFHWADDR, &ifr) < 0)
		fail("SIOCGIFHWADDR");
	to.sll_ifindex = if_nametoindex(argv[1]);
	memcpy(to.sll_addr, &dst, ETH_ALEN);
	memcpy(frame, &dst, ETH_ALEN);
	memcpy(frame + ETH_ALEN, ifr.ifr_hwaddr.sa_data, ETH_ALEN);
	memcpy(frame + 30, "CTL!", 4);

	/* ADP, AECP and ACMP, followed by MAAP, AVTP media, gPTP, MSRP
	 * and MVRP. Only the gadget-to-host probe sends the reject cases.
	 */
	static const struct {
		unsigned short type;
		unsigned char subtype;
	} probes[] = {
		{0x22f0, 0xfa}, {0x22f0, 0xfb}, {0x22f0, 0xfc},
		{0x22f0, 0xfe}, {0x22f0, 0x00}, {0x88f7, 0}, {0x22ea, 0}, {0x88f5, 0}
	};
	int first = argc == 4 ? 64 : 0;
	int end = argc == 4 ? 67 : 64 + (int)(sizeof(probes) / sizeof(probes[0]));

	for (int round = 0; round < 6; round++) {
		for (int n = first; n < end; n++) {
			unsigned short type = ETH_P_IP;
			size_t size = sizeof(frame);

			frame[14] = 0x45;
			if (n >= 64) {
				type = probes[n - 64].type;
				frame[14] = probes[n - 64].subtype;
				size = ETH_ZLEN;
			}
			frame[12] = type >> 8;
			frame[13] = type;
			frame[34] = round;
			frame[35] = n;
			to.sll_protocol = htons(type);
			if (sendto(fd, frame, size, 0, (struct sockaddr *)&to, sizeof(to)) < 0 &&
			    (errno != ENOBUFS || (n >= 64 && n < 67)))
				fail("sendto");
		}
		usleep(250000);
	}
	return close(fd) < 0;
}
