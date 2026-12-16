// SPDX-License-Identifier: Apache-2.0
// tps65219_clear_pending (ethcap-patches/0040), compiled on the host against a model of the TPS65219's interrupt
// registers. test-pmic-irq-ack.py extracts the function, the TPS65219 IRQ table and chip, and the header's register
// names, unchanged, from the patched tree into tps65219-extracted.inc.
//
// The model (TPS65219 datasheet SLVSGA0D): flags 0x2C-0x33 are R/W1C; INT_SOURCE 0x2B (read-only) has one bit per
// flag register, set while a flag of that register asserts nINT; INT_PB bit 2 is the live button level (1 released),
// no interrupt. A fault injection makes reads or writes of one register fail, once (the driver tries again) or every
// time, or keeps a flag set (a condition still present).
#include <assert.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
#define BIT(n) (1UL << (n))
#define GENMASK(h, l) (((~0UL) << (l)) & (~0UL >> (8 * sizeof(long) - 1 - (h))))
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define WARN_ON(c) (c)
#define KERN_WARNING "\0014"
struct device;
struct regmap;
struct regmap_irq_chip_data;
struct regulator_desc;
struct regmap_irq { unsigned int reg_offset; unsigned int mask; };
struct regmap_irq_chip {
	const char *name;
	unsigned int main_status, num_main_regs, num_main_status_bits;
	const struct regmap_irq *irqs;
	int num_irqs;
	unsigned int status_base, ack_base, clear_ack, init_ack_masked;
	int num_regs;
};
#define REGMAP_IRQ_REG(_irq, _off, _mask) [_irq] = {.reg_offset = (_off), .mask = (_mask)}

// the model
static u8 reg[0x40];
static u8 nint[0x40];           // flag bits that assert nINT (MASK_CONFIG, INT_MASK_UV as the NVM set them)
static u8 sticky[0x40];         // flags a W1C cannot clear: the condition is still present
static unsigned int fail_read = 0x100, fail_write = 0x100;
static int fail_read_n, fail_write_n;
static bool fail_all_writes;           // every write fails   // how many transfers of that register fail
static int fail_read_skip;              // reads of it that succeed before the failures start
static int nwrites;
static unsigned int wreg[16], wval[16];
static char line[512];
static char level;

static const u8 source_bit[8] = {6, 5, 4, 3, 2, 1, 0, 7}; // INT_SOURCE bit of flag register 0x2c + i

static int regmap_read(struct regmap *m, unsigned int r, unsigned int *v)
{
	(void)m;
	if (r == fail_read && fail_read_skip > 0) {
		--fail_read_skip;
	} else if (r == fail_read && fail_read_n > 0) {
		--fail_read_n;
		return -5;
	}
	if (r == 0x2b) {
		unsigned int s = 0;
		for (int i = 0; i < 8; ++i) {
			if (reg[0x2c + i] & nint[0x2c + i]) {
				s |= 1u << source_bit[i];
			}
		}
		*v = s;
	} else {
		*v = reg[r];
	}
	return 0;
}

static int regmap_write(struct regmap *m, unsigned int r, unsigned int v)
{
	(void)m;
	assert(nwrites < 16);
	wreg[nwrites] = r;
	wval[nwrites++] = v;
	if (fail_all_writes) {
		return -5;
	}
	if (r == fail_write && fail_write_n > 0) {
		--fail_write_n;
		return -5;
	}
	assert(r >= 0x2c && r <= 0x33 && "only the flag registers are written");
	reg[r] &= (u8)~(v & ~sticky[r]);
	if (r == 0x33) {
		reg[r] |= sticky[r] | 0x04; // the live level stays
	}
	return 0;
}

