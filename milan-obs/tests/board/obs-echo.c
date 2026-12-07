/* SPDX-License-Identifier: Apache-2.0
 * SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
 * obs-echo <port> <cpu> <fifo-prio> <seconds>: the board side of the AECP-like
 * request loop (aecp-like-client.py): answers each UDP request at once, from a
 * thread placed like milan-ctrld (AVB_RT_CPU, AVB_CTRLD_PRIO). Board-check
 * helper, not installed. */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <netinet/in.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>

int main(int argc, char **argv)
{
	struct sockaddr_in a = { .sin_family = AF_INET }, from;
	struct timeval tv = { 1, 0 };
	struct sched_param sp;
	cpu_set_t set;
	char buf[1500];
	long n = 0;
	time_t end;
	int s;

	if (argc != 5)
		return fprintf(stderr, "usage: obs-echo <port> <cpu> <fifo-prio> <seconds>\n"), 2;
	CPU_ZERO(&set);
	CPU_SET(atoi(argv[2]), &set);
	sp.sched_priority = atoi(argv[3]);
	if (sched_setaffinity(0, sizeof set, &set) || sched_setscheduler(0, SCHED_FIFO, &sp))
		return perror("obs-echo"), 1;
	a.sin_port = htons((unsigned short)atoi(argv[1]));
	s = socket(AF_INET, SOCK_DGRAM, 0);
	if (s < 0 || bind(s, (struct sockaddr *)&a, sizeof a))
		return perror("obs-echo bind"), 1;
	setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof tv);
	end = time(NULL) + atoi(argv[4]);
	while (time(NULL) < end) {
		socklen_t fl = sizeof from;
		ssize_t r = recvfrom(s, buf, sizeof buf, 0, (struct sockaddr *)&from, &fl);

		if (r > 0 && sendto(s, buf, (size_t)r, 0, (struct sockaddr *)&from, fl) == r)
			n++;
	}
	printf("obs-echo answered %ld\n", n);
	return 0;
}
