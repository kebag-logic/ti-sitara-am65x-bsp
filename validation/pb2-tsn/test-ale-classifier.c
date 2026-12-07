// SPDX-License-Identifier: GPL-2.0
/*
 * test-ale-classifier.py builds this around extracted.h, cut from the kernel tree it is given.
 *
 * The ALE classifier writers of cpsw_ale.c, run against a model of the AM62x registers they write. After every store
 * that changes the hardware, the RX flow of each kind of frame the board's rules route is read and checked.
 *
 * The model, from SPRUIV7D:
 *   - the policer registers (ALE_POLICER_PORT_OUI.., regmap's POL_* fields) stage one entry; a write of
 *     POLICETBLCTL with WRITE_ENABLE writes them to the selected entry at once, one without it reads that entry into
 *     them (14.8.3.1.3.365);
 *   - THREADMAPCTL selects a classifier, and THREADMAPVAL's THREADVAL and THREAD_EN are that classifier's
 *     (14.8.3.1.3.370-371), each written by a read-modify-write of its own (regmap_field_write);
 *   - a frame takes the thread of the highest-numbered entry with its thread enabled whose every enabled match
 *     field matches it (12.3.1.4.6.1.12.2). An enabled entry with no match field is reported on its own: what the
 *     hardware does with one is not documented, and it never has to happen.
 * regmap_field_write() reads the register and stores only when the field changes (regmap_update_bits()), so a write
 * of a field's own value is no store here either. A "store" below is a write that changes the live table or thread
 * map: the staging words and a table write of the entry the table already holds are made, and not counted.
 *
 * The board's rules: avb-prio.sh with AVB_PRIO_STEER=ethertype at locations 16-23 of 32 policers, policer 31 - loc,
 * written by am65_cpsw_steer_sync() in location order; policers 0-7 send every PCP to best effort, flow 1
 * (cpsw_ale_classifier_setup_default()). Each EtherType is one ALE EtherType entry (cpsw_ale_add_ethertype()).
 *
 * Exit 0 when every check holds.
 */
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint32_t u32;
typedef uint16_t u16;
#define BIT(n) (1u << (n))
#define GENMASK(h, l) (((~0u) << (l)) & (~0u >> (31 - (h))))
#define __iomem

struct cpsw_ale_params {
	char *ale_regs;
};

struct cpsw_ale {
	struct cpsw_ale_params params;
	int fields[64];
};

static void writel_relaxed(u32 v, char *addr);
static void regmap_field_write(int field, u32 v);

#include "extracted.h"

_Static_assert(ALE_FIELDS_MAX <= 64, "ale_fields grew past the model's table");

#define N_POL 32

/* ALE EtherType entries */
enum { ET_AVTP = 40, ET_GPTP, ET_MSRP, ET_MVRP, ET_IPV4, ET_IPV6, ET_MMRP };

/* the board's rules, location 16 first */
static const struct rule {
	const char *name;
	int pidx, etype, pcp, flow;
} RULES[] = {
	{"class A", 15, ET_AVTP, 3, 2},
	{"reserved class B", 14, ET_AVTP, 2, 3},
	{"gPTP", 13, ET_GPTP, -1, 5},
	{"MSRP", 12, ET_MSRP, -1, 6},
	{"MVRP", 11, ET_MVRP, -1, 6},
	{"ATDECC/MAAP", 10, ET_AVTP, -1, 4},
	{"interactive IPv4", 9, ET_IPV4, 1, 7},
	{"interactive IPv6", 8, ET_IPV6, 1, 7},
};
#define N_RULES (int)(sizeof RULES / sizeof RULES[0])

/* the frames they route, and the flow each takes with the board's table */
static const struct frame {
	const char *name;
	int etype, pcp, flow;
} FRAMES[] = {
	{"AAF/CRF (PCP 3)", ET_AVTP, 3, 2},
	{"AVTP at PCP 2", ET_AVTP, 2, 3},
	{"ATDECC", ET_AVTP, 0, 4},
	{"gPTP", ET_GPTP, 0, 5},
	{"MSRP", ET_MSRP, 0, 6},
	{"MVRP", ET_MVRP, 0, 6},
	{"IPv4 at PCP 1", ET_IPV4, 1, 7},
	{"IPv6 at PCP 1", ET_IPV6, 1, 7},
	{"IPv4 at PCP 0", ET_IPV4, 0, 1},
	{"MMRP", ET_MMRP, 0, 1},
};
#define N_FRAMES (int)(sizeof FRAMES / sizeof FRAMES[0])

struct pol {
	int dst_men, dst_idx, et_men, et_idx, pri_men, pri_val, other;
};

static char regs[0x200];
static struct pol table[N_POL], staged;
static int thr_ctl, thr_val[N_POL], thr_en[N_POL];

