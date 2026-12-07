// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
//
// test-milan-napi.sh's probe: milan-napi's own NAPI_GET by ID (napi_list.c's
// talk, put_attr and napi_pid), for each NAPI ID on the command line, against
// the running kernel. One line each: "napi <id> rc <0 or -errno> pid <pid>".
#define main milan_napi_main
#include "napi_list.c"
#undef main

int main(int argc, char **argv)
{
	int fd = socket(AF_NETLINK, SOCK_RAW | SOCK_CLOEXEC, NETLINK_GENERIC);
	if (fd < 0) {
		return 1;
	}
	struct req r;
	memset(&r, 0, sizeof r);
	r.n.nlmsg_len = NLMSG_LENGTH(GENL_HDRLEN);
	r.n.nlmsg_type = GENL_ID_CTRL;
	r.n.nlmsg_flags = NLM_F_REQUEST;
	r.g.cmd = CTRL_CMD_GETFAMILY;
	r.g.version = 1;
	put_attr(&r, CTRL_ATTR_FAMILY_NAME, NETDEV_FAMILY_NAME, sizeof NETDEV_FAMILY_NAME);
	uint16_t family = 0;
	if (talk(fd, &r, family_id, &family, CTRL_ATTR_MAX + 1) != 0 || family == 0) {
		return 1;
	}
	for (int i = 1; i < argc; i++) {
		uint32_t id = (uint32_t)strtoul(argv[i], NULL, 10);
		uint32_t pid = 0;
		memset(&r, 0, sizeof r);
		r.n.nlmsg_len = NLMSG_LENGTH(GENL_HDRLEN);
		r.n.nlmsg_type = family;
		r.n.nlmsg_flags = NLM_F_REQUEST;
		r.g.cmd = NETDEV_CMD_NAPI_GET;
		r.g.version = NETDEV_FAMILY_VERSION;
		put_attr(&r, NETDEV_A_NAPI_ID, &id, sizeof id);
		int rc = talk(fd, &r, napi_pid, &pid, NETDEV_A_NAPI_MAX + 1);
		printf("napi %u rc %d pid %u\n", id, rc, pid);
	}
	return 0;
}
