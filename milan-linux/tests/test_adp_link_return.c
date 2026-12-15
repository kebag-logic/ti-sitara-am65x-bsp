// SPDX-License-Identifier: Apache-2.0
// The PAAD-AE's ENTITY_AVAILABLEs after a link-up, on the three ways the
// daemon brings its interface up: a link return (adp_link_change), a start
// that opened the port (adp_enable_after_link_up, milan-ctrld -A) and a start
// on a link already up (adp_set_enable).
//
// - The first ENTITY_AVAILABLE follows the link-up after the LINK_UP draw,
//   0 to 4 s (Milan v1.2 5.6.3.5.3, Table 5.50), or the startup draw, 0 to
//   2 s (Milan v1.2 5.6.3.5.2), and never at a faster rate afterwards: every
//   gap is the periodic one, 5 s plus a 0 to 4 s draw (Milan v1.2 5.6.3.5.5,
//   5.6.3.5.9, Table 5.50), and available_index counts every frame (IEEE
//   1722.1-2021 6.2.2.15). No burst of repeats at the link-up.
// - A single ENTITY_DISCOVER at any time after the link-up is answered within
//   the 0 to 4 s draw (Milan v1.2 5.6.3.5.4), and the 6 s after it hold one
//   or two ENTITY_AVAILABLEs, never more.
// - A far side that passes frames only some time after the local carrier
//   (an inline tap, a media converter) still sees the entity within one
//   periodic gap of its return: within 20 s of the link-up for a far side up
//   to 6 s late.
#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "adp.h"
#include "wire.h"

#define PERIOD_MIN_MS ADP_ADVERTISE_MS                          // 5 s
#define PERIOD_MAX_MS (ADP_ADVERTISE_MS + ADP_DELAY_MAX_MS)    // 9 s
#define DISCOVER_WINDOW_MS 6000u
#define DISCOVER_SWEEP_MS 20000u
#define FAR_LATE_MAX_MS 6000u
#define VISIBLE_MAX_MS 20000u

static uint64_t now_ms, deadline_ms;
static bool armed, carrier;
static unsigned sends;
static uint64_t sent_at[64];
static uint32_t sent_index[64];
static uint32_t seed_value;

static bool transmit(void *ctx, unsigned port, const uint8_t *frame, size_t len)
{
	(void)ctx;
	(void)port;
	assert(len == ADP_FRAME_BYTES);
	if ((frame[15] & 15u) == ADP_MSG_ENTITY_AVAILABLE && sends < 64u) {
		sent_at[sends] = now_ms;
		sent_index[sends] = wire_be32(frame + 50);
		++sends;
	}
	return true;
}

static void arm(void *ctx, unsigned port, uint32_t ms)
{
	(void)ctx;
	(void)port;
	armed = true;
	deadline_ms = now_ms + ms;
}

static void cancel(void *ctx, unsigned port)
{
	(void)ctx;
	(void)port;
	armed = false;
}

static bool link(void *ctx, unsigned port)
{
	(void)ctx;
	(void)port;
	return carrier;
}

static uint32_t seed(void *ctx)
{
	(void)ctx;
	return seed_value;
}

static void gm(void *ctx, unsigned port, uint64_t *id, uint8_t *domain)
{
	(void)ctx;
	(void)port;
	*id = 0;
	*domain = 0;
}

static const struct adp_ports ports = { NULL, transmit, arm, cancel, gm, link, seed };
static const struct adp_entity entity = { .entity_id = 0x1122334455667788ull, .mac = 0x001b921122aa };

// Run the machine's timers up to `until`.
static void run_until(struct adp *a, uint64_t until)
{
	while (armed && deadline_ms <= until) {
		now_ms = deadline_ms;
		armed = false;
		adp_timer_expired(a);
	}
	now_ms = until;
}

static void reset_log(void)
{
	sends = 0;
	memset(sent_at, 0, sizeof sent_at);
	memset(sent_index, 0, sizeof sent_index);
}