// the kernel's %#04x, %d, %s and %8ph: enough for the driver's log lines
static void capture(const char *lvl, const char *fmt, ...)
{
	va_list ap;
	va_start(ap, fmt);
	char *o = line;
	level = lvl[1];
	for (const char *f = fmt; *f; ++f) {
		if (*f != '%') {
			*o++ = *f;
			continue;
		}
		if (!strncmp(f, "%8ph", 4)) {
			const u8 *b = va_arg(ap, const u8 *);
			for (int i = 0; i < 8; ++i) {
				o += sprintf(o, i ? " %02x" : "%02x", b[i]);
			}
			f += 3;
		} else if (!strncmp(f, "%#04x", 5)) {
			o += sprintf(o, "0x%02x", va_arg(ap, unsigned int)); // the kernel prefixes 0 too
			f += 4;
		} else if (!strncmp(f, "%d", 2)) {
			o += sprintf(o, "%d", va_arg(ap, int));
			f += 1;
		} else if (!strncmp(f, "%s", 2)) {
			o += sprintf(o, "%s", va_arg(ap, const char *));
			f += 1;
		} else {
			assert(!"unexpected conversion in a log line");
		}
	}
	if (o > line && o[-1] == '\n') {
		--o;
	}
	*o = 0;
	va_end(ap);
}
#define dev_warn(dev, ...) ((void)(dev), capture(KERN_WARNING, __VA_ARGS__))

#include "tps65219-extracted.inc"

static struct tps65219 tps;

static void start(void)
{
	memset(reg, 0, sizeof reg);
	memset(nint, 0xff, sizeof nint);
	nint[0x33] = 0x03;
	memset(sticky, 0, sizeof sticky);
	reg[0x33] = 0x04;               // button released
	fail_read = fail_write = 0x100;
	fail_read_n = fail_write_n = fail_read_skip = 0;
	fail_all_writes = false;
	nwrites = 0;
	line[0] = level = 0;
}

static void expect(const char *what, char lvl, const char *has, const char *lacks)
{
	if (level != lvl || (has && !strstr(line, has)) || (lacks && strstr(line, lacks))) {
		fprintf(stderr, "FAIL %s: level %c, line \"%s\"\n", what, level ? level : '-', line);
		assert(!"log line");
	}
	printf("PASS %s: %s\n", what, line[0] ? line : "(no line)");
	fflush(stdout);
}

// <reg> <value>: the n-th write was this one
static bool wrote(int n, unsigned int r, unsigned int v)
{
	return n < nwrites && wreg[n] == r && wval[n] == v;
}

static const char *const off = ": interrupts left disabled";

