// SPDX-License-Identifier: Apache-2.0
// The DP83867 driver's INT/PWDN handling (ethcap-patches/0042), compiled on the host against a model of the PHY's
// registers: dp83867_phy_reset, dp83867_set_wol, dp83867_get_wol and their helpers, extracted unchanged from the
// patched drivers/net/phy/dp83867.c by test-sk-phy-int-output.py into dp83867-extracted.inc.
//
// The model (DP83867 datasheet SNLS484J): after SW_RESET, CFG3 0x0002 (INT_OE 0: INT/PWDN a power-down input),
// MICR 0, BMCR 0x1140. While the pin is an input and held low, BMCR bit 11 sets (it "is ORd with the input from the
// PWRDOWN_INT pin"). With INT_OE 1 the pin is an open-drain output: the PHY drives it low when FORCE_INTERRUPT is set
// or an enabled MICR source is pending. A missed MDIO turnaround reads 0xffff (mdio-bitbang).
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
#define BIT(n) (1UL << (n))
#define GENMASK(h, l) (((~0UL) << (l)) & (~0UL >> (8 * sizeof(long) - 1 - (h))))
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define MII_BMCR 0x00
#define MII_ADVERTISE 0x04
#define MII_CTRL1000 0x09
#define BMCR_RESET 0x8000
#define BMCR_LOOPBACK 0x4000
#define BMCR_ANENABLE 0x1000
#define BMCR_PDOWN 0x0800
#define BMCR_ISOLATE 0x0400
#define ADVERTISE_CSMA 0x0001
#define ADVERTISE_100FULL 0x0100
#define ADVERTISE_1000HALF 0x0100
#define ADVERTISE_1000FULL 0x0200
#define MDIO_MMD_AN 7
#define MDIO_AN_EEE_ADV 60
#define WAKE_PHY BIT(0)
#define WAKE_UCAST BIT(1)
#define WAKE_MCAST BIT(2)
#define WAKE_BCAST BIT(3)
#define WAKE_ARP BIT(4)
#define WAKE_MAGIC BIT(5)
#define WAKE_MAGICSECURE BIT(6)

struct net_device { u8 dev_addr[6]; };
struct device { void *of_node; };
struct mdio_device { struct device dev; };
struct phy_device { void *priv; struct net_device *attached_dev; int irq; struct mdio_device mdio; };
struct ethtool_wolinfo { u32 supported; u32 wolopts; u8 sopass[6]; };

// the model
static u16 reg[32];
static bool held;                 // another device holds the shared line low
static bool drove;                // the PHY ever drove the line
static bool bad_bmcr;             // BMCR written with reset or loopback
static int miss[32];              // the next miss[r] reads of r return 0xffff
static int miss_all = -1;         // every read of this register returns 0xffff
static int writes;
static int drop_cfg3;                // the next CFG3 writes never land (a bit-banged write has no ack)
static int bmcr_writes;              // writes to BMCR
static bool pdown_stuck;              // BMCR power-down sets again after every write
static int force_cfg3;               // the next CFG3 writes land with FORCE_INTERRUPT set
#define CFG3 0x1e
#define MICR 0x12
#define CTRL 0x1f
#define CFG3_INT_OE 0x0080
#define CFG3_FORCE 0x0040
#define CFG3_RW (BIT(9) | BIT(8) | BIT(7) | BIT(6) | BIT(0))

static void settle(void)
{
	bool output = reg[CFG3] & CFG3_INT_OE;
	if (output && ((reg[CFG3] & CFG3_FORCE) || reg[MICR] != 0)) {
		drove = true;           // MICR sources are pending often enough: an enabled one drives the line
	}
	if ((held && !output) || pdown_stuck) {
		reg[MII_BMCR] |= BMCR_PDOWN;
	}
}

static void sw_reset(void)
{
	memset(reg, 0, sizeof reg);
	reg[MII_BMCR] = 0x1140;
	reg[CFG3] = 0x0002;
	settle();
}

static int phy_read(struct phy_device *p, u32 r)
{
	(void)p;
	settle();
	if ((int)r == miss_all) {
		return 0xffff;
	}
	if (miss[r] > 0) {
		--miss[r];
		return 0xffff;
	}
	return reg[r];
}

static int phy_write(struct phy_device *p, u32 r, u16 v)
{
	(void)p;
	++writes;
	if (r == CTRL && (v & 0x8000)) {
		sw_reset();
		return 0;
	}
	if (r == MII_BMCR) {
		++bmcr_writes;
	}
	if (r == MII_BMCR && (v & (BMCR_RESET | BMCR_LOOPBACK))) {
		bad_bmcr = true;
	}
	if (r == CFG3 && drop_cfg3 > 0) {
		--drop_cfg3;
		return 0;
	}
	if (r == CFG3 && force_cfg3 > 0) {
		--force_cfg3;
		v |= CFG3_FORCE;
	}
	if (r == CFG3) {
		v = (v & CFG3_RW) | 0x0002;
	}
	reg[r] = v;
	settle();
	return 0;
}