static void discover(struct adp *a)
{
	uint8_t f[ADP_FRAME_BYTES] = { 0 };
	wire_put_be(f + 12, ADP_ETHERTYPE, 2);
	f[ADP_HEADER_BYTES] = ADP_SUBTYPE;
	f[ADP_HEADER_BYTES + 1u] = ADP_MSG_ENTITY_DISCOVER;
	wire_put_be(f + ADP_HEADER_BYTES + 2u, ADP_CONTROL_DATA_LENGTH, 2);
	adp_rx(a, f, sizeof f);
}

// The first ENTITY_AVAILABLE sent at or after `from`, relative to it.
static uint64_t first_seen_after(uint64_t from)
{
	for (unsigned k = 0; k < sends; ++k) {
		if (sent_at[k] >= from) {
			return sent_at[k] - from;
		}
	}
	return UINT64_MAX;
}

// Frames `from` to `to` - 1: every gap is the periodic one, and the index
// rises by one per frame.
static void check_cadence_range(unsigned from, unsigned to, const char *what, uint32_t s)
{
	for (unsigned k = from + 1u; k < to; ++k) {
		uint64_t gap = sent_at[k] - sent_at[k - 1];
		if (gap < PERIOD_MIN_MS || gap > PERIOD_MAX_MS || sent_index[k] != sent_index[k - 1] + 1u) {
			fprintf(stderr, "FAIL %s, seed %#x: frame %u %llu ms after frame %u (index %u then %u), "
				"the period is %u to %u ms\n", what, s, k, (unsigned long long)gap, k - 1,
				sent_index[k - 1], sent_index[k], PERIOD_MIN_MS, PERIOD_MAX_MS);
			assert(0);
		}
	}
}

static void check_cadence(const char *what, uint32_t s)
{
	check_cadence_range(0, sends, what, s);
}

enum bring_up { LINK_RETURN, OPENED_PORT, STARTUP };

static const char *const bring_up_name[] = { "link return", "start that opened the port", "startup" };

// A machine whose interface comes up at `up_ms` by `how`, its log reset there.
static void bring_up(struct adp *a, enum bring_up how, uint32_t s, uint64_t up_ms)
{
	now_ms = 0;
	armed = false;
	seed_value = s;
	reset_log();
	adp_init(a, &entity, &ports, 0, 0);
	switch (how) {
	case LINK_RETURN:
		carrier = true;
		adp_set_enable(a, true);
		run_until(a, up_ms - 3000u);
		carrier = false;
		adp_link_change(a, false);                      // down for 3 s
		assert(a->state == ADP_STATE_DOWN && !armed);
		run_until(a, up_ms);
		reset_log();
		carrier = true;
		adp_link_change(a, true);
		break;
	case OPENED_PORT:
		carrier = true;
		run_until(a, up_ms);
		adp_enable_after_link_up(a);
		break;
	case STARTUP:
		carrier = true;
		run_until(a, up_ms);
		adp_set_enable(a, true);
		break;
	}
}

static uint32_t first_draw_max(enum bring_up how)
{
	return how == STARTUP ? ADP_DELAY_STARTUP_MAX_MS : ADP_DELAY_MAX_MS;
}

// The schedule after the link-up, with nothing received.
static void schedule(enum bring_up how, uint32_t s)
{
	const uint64_t up = 40000u;
	struct adp a;
	bring_up(&a, how, s, up);
	run_until(&a, up + 120000u);
	if (sends == 0u || sent_at[0] - up > first_draw_max(how)) {
		fprintf(stderr, "FAIL %s, seed %#x: first ENTITY_AVAILABLE %lld ms after the link-up "
			"(limit %u ms)\n", bring_up_name[how], s,
			sends ? (long long)(sent_at[0] - up) : -1LL, first_draw_max(how));
		assert(0);
	}
	assert(how != LINK_RETURN || a.last_draw == ADP_DRAW_DELAY);
	if (how == STARTUP || how == OPENED_PORT) {
		assert(sent_index[0] == 0u);
	}
	check_cadence(bring_up_name[how], s);
	// A far side returning up to 6 s after the local carrier sees the
	// entity within one period of its return, well within 20 s.
	for (uint64_t late = 0; late <= FAR_LATE_MAX_MS; late += 100u) {
		uint64_t seen = first_seen_after(up + late);
		assert(seen <= PERIOD_MAX_MS && late + seen < VISIBLE_MAX_MS);
	}
}

