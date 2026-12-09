// SPDX-License-Identifier: Apache-2.0
// The PAAD-AE's ENTITY_AVAILABLEs after the local carrier returns, against
// a far side that passes frames only some time later, as an inline tap or a
// media converter does: the first advertisement the far side sees must follow
// its return within 500 ms for any return up to 6 s after the local carrier, on
// a link return and on a startup with the link up. Afterwards the cadence is
// the periodic one (Milan v1.2 Table 5.50: 5 s plus a 0 to 4 s draw), and
// available_index counts every frame (IEEE 1722.1-2021 6.2.2.15).
#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "adp.h"
#include "wire.h"

#define FAR_LATE_MAX_MS 6000u
#define FIRST_SEEN_MAX_MS 500u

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

static void reset_log(void)
{
	sends = 0;
	memset(sent_at, 0, sizeof sent_at);
}

// The worst delay from the far side's return to the first ENTITY_AVAILABLE
// it sees, over every return 0 to FAR_LATE_MAX_MS after `up_ms` (100 ms
// steps), for the frames logged from `up_ms` on.
static uint64_t worst_first_seen(uint64_t up_ms)
{
	uint64_t worst = 0;
	for (uint64_t late = 0; late <= FAR_LATE_MAX_MS; late += 100u) {
		uint64_t seen = first_seen_after(up_ms + late);
		if (seen > worst) {
			worst = seen;
		}
	}
	return worst;
}

// After the link-up frames, the periodic cadence: every gap from the 14th
// frame on is 5 to 9 s, and the index rises by one per frame.
static void check_cadence(void)
{
	for (unsigned k = 1; k < sends; ++k) {
		assert(sent_index[k] == sent_index[k - 1] + 1u);
	}
	for (unsigned k = 13; k < sends; ++k) {
		uint64_t gap = sent_at[k] - sent_at[k - 1];
		assert(gap >= 5000u && gap <= 9000u);
	}
}

static void link_return(uint32_t s)
{
	struct adp a;
	now_ms = 0;
	armed = false;
	seed_value = s;
	carrier = true;
	reset_log();
	adp_init(&a, &entity, &ports, 0, 0);
	adp_set_enable(&a, true);
	run_until(&a, 30000);
	carrier = false;
	adp_link_change(&a, false);
	assert(a.state == ADP_STATE_DOWN && !armed);
	run_until(&a, 33000);                   // the N1 admin flap: down for 3 s
	reset_log();
	carrier = true;
	adp_link_change(&a, true);
	run_until(&a, 33000 + 60000);
	uint64_t worst = worst_first_seen(33000);
	if (worst > FIRST_SEEN_MAX_MS) {
		fprintf(stderr, "FAIL link return, seed %#x: a far side late by up to %u ms sees its first "
		       "ENTITY_AVAILABLE up to %llu ms after its return (limit %u ms)\n",
		       s, FAR_LATE_MAX_MS, (unsigned long long)worst, FIRST_SEEN_MAX_MS);
		assert(worst <= FIRST_SEEN_MAX_MS);
	}
	assert(sent_at[0] == 33000u);           // IEEE 1722.1-2021 Figure 6-3, LINK_STATE_CHANGE
	check_cadence();

	// A link loss in the middle of the link-up frames stops them; the next
	// return starts again at its own transition.
	carrier = false;
	adp_link_change(&a, false);
	run_until(&a, 200000);
	reset_log();
	carrier = true;
	adp_link_change(&a, true);
	run_until(&a, 202500);
	carrier = false;
	adp_link_change(&a, false);
	unsigned before = sends;
	run_until(&a, 260000);
	assert(sends == before && before >= 3u && sent_at[0] == 200000u);
}

static void startup(uint32_t s)
{
	struct adp a;
	now_ms = 0;
	armed = false;
	seed_value = s;
	carrier = true;
	reset_log();
	adp_init(&a, &entity, &ports, 0, 0);
	adp_set_enable(&a, true);
	run_until(&a, 60000);
	assert(sends > 0u && sent_at[0] <= ADP_DELAY_STARTUP_MAX_MS);   // Milan v1.2 5.6.3.5.2
	assert(sent_index[0] == 0u);
	uint64_t worst = worst_first_seen(0);
	if (worst > FIRST_SEEN_MAX_MS + ADP_DELAY_STARTUP_MAX_MS) {
		fprintf(stderr, "FAIL startup, seed %#x: first ENTITY_AVAILABLE up to %llu ms after the far side\n",
		       s, (unsigned long long)worst);
		assert(0);
	}
	// From the startup draw on, the far side sees one within 500 ms.
	worst = 0;
	for (uint64_t late = sent_at[0]; late <= FAR_LATE_MAX_MS; late += 100u) {
		uint64_t seen = first_seen_after(late);
		worst = seen > worst ? seen : worst;
	}
	assert(worst <= FIRST_SEEN_MAX_MS);
	check_cadence();
}

static void discover_during_burst(void)
{
	struct adp a;
	uint8_t discover[ADP_FRAME_BYTES] = { 0 };
	now_ms = 0;
	armed = false;
	seed_value = 7;
	carrier = false;
	reset_log();
	adp_init(&a, &entity, &ports, 0, 0);
	adp_set_enable(&a, true);
	carrier = true;
	adp_link_change(&a, true);
	wire_put_be(discover + 12, ADP_ETHERTYPE, 2);
	discover[ADP_HEADER_BYTES] = ADP_SUBTYPE;
	discover[ADP_HEADER_BYTES + 1u] = ADP_MSG_ENTITY_DISCOVER;
	wire_put_be(discover + ADP_HEADER_BYTES + 2u, ADP_CONTROL_DATA_LENGTH, 2);
	unsigned before = sends;
	adp_rx(&a, discover, sizeof discover);  // an advertisement is already due
	adp_gm_change(&a);
	assert(sends == before);
	run_until(&a, 60000);
	check_cadence();
}

int main(void)
{
	static const uint32_t seeds[] = { 0x5eed, 1, 0x1234567, 0xdeadbeef, 0x9636, 42, 0x80000000u, 77 };
	for (unsigned k = 0; k < sizeof seeds / sizeof seeds[0]; ++k) {
		link_return(seeds[k]);
		startup(seeds[k]);
	}
	discover_during_burst();
	puts("PASS ENTITY_AVAILABLE within 500 ms of a far side up to 6 s late, at link return and startup");
	return 0;
}
