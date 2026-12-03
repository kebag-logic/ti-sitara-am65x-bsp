// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// phy_reg.c - milan-phyreg: read registers of an interface's PHY through the
// kernel's MII ioctls (SIOCGMIIPHY, SIOCGMIIREG, SIOCSMIIREG; phylib's
// phy_mii_ioctl). avb-link.sh reads the link policy's registers with it:
// the PAUSE bits the PHY advertises and the link partner's (4, 5), and the
// EEE advertisement and the link partner's (MMD 7.60, 7.61).
//
//   milan-phyreg IFACE 4 5 7.60 7.61
//   4 0x0181
//   5 0xcde1
//   7.60 0x0000
//   7.61 0x0006
//
// REG (0-31) is a Clause 22 register, read with SIOCGMIIREG: nothing written.
//
// DEV.REG is an MMD register, read the Clause 45 way over Clause 22 (IEEE
// 802.3 22.2.4.3.11-12, Annex 22D): register 13 takes the MMD, register 14
// its address, 13 then data mode, 14 the value. The DP83867 of the Ethernet
// Cap answers Clause 22 frames only, so a Clause 45 SIOCGMIIREG cannot reach
// it. These are writes of the two access registers only, no setting of the
// PHY's; phylib writes 13, 14 and 13 again before each MMD access of its own
// (drivers/net/phy/phy-core.c mmd_phy_indirect), so it never reads what they
// held before.
//
// phylib makes its MMD accesses under the bus lock, and each ioctl here takes
// that lock only for itself, so one of phylib's could come between two of
// these steps. On the Ethernet Cap phylib makes none while the link is only
// polled (dp83867_read_status reads Clause 22 registers; with EEE off,
// genphy_c45_eee_is_active reads nothing): only config_init, autonegotiation
// and the tunables do, so do not run this beside an ethtool change of the
// interface. Even so: 13 is read back before 14 is written, 13 and 14 after
// it (the address landed), a read counts only when 13 still holds its MMD in
// data mode after it, and two whole reads must agree; after PHY_REG_TRIES
// pairs it gives up (exit 1) rather than print a value that may be another
// register's. The one window left, an access of phylib's between the read
// back of 13 and the write of 14, one ioctl apart, is reported on stderr when
// 13 shows it.
//
// The interface must be up (am65-cpsw refuses the MII ioctls of a port that
// is down). Root, or CAP_NET_ADMIN, for SIOCSMIIREG.
//
// Exit 0 = every register read, 1 = an ioctl failed or the reads never
// agreed, 2 = usage.
//
// usage: milan-phyreg IFACE REG|DEV.REG ...

#define _GNU_SOURCE
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MMD_CTRL 13            // MII_MMD_CTRL
#define MMD_DATA 14            // MII_MMD_DATA
#define MMD_CTRL_DEVAD 0x001f
#define MMD_CTRL_NOINCR 0x4000 // data, no post increment
#define PHY_REG_TRIES 5

// a PHY's Clause 22 registers: the ioctls on the board, a register file in
// the host test (tests/test_phy_reg.c)
struct mdio {
	int (*rd)(void *ctx, int reg);                   // the value, or -errno
	int (*wr)(void *ctx, int reg, uint16_t val);     // 0, or -errno
	void *ctx;
};

// MMD DEV's register REG into *val. 0, -errno, or -EAGAIN when no two reads
// agreed undisturbed. Register 14 is written only right after 13 was read
// back in address mode for DEV, and then 13 and 14 are read back again: the
// address must have landed in DEV's address register before the data is
// read. *stray is set when an access came between that read back and that
// write (13 found holding another MMD after it): the write of 14 may then
// have gone to the register that access left selected. Ends with 13 in
// address mode for DEV: a stray write of 14 then moves only an address.
static int mmd_read(const struct mdio *m, int dev, int reg, uint16_t *val, int *stray)
{
	int rc = -EAGAIN, have = 0;
	uint16_t last = 0;

	for (int i = 0; i < 2 * PHY_REG_TRIES; i++) {
		int v, c, a;

		if ((rc = m->wr(m->ctx, MMD_CTRL, dev)) < 0)
			return rc;
		if ((c = m->rd(m->ctx, MMD_CTRL)) < 0)
			return c;
		if (c != dev) {                       // another access came between
			have = 0;
			rc = -EAGAIN;
			continue;
		}
		if ((rc = m->wr(m->ctx, MMD_DATA, reg)) < 0)
			return rc;
		if ((c = m->rd(m->ctx, MMD_CTRL)) < 0 || (a = m->rd(m->ctx, MMD_DATA)) < 0)
			return c < 0 ? c : a;
		if (c != dev || a != reg) {
			if (c != dev)
				*stray = 1;
			have = 0;
			rc = -EAGAIN;
			continue;
		}
		if ((rc = m->wr(m->ctx, MMD_CTRL, MMD_CTRL_NOINCR | dev)) < 0)
			return rc;
		if ((v = m->rd(m->ctx, MMD_DATA)) < 0)
			return v;
		if ((c = m->rd(m->ctx, MMD_CTRL)) < 0)
			return c;
		rc = -EAGAIN;
		if (c != (MMD_CTRL_NOINCR | dev)) {
			have = 0;
			continue;
		}
		if (have && (uint16_t)v == last) {
			*val = last;
			rc = 0;
			break;
		}
		last = (uint16_t)v;
		have = 1;
	}
	m->wr(m->ctx, MMD_CTRL, dev);
	return rc;
}

