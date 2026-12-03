// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_phy_reg.c - milan-phyreg's register reads (src/phy_reg.c, included)
// against a modelled Clause 22 PHY: registers 13 and 14 reach its MMDs as
// IEEE 802.3 22.2.4.3.11-12 has it (13: function and MMD; 14: the MMD's
// address register in address mode, the addressed register in data mode,
// post incremented by functions 10 and 11).
//
//   - a Clause 22 register, read alone, writes nothing;
//   - MMD 7.60 and 7.61 read as the PHY holds them; nothing written but the
//     access registers 13 and 14, and 13 left in address mode;
//   - an MMD access of phylib's coming before any one step of the read: the
//     value is never another register's, the read is retried, and no MMD
//     register is ever written, but in the one window the design leaves:
//     phylib's access between the read back of 13 and the write of 14 (one
//     ioctl apart), which the test names rather than hides;
//   - an access between the steps every time: an error, never a value;
//   - a malformed argument refused.
//
// Built and run by make check-phyreg (and make check).

#define PHY_REG_TEST
#include "../src/phy_reg.c"

#include <stdio.h>

static int failures;

static void check(const char *what, int ok, const char *detail)
{
	printf("[%s] %s: %s\n", ok ? "PASS" : "FAIL", what, detail);
	if (!ok)
		failures++;
}

struct phy {
	uint16_t c22[32];
	uint16_t addr[32];            // each MMD's address register
	uint16_t mmd[32][64];         // the MMD registers this test uses (address < 64)
	int writes;                   // writes to registers other than 13 and 14
	int mmd_writes;               // writes of 14 in data mode: an MMD register written
	int stray;                    // read_one's report of a possibly stray write
	int ops;                      // accesses so far
	int disturb_at;               // phylib's access before this op (0: none)
	int disturb_every;            // ... and every this many ops after it (0: once)
	int disturb_step;             // or: before this step (1-8) of every try of the read
	int step;                     // the step of the current try (a try starts with 13 = 7)
};

static void raw_wr(struct phy *p, int reg, uint16_t v)
{
	if (reg == MMD_CTRL) {
		p->c22[MMD_CTRL] = v;
	} else if (reg == MMD_DATA) {
		int dev = p->c22[MMD_CTRL] & MMD_CTRL_DEVAD, fn = p->c22[MMD_CTRL] >> 14;
		if (fn == 0) {
			p->addr[dev] = v;
		} else {
			p->mmd[dev][p->addr[dev] & 63] = v;
			p->mmd_writes++;
			if (fn >= 2)
				p->addr[dev]++;
		}
	} else {
		p->c22[reg] = v;
		p->writes++;
	}
}

static int raw_rd(struct phy *p, int reg)
{
	if (reg == MMD_DATA) {
		int dev = p->c22[MMD_CTRL] & MMD_CTRL_DEVAD, fn = p->c22[MMD_CTRL] >> 14;
		if (fn == 0)
			return p->addr[dev];
		int v = p->mmd[dev][p->addr[dev] & 63];
		if (fn == 2)
			p->addr[dev]++;
		return v;
	}
	return p->c22[reg];
}

// phylib's __phy_read_mmd of the DP83867's vendor MMD (0x1f), its CFG4 (0x31)
static void phylib_access(struct phy *p)
{
	int w = p->mmd_writes;

	raw_wr(p, MMD_CTRL, 0x1f);
	raw_wr(p, MMD_DATA, 0x31);
	raw_wr(p, MMD_CTRL, MMD_CTRL_NOINCR | 0x1f);
	(void)raw_rd(p, MMD_DATA);
	p->mmd_writes = w;
}

static void maybe_disturb(struct phy *p)
{
	p->ops++;
	p->step++;
	if (p->disturb_step && p->step == p->disturb_step)
		phylib_access(p);
	if (!p->disturb_at || p->ops < p->disturb_at)
		return;
	if (p->ops == p->disturb_at || (p->disturb_every && (p->ops - p->disturb_at) % p->disturb_every == 0))
		phylib_access(p);
}

static int fake_rd(void *ctx, int reg)
{
	maybe_disturb(ctx);
	return raw_rd(ctx, reg);
}

static int fake_wr(void *ctx, int reg, uint16_t v)
{
	struct phy *p = ctx;

	if (reg == MMD_CTRL && v == 7)
		p->step = 0;          // a try's first write
	maybe_disturb(ctx);
	raw_wr(ctx, reg, v);
	return 0;
}

static void phy_init(struct phy *p)
{
	memset(p, 0, sizeof(*p));
	p->c22[4] = 0x0181;                     // 100BASE-TX FD, selector; no PAUSE
	p->c22[5] = 0xcde1;                     // the partner: PAUSE, ASYM_PAUSE and all
	p->mmd[7][60 & 63] = 0x0000;            // EEE advertisement: none
	p->mmd[7][61 & 63] = 0x0006;            // the partner's: 100BASE-TX and 1000BASE-T EEE
	p->mmd[0x1f][0x31 & 63] = 0x1234;       // a vendor register phylib reads
	// as phylib leaves them after its last access: data mode, vendor MMD, CFG4
	p->c22[MMD_CTRL] = MMD_CTRL_NOINCR | 0x1f;
	p->addr[0x1f] = 0x31;
	p->addr[7] = 0x10;                      // not 60 or 61: a read must set it
}

static int run(struct phy *p, const char *arg, char *out, size_t n)
{
	struct mdio m = { fake_rd, fake_wr, p };
	FILE *f = fmemopen(out, n, "w");
	p->stray = 0;
	int rc = read_one(&m, arg, f, &p->stray);
	fclose(f);
	return rc;
}

