// SPDX-License-Identifier: Apache-2.0
// Queue more than one mailbox ring while its consumer is descheduled.
// Real packet sockets, real mailbox parser, two records drained per pass.
#define _GNU_SOURCE
#include "mbx.h"
#include "softfab.h"
#include "usb_control.h"
#include <arpa/inet.h>
#include <linux/if_packet.h>
#include <net/if.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

static int burst(int fd, const uint8_t mac[6])
{
	for (unsigned i = 0; i < 100; ++i) {
		uint8_t f[64] = {0};
		memcpy(f, mac, 6);
		f[6] = 2;
		f[11] = 2;
		f[12] = 0x22;
		f[13] = 0xf0;
		f[14] = 0xfb;
		f[17] = 16;
		f[35] = (uint8_t)i;
		f[37] = 0x29;
		if (send(fd, f, sizeof f, 0) != sizeof f)
			return 1;
	}
	return 0;
}

static int exercise(bool usb)
{
	struct softfab sf;
	struct softfab_config cfg = {.ifname = "veth0", .aecp_burst = 255, .aecp_refill_ms = 1};
	if (softfab_open(&sf, &cfg) || !mbx_open())
		return 1;
	uint64_t mac = 0;
	for (unsigned i = 0; i < 6; ++i)
		mac = (mac << 8) | sf.mac[i];
	sf.model.own_mac[0] = mac;
	sf.model.filter_en = (1u << MBX_N_CH) - 1;
	struct usb_control u;
	struct adp_entity entity = {.entity_id = 0x020000fffe000001, .mac = mac};
	if (usb)
		usb_control_open(&u, &sf, &entity);
	int fd = socket(AF_PACKET, SOCK_RAW, htons(3));
	struct sockaddr_ll addr = {.sll_family = AF_PACKET,
				   .sll_protocol = htons(3),
				   .sll_ifindex = (int)if_nametoindex(usb ? "host0" : "veth1")};
	if (fd < 0 || bind(fd, (struct sockaddr *)&addr, sizeof addr) || burst(fd, sf.mac))
		return 1;
	unsigned received = 0, wrong = 0;
	for (unsigned pass = 0; pass < 100; ++pass) {
		softfab_pump(&sf, false);
		if (usb)
			usb_control_pump(&u);
		for (unsigned k = 0; k < 2; ++k) {
			struct mbx_frame f;
			if (mbx_rx_take(MBX_CH_AECP, &f) != MBX_STATUS_OK)
				break;
			wrong += f.len != 64 || f.bytes[35] != received;
			received++;
		}
	}
	unsigned drops = sf.model.ch[MBX_CH_AECP].rx_drop;
	printf("%s: received %u/100 in order errors %u mailbox drops %u\n", usb ? "USB" : "Ethernet", received, wrong,
	       drops);
	if (usb)
		usb_control_close(&u);
	softfab_close(&sf);
	close(fd);
	return received != 100 || wrong || drops;
}
int main(void)
{
	int a = exercise(false);
	int b = exercise(true);
	return a || b;
}