// "REG" or "DEV.REG": 0 with *dev -1 for Clause 22, -1 when malformed
static int parse_reg(const char *s, int *dev, int *reg)
{
	char *end;
	long a = strtol(s, &end, 0);

	if (end == s || a < 0)
		return -1;
	if (*end == '\0') {
		if (a > 31)
			return -1;
		*dev = -1;
		*reg = (int)a;
		return 0;
	}
	if (*end != '.' || a < 1 || a > 31)
		return -1;
	const char *r = end + 1;
	long b = strtol(r, &end, 0);
	if (end == r || *end != '\0' || b < 0 || b > 0xffff)
		return -1;
	*dev = (int)a;
	*reg = (int)b;
	return 0;
}

// one argument: its line on OUT; 0, or -errno. *stray as mmd_read's.
static int read_one(const struct mdio *m, const char *arg, FILE *out, int *stray)
{
	int dev, reg, rc;
	uint16_t v;

	if (parse_reg(arg, &dev, &reg) < 0)
		return -EINVAL;
	if (dev < 0) {
		rc = m->rd(m->ctx, reg);
		if (rc < 0)
			return rc;
		v = (uint16_t)rc;
	} else if ((rc = mmd_read(m, dev, reg, &v, stray)) < 0) {
		return rc;
	}
	fprintf(out, "%s 0x%04x\n", arg, v);
	return 0;
}

#ifndef PHY_REG_TEST
#include <linux/mii.h>
#include <linux/sockios.h>
#include <net/if.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <unistd.h>

struct ioctx {
	int fd;
	struct ifreq ifr;
};

static struct mii_ioctl_data *mii(struct ioctx *x)
{
	return (struct mii_ioctl_data *)&x->ifr.ifr_data;
}

static int io_rd(void *ctx, int reg)
{
	struct ioctx *x = ctx;

	mii(x)->reg_num = (uint16_t)reg;
	if (ioctl(x->fd, SIOCGMIIREG, &x->ifr) < 0)
		return -errno;
	return mii(x)->val_out;
}

static int io_wr(void *ctx, int reg, uint16_t val)
{
	struct ioctx *x = ctx;

	mii(x)->reg_num = (uint16_t)reg;
	mii(x)->val_in = val;
	if (ioctl(x->fd, SIOCSMIIREG, &x->ifr) < 0)
		return -errno;
	return 0;
}

int main(int argc, char **argv)
{
	struct ioctx x;
	int dev, reg;

	if (argc < 3 || strlen(argv[1]) >= IFNAMSIZ) {
		fprintf(stderr, "usage: milan-phyreg IFACE REG|DEV.REG ...\n");
		return 2;
	}
	for (int i = 2; i < argc; i++)
		if (parse_reg(argv[i], &dev, &reg) < 0) {
			fprintf(stderr, "milan-phyreg: %s: a register is 0-31, an MMD register DEV.REG (1-31.0-65535)\n",
				argv[i]);
			return 2;
		}

	memset(&x, 0, sizeof(x));
	x.fd = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0);
	if (x.fd < 0) {
		perror("milan-phyreg: socket");
		return 1;
	}
	strcpy(x.ifr.ifr_name, argv[1]);
	if (ioctl(x.fd, SIOCGMIIPHY, &x.ifr) < 0) {
		fprintf(stderr, "milan-phyreg: %s: SIOCGMIIPHY: %s (no PHY, or the interface is down)\n", argv[1],
			strerror(errno));
		return 1;
	}
	// phy_id stays the PHY's own address (SIOCGMIIPHY set it) for every access

	struct mdio m = { io_rd, io_wr, &x };
	int rc = 0;
	for (int i = 2; i < argc; i++) {
		int stray = 0;
		int r = read_one(&m, argv[i], stdout, &stray);
		if (stray)
			fprintf(stderr, "milan-phyreg: %s %s: WARNING: another MMD access came between the read back of "
				"register 13 and the write of 14: that write (%s's address) may have gone to the register "
				"that access left selected\n", argv[1], argv[i], argv[i]);
		if (r < 0) {
			fprintf(stderr, "milan-phyreg: %s %s: %s\n", argv[1], argv[i],
				r == -EAGAIN ? "the MMD access was disturbed on every try" : strerror(-r));
			rc = 1;
		}
	}
	close(x.fd);
	return rc;
}
#endif