// phylib's read-modify-write (__phy_modify_changed): no write when nothing changes
static int phy_modify(struct phy_device *p, u32 r, u16 mask, u16 set)
{
	int v = phy_read(p, r);
	if (v < 0) {
		return v;
	}
	u16 n = (u16)((v & ~mask) | set);
	return n == v ? 0 : phy_write(p, r, n);
}
static int phy_set_bits(struct phy_device *p, u32 r, u16 bits) { return phy_modify(p, r, 0, bits); }
static int phy_clear_bits(struct phy_device *p, u32 r, u16 bits) { return phy_modify(p, r, bits, 0); }
static int phy_read_mmd(struct phy_device *p, int dev, u32 r) { (void)p; (void)dev; (void)r; return 0; }
static int phy_write_mmd(struct phy_device *p, int dev, u32 r, u16 v) { (void)p; (void)dev; (void)r; (void)v; ++writes; return 0; }
static int phy_modify_mmd(struct phy_device *p, int dev, u32 r, u16 m, u16 s) { (void)p; (void)dev; (void)r; (void)m; (void)s; ++writes; return 0; }
static int genphy_restart_aneg(struct phy_device *p) { (void)p; return 0; }
static bool phy_interrupt_is_valid(struct phy_device *p) { return p->irq > 0; }
static bool is_valid_ether_addr(const u8 *a) { return a[0] != 0; }
static void usleep_range(unsigned long a, unsigned long b) { (void)a; (void)b; }
#define phydev_err(p, ...) ((void)(p), fprintf(stderr, __VA_ARGS__))
#define phydev_info(p, ...) ((void)(p), fprintf(stderr, __VA_ARGS__))
#define phydev_warn(p, ...) ((void)(p), fprintf(stderr, __VA_ARGS__))
#define GFP_KERNEL 0
static void *devm_kzalloc(struct device *d, size_t n, int gfp) { (void)d; (void)gfp; return calloc(1, n); }
static bool of_property_read_bool(const void *node, const char *name)
{
	(void)node;
	return !strcmp(name, "kebag-logic,boot-training");
}
static bool of_int_output;            // the tree's ti,int-pwdn-output, for dp83867_of_init
static int dp83867_of_init(struct phy_device *p);

#include "dp83867-extracted.inc"

static int dp83867_of_init(struct phy_device *p)
{
	((struct dp83867_private *)p->priv)->int_output = of_int_output;
	return 0;
}

static struct dp83867_private priv;
static struct net_device ndev = {.dev_addr = {2, 1, 2, 3, 4, 5}};
static struct phy_device phy = {.priv = &priv, .attached_dev = &ndev, .irq = -1};

static void start(bool int_output, bool line_held)
{
	memset(&priv, 0, sizeof priv);
	priv.int_output = int_output;
	memset(miss, 0, sizeof miss);
	miss_all = -1;
	held = line_held;
	drove = bad_bmcr = false;
	writes = 0;
	drop_cfg3 = force_cfg3 = bmcr_writes = 0;
	pdown_stuck = false;
	sw_reset();             // power-on
}

static void up(const char *what)
{
	assert(phy_read(&phy, 0) >= 0);
	if ((reg[CFG3] & 0xc0) != CFG3_INT_OE || reg[MICR] != 0 || (reg[MII_BMCR] & BMCR_PDOWN) || drove || bad_bmcr) {
		fprintf(stderr, "FAIL %s: CFG3 0x%04x MICR 0x%04x BMCR 0x%04x drove %d bad BMCR write %d\n", what,
		        reg[CFG3], reg[MICR], reg[MII_BMCR], drove, bad_bmcr);
		assert(!"INT/PWDN an output, MICR 0, the PHY powered up, the line never driven");
	}
	printf("PASS %s: CFG3 0x%04x MICR 0x%04x BMCR 0x%04x\n", what, reg[CFG3], reg[MICR], reg[MII_BMCR]);
	fflush(stdout);
}