/* the flow a frame of EtherType entry et at priority pri takes; 100 + flow for an enabled entry with no match */
static int flow_of(int et, int pri)
{
	for (int i = N_POL - 1; i >= 0; i--) {
		const struct pol *p = &table[i];
		if (!thr_en[i])
			continue;
		if (!p->dst_men && !p->et_men && !p->pri_men)
			return 100 + thr_val[i];
		if (p->dst_men || (p->et_men && p->et_idx != et) || (p->pri_men && p->pri_val != pri))
			continue;
		return thr_val[i];
	}
	return -1;
}

/* what a scenario allows each frame: its flow before, its flow after, and one more only for counted stores */
static int allow_a[N_FRAMES], allow_b[N_FRAMES], extra_flow[N_FRAMES];
static bool tracing;
static int stores, bad[N_FRAMES], extra_seen[N_FRAMES], unmatched;
static char trace[8192];

static void observe(void)
{
	if (!tracing)
		return;
	stores++;
	size_t n = strlen(trace);
	snprintf(trace + n, sizeof trace - n, " [");
	for (int f = 0; f < N_FRAMES; f++) {
		int fl = flow_of(FRAMES[f].etype, FRAMES[f].pcp);
		unmatched += fl >= 100;
		if (fl == extra_flow[f])
			extra_seen[f]++;
		else if (fl != allow_a[f] && fl != allow_b[f])
			bad[f]++;
		n = strlen(trace);
		snprintf(trace + n, sizeof trace - n, "%s%d", f ? " " : "", fl);
	}
	n = strlen(trace);
	snprintf(trace + n, sizeof trace - n, "]");
}

static void writel_relaxed(u32 v, char *addr)
{
	long off = addr - regs;
	if (off == ALE_POLICER_TBL_CTL) {
		u32 idx = v & ALE_POLICER_TBL_INDEX_MASK;
		if (v & ALE_POLICER_TBL_WRITE_ENABLE) {
			bool change = memcmp(&table[idx], &staged, sizeof staged) != 0;
			table[idx] = staged;
			if (change)
				observe();
		} else {
			staged = table[idx];
		}
	} else if (off >= ALE_POLICER_PORT_OUI && off < ALE_POLICER_PORT_OUI + 4 * CPSW_ALE_POLICER_ENTRY_WORDS) {
		if (v != 0) {
			fprintf(stderr, "model: a raw policer word written non-zero (0x%x at 0x%lx)\n", v, off);
			exit(2);
		}
		/* the writers clear the words together, and only that: the whole staged entry is cleared */
		staged = (struct pol){0};
	} else {
		fprintf(stderr, "model: a write at 0x%lx it does not hold\n", off);
		exit(2);
	}
}

/* regmap_update_bits(): no store when the field already holds the value */
static void regmap_field_write(int field, u32 v)
{
	int *f;
	switch (field) {
	case POL_DST_INDEX: f = &staged.dst_idx; break;
	case POL_DST_MEN: f = &staged.dst_men; break;
	case POL_ETHERTYPE_INDEX: f = &staged.et_idx; break;
	case POL_ETHERTYPE_MEN: f = &staged.et_men; break;
	case POL_PRI_VAL: f = &staged.pri_val; break;
	case POL_PRI_MEN: f = &staged.pri_men; break;
	case ALE_THREAD_CLASS_INDEX: f = &thr_ctl; break;
	case ALE_THREAD_VALUE: f = &thr_val[thr_ctl]; break;
	case ALE_THREAD_ENABLE: f = &thr_en[thr_ctl]; break;
	default: staged.other |= v != 0; return;
	}
	if (*f == (int)v)
		return;
	*f = (int)v;
	if (field == ALE_THREAD_VALUE || field == ALE_THREAD_ENABLE)
		observe();
}

static void put(const struct rule *r)
{
	table[r->pidx] = (struct pol){.et_men = 1, .et_idx = r->etype, .pri_men = r->pcp >= 0,
				      .pri_val = r->pcp >= 0 ? r->pcp : 0};
	thr_val[r->pidx] = r->flow;
	thr_en[r->pidx] = 1;
}

/* the board's table, without the rule at skip (-1: all of them) */
static void board(int skip)
{
	memset(table, 0, sizeof table);
	memset(thr_val, 0, sizeof thr_val);
	memset(thr_en, 0, sizeof thr_en);
	for (int i = 0; i < 8; i++) {
		table[i] = (struct pol){.pri_men = 1, .pri_val = i};
		thr_val[i] = 1;
		thr_en[i] = 1;
	}
	for (int r = 0; r < N_RULES; r++)
		if (r != skip)
			put(&RULES[r]);
	thr_ctl = 0;
}

static int failures;

static void check(const char *what, bool ok)
{
	printf("%s %s\n", ok ? "PASS" : "FAIL", what);
	failures += !ok;
}

/* every frame keeps the flow it has now, unless set otherwise below */
static void begin(void)
{
	for (int f = 0; f < N_FRAMES; f++) {
		allow_a[f] = allow_b[f] = flow_of(FRAMES[f].etype, FRAMES[f].pcp);
		extra_flow[f] = -2;
		bad[f] = extra_seen[f] = 0;
	}
	stores = unmatched = 0;
	trace[0] = '\0';
	tracing = true;
}