// One ENTITY_DISCOVER `at_ms` after the link-up: the ENTITY_AVAILABLEs in the
// 6 s after it.
static void single_discover(enum bring_up how, uint32_t s, uint64_t at_ms)
{
	const uint64_t up = 40000u;
	struct adp a;
	bring_up(&a, how, s, up);
	run_until(&a, up + at_ms);
	unsigned before = sends;
	discover(&a);
	uint64_t t = now_ms;
	run_until(&a, t + DISCOVER_WINDOW_MS);
	unsigned n = sends - before;
	uint64_t answer = n ? sent_at[before] - t : UINT64_MAX;
	if (n < 1u || n > 2u || answer > ADP_DELAY_MAX_MS) {
		fprintf(stderr, "FAIL %s, seed %#x: one ENTITY_DISCOVER %llu ms after the link-up, then %u "
			"ENTITY_AVAILABLE in %u ms (expected 1 or 2), the first %lld ms after it (limit %u ms)\n",
			bring_up_name[how], s, (unsigned long long)at_ms, n, DISCOVER_WINDOW_MS,
			answer == UINT64_MAX ? -1LL : (long long)answer, ADP_DELAY_MAX_MS);
		assert(0);
	}
	// The frames before it keep the link-up's cadence. The answer follows a
	// fresh 0 to 4 s draw (Milan v1.2 5.6.3.5.4), so it may come soon after
	// the previous frame; from the answer on, the period again.
	run_until(&a, t + 60000u);
	check_cadence_range(0, before, bring_up_name[how], s);
	check_cadence_range(before, sends, bring_up_name[how], s);
	assert(before == 0u || sent_index[before] == sent_index[before - 1u] + 1u);
}

// A link loss stops the pending advertisement; the next return draws its own
// delay. A DISCOVER or a grandmaster change while one is due adds nothing.
static void loss_and_discover_while_due(uint32_t s)
{
	struct adp a;
	bring_up(&a, LINK_RETURN, s, 40000u);
	assert(a.state == ADP_STATE_DELAY);
	unsigned before = sends;
	discover(&a);
	adp_gm_change(&a);
	assert(a.state == ADP_STATE_DELAY && sends == before);
	carrier = false;
	adp_link_change(&a, false);
	assert(a.state == ADP_STATE_DOWN && !armed);
	run_until(&a, 60000u);
	assert(sends == before);
	carrier = true;
	adp_link_change(&a, true);
	assert(a.state == ADP_STATE_DELAY && a.last_draw == ADP_DRAW_DELAY);
	run_until(&a, 60000u + ADP_DELAY_MAX_MS);
	assert(sends == before + 1u && sent_at[before] - 60000u <= ADP_DELAY_MAX_MS);
}

int main(void)
{
	static const uint32_t seeds[] = { 0x5eed, 1, 0x1234567, 0xdeadbeef, 0x9636, 42, 0x80000000u, 77 };
	for (unsigned k = 0; k < sizeof seeds / sizeof seeds[0]; ++k) {
		for (unsigned how = LINK_RETURN; how <= STARTUP; ++how) {
			for (uint64_t at = 0; at <= DISCOVER_SWEEP_MS; at += 100u) {
				single_discover((enum bring_up)how, seeds[k], at);
			}
			schedule((enum bring_up)how, seeds[k]);
		}
		loss_and_discover_while_due(seeds[k]);
	}
	puts("PASS after a link-up: first ENTITY_AVAILABLE within the LINK_UP or startup draw, then the "
	     "periodic cadence only; one ENTITY_DISCOVER gets 1 or 2 in the next 6 s");
	return 0;
}