int main(void)
{
	const struct regmap_irq_chip *chip = &tps65219_irq_chip;
	assert(chip->main_status == 0x2b && chip->status_base == 0x2c && chip->num_regs == 8);

	// residual voltage on BUCK3 at power-on (INT_RV 0x31 bit 2), asserting nINT: cleared, interrupts enabled
	start();
	reg[0x31] = 0x04;
	assert(tps65219_clear_pending(&tps, chip));
	assert(nwrites == 1 && wrote(0, 0x31, 0x04) && reg[0x31] == 0);
	expect("residual voltage latched", '4',
	       "INT_SOURCE 0x02, flags 0x2c-0x33 00 00 00 00 00 04 00 04 (pending 00 00 00 00 00 04 00 00), "
	       "MASK_CONFIG 0x00, POWER_UP_STATUS 0x00: cleared", off);

	// a button press and release before its driver: both edges, then nothing left
	start();
	reg[0x33] = 0x07;
	assert(tps65219_clear_pending(&tps, chip));
	assert(nwrites == 1 && wrote(0, 0x33, 0x03) && reg[0x33] == 0x04);
	expect("button edges latched", '4', "INT_SOURCE 0x80, flags 0x2c-0x33 00 00 00 00 00 00 00 07", off);

	// the same edges with MASK_INT_FOR_PB set: no nINT now, but they would assert it once the driver unmasks
	start();
	reg[0x33] = 0x07;
	reg[0x25] = 0x80;
	nint[0x33] = 0;
	assert(tps65219_clear_pending(&tps, chip));
	assert(nwrites == 1 && wrote(0, 0x33, 0x03));
	expect("button edges masked from nINT", '4', "INT_SOURCE 0x00, ", off);
	expect("MASK_CONFIG logged", '4', "MASK_CONFIG 0x80, POWER_UP_STATUS 0x00: cleared", NULL);

	// nothing pending: the live level alone is no interrupt
	start();
	assert(tps65219_clear_pending(&tps, chip));
	assert(nwrites == 0);
	expect("nothing pending", 0, NULL, NULL);

	// INT_SOURCE set by a flag the driver does not define: nothing written, the line still asserted
	start();
	reg[0x2c] = 0x80;
	assert(!tps65219_clear_pending(&tps, chip));
	assert(nwrites == 0);
	expect("undefined flag", '4', "flags 0x2c-0x33 80 00 00 00 00 00 00 04 (pending 00 00 00 00 00 00 00 00)", "cleared");
	expect("undefined flag, interrupts off", '4', "nothing written, INT_SOURCE 0x40 after: interrupts left disabled", NULL);

	// one failed read of an unrelated flag register, then the bus answers: tried again, cleared
	start();
	reg[0x31] = 0x04;
	fail_read = 0x2c;
	fail_read_n = 1;
	assert(tps65219_clear_pending(&tps, chip));
	assert(nwrites == 1 && reg[0x31] == 0 && fail_read_n == 0);
	expect("one failed read, tried again", '4', "(pending 00 00 00 00 00 04 00 00), MASK_CONFIG 0x00, POWER_UP_STATUS 0x00: cleared", off);

	// one failed write: tried again, cleared
	start();
	reg[0x31] = 0x04;
	fail_write = 0x31;
	fail_write_n = 1;
	assert(tps65219_clear_pending(&tps, chip));
	assert(nwrites == 2 && wrote(1, 0x31, 0x04) && reg[0x31] == 0);
	expect("one failed write, tried again", '4', ": cleared", off);

	// a write that keeps failing: the other banks are still cleared, the line stays asserted, interrupts left off
	start();
	reg[0x31] = 0x04;
	reg[0x33] = 0x07;
	fail_write = 0x31;
	fail_write_n = 99;
	assert(!tps65219_clear_pending(&tps, chip));
	assert(nwrites == 4 && wrote(3, 0x33, 0x03) && reg[0x33] == 0x04 && reg[0x31] == 0x04);
	expect("a write that keeps failing", '4', ": clearing 0x31 failed (-5): interrupts left disabled", "cleared,");

	// no write ever takes: both banks tried, the first failure named
	start();
	reg[0x31] = 0x04;
	reg[0x33] = 0x07;
	fail_all_writes = true;
	assert(!tps65219_clear_pending(&tps, chip));
	assert(nwrites == 6 && wrote(3, 0x33, 0x03));
	expect("no write takes", '4', ": clearing 0x31 failed (-5): interrupts left disabled", "0x33 failed");

	// INT_SOURCE or a flag register that never answers: nothing written, interrupts left off
	start();
	reg[0x31] = 0x04;
	fail_read = 0x2b;
	fail_read_n = 99;
	assert(!tps65219_clear_pending(&tps, chip));
	assert(nwrites == 0);
	expect("INT_SOURCE unreadable", '4', "INT_SOURCE unreadable (-5), nothing cleared: interrupts left disabled", NULL);
	start();
	reg[0x31] = 0x04;
	fail_read = 0x31;
	fail_read_n = 99;
	assert(!tps65219_clear_pending(&tps, chip));
	assert(nwrites == 0);
	expect("a flag register unreadable", '4', "flag register 0x31 unreadable (-5), nothing cleared: interrupts left disabled",
	       NULL);

	// INT_SOURCE readable before, never after: the state is unknown, interrupts left off
	start();
	reg[0x31] = 0x04;
	fail_read = 0x2b;
	fail_read_skip = 1;
	fail_read_n = 99;
	assert(!tps65219_clear_pending(&tps, chip));
	assert(nwrites == 1 && reg[0x31] == 0);
	expect("INT_SOURCE unreadable after", '4', ": written, INT_SOURCE unreadable after: interrupts left disabled", "cleared");

	// a condition still present: the flag stays, the line stays asserted, interrupts left off
	start();
	reg[0x31] = 0x04;
	sticky[0x31] = 0x04;
	assert(!tps65219_clear_pending(&tps, chip));
	expect("condition still present", '4', ": written, INT_SOURCE 0x02 after: interrupts left disabled", "cleared");

	// MASK_CONFIG never readable: logged as 0x100, the clear still done
	start();
	reg[0x31] = 0x04;
	fail_read = 0x25;
	fail_read_n = 99;
	assert(tps65219_clear_pending(&tps, chip));
	assert(nwrites == 1 && reg[0x31] == 0);
	expect("MASK_CONFIG unreadable", '4', "MASK_CONFIG 0x100, POWER_UP_STATUS 0x00: cleared", off);
	return 0;
}