static int frame(const char *name)
{
	for (int f = 0; f < N_FRAMES; f++)
		if (!strcmp(FRAMES[f].name, name))
			return f;
	abort();
}

static void end(const char *scenario)
{
	tracing = false;
	printf("%s: %d stores changed the hardware; flows after each (", scenario, stores);
	for (int f = 0; f < N_FRAMES; f++)
		printf("%s%s", f ? ", " : "", FRAMES[f].name);
	printf("):%s\n", trace);
	char what[512];
	int moved_bad = 0;
	char moved[256] = "";
	for (int f = 0; f < N_FRAMES; f++) {
		if (allow_a[f] != allow_b[f]) {
			snprintf(what, sizeof what, "%s: %s on flow %d, then %d, nowhere else", scenario, FRAMES[f].name,
				 allow_a[f], allow_b[f]);
			check(what, bad[f] == 0);
		} else if (bad[f]) {
			moved_bad++;
			size_t n = strlen(moved);
			snprintf(moved + n, sizeof moved - n, "%s%s", n ? ", " : "", FRAMES[f].name);
		}
	}
	snprintf(what, sizeof what, "%s: every other frame stays on its flow at every store%s%s%s", scenario,
		 moved_bad ? " (left it: " : "", moved, moved_bad ? ")" : "");
	check(what, moved_bad == 0);
	snprintf(what, sizeof what, "%s: no entry enabled without a match field", scenario);
	check(what, unmatched == 0);
}

static void apply(struct cpsw_ale *ale, const struct rule *r)
{
	cpsw_ale_policer_set_thread(ale, r->pidx, -1, r->etype, r->pcp, r->flow);
}

int main(void)
{
	struct cpsw_ale ale = {.params = {.ale_regs = regs}};
	for (int i = 0; i < 64; i++)
		ale.fields[i] = i;

	/* S1. am65_cpsw_steer_sync() after an rx-mode update: every rule written again as it was, in location order */
	board(-1);
	begin();
	for (int r = 0; r < N_RULES; r++)
		apply(&ale, &RULES[r]);
	end("S1 rewrite as it was");
	check("S1 rewrite as it was: no store changes the hardware", stores == 0);

	/* S2. the class A rule deleted (ethtool -N delete): its frames fall to the ATDECC rule, flow 4 */
	board(-1);
	begin();
	allow_b[frame("AAF/CRF (PCP 3)")] = 4;
	cpsw_ale_policer_set_thread(&ale, 15, -1, -1, -1, 0);
	end("S2 delete class A");
	check("S2 delete class A: AAF ends on flow 4, the entry disabled", flow_of(ET_AVTP, 3) == 4 && !thr_en[15]);

	/* S3. the class A rule added to its empty location: from the ATDECC rule's flow 4 to flow 2 */
	board(0);
	begin();
	allow_b[frame("AAF/CRF (PCP 3)")] = 2;
	apply(&ale, &RULES[0]);
	end("S3 add class A");
	check("S3 add class A: AAF ends on flow 2", flow_of(ET_AVTP, 3) == 2);

	/* S4. the class A rule moved to another flow: its frames on the old flow or the new one */
	board(-1);
	begin();
	allow_b[frame("AAF/CRF (PCP 3)")] = 5;
	cpsw_ale_policer_set_thread(&ale, 15, -1, ET_AVTP, 3, 5);
	end("S4 move class A");
	check("S4 move class A: AAF ends on flow 5", flow_of(ET_AVTP, 3) == 5);

	/*
	 * S5. a location replaced in place by a rule of another match (ethtool -N ... loc 18 on an occupied location;
	 * avb-prio.sh deletes every location first, so not on the board's path): gPTP's rule becomes MMRP to flow 6.
	 * gPTP falls to best effort and MMRP leaves it for flow 6. The entry is committed before its thread changes,
	 * so MMRP reaches the old rule's flow 5 for the one store between them, and for no more.
	 */
	board(-1);
	begin();
	allow_b[frame("gPTP")] = 1;
	allow_b[frame("MMRP")] = 6;
	extra_flow[frame("MMRP")] = 5;
	cpsw_ale_policer_set_thread(&ale, 13, -1, ET_MMRP, -1, 6);
	end("S5 replace gPTP by MMRP");
	check("S5 replace gPTP by MMRP: MMRP on the old rule's flow 5 for at most one store",
	      extra_seen[frame("MMRP")] <= 1);
	check("S5 replace gPTP by MMRP: gPTP ends on flow 1, MMRP on flow 6",
	      flow_of(ET_GPTP, 0) == 1 && flow_of(ET_MMRP, 0) == 6);

	printf("%s: %d failed\n", failures ? "FAIL" : "PASS", failures);
	return failures ? 1 : 0;
}