int main(void)
{
	// the SK: a polled PHY with ti,int-pwdn-output, the shared line held low through the reset
	start(true, true);
	assert(reg[MII_BMCR] & BMCR_PDOWN);
	assert(dp83867_phy_reset(&phy) == 0);
	up("held line, reset");

	const int missed[] = {CFG3, MII_BMCR, MICR};
	for (size_t k = 0; k < ARRAY_SIZE(missed); ++k) {
		start(true, true);
		miss[missed[k]] = 1;
		assert(dp83867_phy_reset(&phy) == 0);
		char what[64];
		snprintf(what, sizeof what, "held line, reset, first read of 0x%02x missed", missed[k]);
		up(what);
	}
	start(true, false);
	miss[CFG3] = 1;
	assert(dp83867_phy_reset(&phy) == 0);
	held = true;            // the line goes low only after the reset
	up("line low after a reset whose CFG3 read missed");

	start(true, true);
	miss_all = CFG3;        // no CFG3 read ever answers
	int rc = dp83867_phy_reset(&phy);
	assert(rc < 0 && !drove && !bad_bmcr);
	printf("PASS CFG3 never readable: reset fails (%d), the line never driven\n", rc);

#ifdef HAVE_INT_OUTPUT_SET
	// config_init's CFG3 write: known bits, read back; a missed read is retried
	start(true, true);
	assert(dp83867_phy_reset(&phy) == 0);
	miss[CFG3] = 1;
	miss[MICR] = 1;
	assert(dp83867_int_output_set(&phy, CFG3_INT_OE | BIT(9)) == 0 && reg[CFG3] == (CFG3_INT_OE | BIT(9) | 0x0002));
	up("config_init's CFG3 write, its reads missed once");
#endif

#ifdef HAVE_INT_OUTPUT_SET
	// a CFG3 write that lands with FORCE_INTERRUPT set is read back and written again: the pin ends an output, not forced
	start(true, false);
	force_cfg3 = 1;
	assert(dp83867_phy_reset(&phy) == 0 && (reg[CFG3] & 0xc0) == CFG3_INT_OE);
	puts("PASS a CFG3 write that set FORCE_INTERRUPT: read back and written again, CFG3 bits 7:6 = 10");

	// config_init on a polled PHY whose MICR is not 0 (an earlier Wake-on-LAN): MICR written 0 and read back
	start(true, true);
	assert(dp83867_phy_reset(&phy) == 0);
	reg[MICR] = 0x0008;
	drove = false;
	assert(dp83867_int_output_set(&phy, CFG3_INT_OE | BIT(9)) == 0 && reg[MICR] == 0);
	puts("PASS config_init with MICR left at 0x0008: MICR written 0 and read back");
#endif

	// a power-down that sets again after every write: three writes, each read back, then the reset fails
	start(true, false);
	pdown_stuck = true;
	int prc = dp83867_phy_reset(&phy);
	assert(prc < 0 && bmcr_writes == 3 && !bad_bmcr);
	printf("PASS a power-down that never clears: 3 writes, each read back, reset fails (%d)\n", prc);

	// the probe's early training on the SK, its CFG3 writes lost (the line high): the driver stays bound,
	// training is off, and the attach resets and verifies again
	for (int persistent = 0; persistent < 2; ++persistent) {
		start(true, false);
		of_int_output = true;
		struct phy_device p = {.attached_dev = &ndev, .irq = -1};
		drop_cfg3 = 3;
		assert(dp83867_probe(&p) == 0 && "a failed early training must keep the vendor driver bound");
		struct dp83867_private *dp = p.priv;
		assert(dp->int_output && !dp->boot_training && (reg[CFG3] & CFG3_INT_OE) == 0);
		drop_cfg3 = persistent ? 99 : 0;
		held = true;
		// the attach: phy_init_hw runs soft_reset (dp83867_phy_reset), then config_init's CFG3 write
		int rc = dp83867_phy_reset(&p);
		if (!persistent) {
			assert(rc == 0 && dp83867_int_output_set(&p, CFG3_INT_OE | BIT(9)) == 0);
			phy.priv = p.priv;
			up("probe training failed, then the attach: reset and verified");
			phy.priv = &priv;
		} else {
			assert(rc < 0 && !drove && !bad_bmcr);
			printf("PASS probe training failed, CFG3 never takes: the attach fails (%d), so the open does\n", rc);
		}
		free(p.priv);
	}
	of_int_output = false;

	// Wake-on-LAN: neither offered nor accepted; a disable keeps MICR 0 even when its read misses
	start(true, true);
	assert(dp83867_phy_reset(&phy) == 0);
	struct ethtool_wolinfo wol = {0};
	dp83867_get_wol(&phy, &wol);
	assert(wol.supported == 0 && wol.wolopts == 0);
	const u32 modes[] = {WAKE_UCAST, WAKE_BCAST, WAKE_MAGIC, WAKE_MAGICSECURE};
	for (size_t k = 0; k < ARRAY_SIZE(modes); ++k) {
		writes = 0;
		wol.wolopts = modes[k];
		assert(dp83867_set_wol(&phy, &wol) == -EOPNOTSUPP && writes == 0);
	}
	miss[MICR] = 1;
	wol.wolopts = 0;
	assert(dp83867_set_wol(&phy, &wol) == 0);
	up("Wake-on-LAN: none offered, each mode refused, a disable with a missed MICR read");

	// the PocketBeagle 2 Ethernet Cap: no property, nothing changes
	start(false, false);
	assert(dp83867_phy_reset(&phy) == 0 && (reg[CFG3] & CFG3_INT_OE) == 0);
	dp83867_get_wol(&phy, &wol);
	assert(wol.supported == (WAKE_UCAST | WAKE_BCAST | WAKE_MAGIC | WAKE_MAGICSECURE));
	wol.wolopts = WAKE_UCAST;
	assert(dp83867_set_wol(&phy, &wol) == 0 && (reg[MICR] & BIT(3)));
	puts("PASS without the property: INT/PWDN stays a power-down input, Wake-on-LAN as before");
	return 0;
}