// nothing written but 13 and 14, no MMD register, and 13 in address mode for DEV (-1: untouched)
static int clean(const struct phy *p, int dev)
{
	uint16_t want = dev < 0 ? (MMD_CTRL_NOINCR | 0x1f) : (uint16_t)dev;

	return p->writes == 0 && p->mmd_writes == 0 && p->c22[MMD_CTRL] == want;
}

int main(void)
{
	struct phy p;
	char out[64], d[200];
	int rc;

	phy_init(&p);
	rc = run(&p, "4", out, sizeof(out));
	snprintf(d, sizeof(d), "rc %d, \"%.*s\", %d access", rc, (int)strcspn(out, "\n"), out, p.ops);
	check("Clause 22 register 4: one read, nothing written", rc == 0 && !strcmp(out, "4 0x0181\n") && p.ops == 1 &&
	      clean(&p, -1), d);

	phy_init(&p);
	rc = run(&p, "7.60", out, sizeof(out));
	snprintf(d, sizeof(d), "rc %d, \"%.*s\", 13 0x%04x, %d MMD writes", rc, (int)strcspn(out, "\n"), out,
		 p.c22[MMD_CTRL], p.mmd_writes);
	check("MMD 7.60 through 13 and 14; no MMD register written, 13 in address mode", rc == 0 &&
	      !strcmp(out, "7.60 0x0000\n") && clean(&p, 7), d);

	phy_init(&p);
	rc = run(&p, "7.61", out, sizeof(out));
	snprintf(d, sizeof(d), "rc %d, \"%.*s\"", rc, (int)strcspn(out, "\n"), out);
	check("MMD 7.61, the partner's EEE", rc == 0 && !strcmp(out, "7.61 0x0006\n") && clean(&p, 7), d);

	// phylib's access before each op of the first two reads (8 ops each:
	// 13 address mode, read 13, 14 the address, read 13 and 14, 13 data
	// mode, read 14, read 13): the value of CFG4 (0x1234) must never come
	// out as 7.61
	int wrong = 0, written = 0, residual = 0, unreported = 0, n = 0;
	for (int at = 1; at <= 17; at++) {
		phy_init(&p);
		p.disturb_at = at;
		rc = run(&p, "7.61", out, sizeof(out));
		n++;
		if (rc != 0 || strcmp(out, "7.61 0x0006\n")) {
			printf("    phylib before op %d: rc %d, \"%.*s\"\n", at, rc, (int)strcspn(out, "\n"), out);
			wrong++;
		}
		if (p.mmd_writes || p.writes) {
			// the write of 14 is op 3 of each read: phylib between its read back (op 2) and it
			if ((at - 1) % 8 == 2) {
				residual++;
				unreported += !p.stray;
				printf("    INFO phylib before op %d, between the read back of 13 and the write of 14: "
				       "vendor MMD register 0x31 written (0x%04x), %s: the one ioctl's window left\n",
				       at, p.mmd[0x1f][0x31 & 63], p.stray ? "reported" : "NOT reported");
			} else {
				printf("    phylib before op %d: %d MMD and %d other writes\n", at, p.mmd_writes, p.writes);
				written++;
			}
		}
	}
	snprintf(d, sizeof(d), "%d positions: %d wrong values, %d with a write outside the named window, %d in it "
		 "(%d not reported)", n, wrong, written, residual, unreported);
	check("an access of phylib's before any step: retried, never another register's value, no MMD written but "
	      "in the named window, and that one reported", !wrong && !written && residual == 2 && !unreported, d);

	// disturbed on every try, at each position of the read
	int every_bad = 0;
	for (int at = 1; at <= 8; at++) {
		phy_init(&p);
		p.disturb_step = at;
		out[0] = '\0';
		rc = run(&p, "7.61", out, sizeof(out));
		int harmless = at == 1 || at == 6;   // before 13's address mode, or before its data mode: no effect
		int ok = harmless ? (rc == 0 && !strcmp(out, "7.61 0x0006\n"))
				  : (rc == -EAGAIN && out[0] == '\0' && (at == 3 || p.mmd_writes == 0));
		if (!ok) {
			printf("    every try, before op %d: rc %d, \"%.*s\", %d MMD writes\n", at, rc,
			       (int)strcspn(out, "\n"), out, p.mmd_writes);
			every_bad++;
		}
	}
	snprintf(d, sizeof(d), "%d of 8 positions not so", every_bad);
	check("disturbed on every try: an error and no value (but where the access cannot matter), 14 written only in "
	      "the named window", !every_bad, d);

	const char *badargs[] = { "32", "0.60", "7.", "7.65536", "x", "-1", "32.1" };
	int bad = 0;
	for (size_t i = 0; i < sizeof(badargs) / sizeof(badargs[0]); i++) {
		int dv, rg;
		if (parse_reg(badargs[i], &dv, &rg) == 0) {
			printf("    accepted: %s\n", badargs[i]);
			bad++;
		}
	}
	int dv, rg;
	int good = parse_reg("0x1f.0x31", &dv, &rg) == 0 && dv == 0x1f && rg == 0x31 && parse_reg("31", &dv, &rg) == 0 &&
		   dv == -1 && rg == 31;
	check("arguments: 0-31 or DEV.REG, the rest refused", !bad && good, bad ? "a malformed one accepted" : "ok");

	printf("%s\n", failures ? "test_phy_reg: FAIL" : "test_phy_reg: PASS");
	return failures ? 1 : 0;
}
