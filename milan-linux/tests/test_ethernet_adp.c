// SPDX-License-Identifier: Apache-2.0
// Exercise the host readiness transitions against the real PAAD-AE.
#define main ctrld_main
#include "../src/milan_ctrld.c"
#undef main
#include <assert.h>

static bool carrier;
static unsigned sends;
static uint8_t message;
static uint32_t index_sent, delay, seed_value = 0x5eed;

static bool transmit(void *ctx, unsigned port, const uint8_t *frame, size_t len)
{
	(void)ctx;
	(void)port;
	assert(len == ADP_FRAME_BYTES);
	message = frame[15] & 15;
	index_sent = wire_be32(frame + 50);
	++sends;
	return true;
}

static void arm(void *ctx, unsigned port, uint32_t ms)
{
	(void)ctx;
	(void)port;
	delay = ms;
}
static void cancel(void *ctx, unsigned port)
{
	(void)ctx;
	(void)port;
}
static bool fake_link(void *ctx, unsigned port)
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

int main(void)
{
	static struct milan_dp data;
	static const struct adp_ports ports = { NULL, transmit,	 arm, cancel,
						gm,   fake_link, seed };
	static const struct adp_entity entity = {
		.entity_id = 0x1122334455667788ull, .mac = 0x001b921122aa
	};
	struct adp *a = &app.adp.ifs[0].adp;
	dp = &data;
	dp->n_sources = 5;
	carrier = fab.link_up = true;
	adp_init(a, &entity, &ports, 0, 0);
	// Control becomes available before any of the five destinations is claimed.
	enable_ethernet_adp(true);
	assert(a->enabled && a->timer == ADP_TIMER_DELAY && delay == 91);
	adp_timer_expired(a);
	assert(sends == 1 && message == ADP_MSG_ENTITY_AVAILABLE && index_sent == 0);
	// Then the periodic schedule, no repeats (Milan v1.2 5.6.3.5.9).
	assert(!dp->maap_valid && a->timer == ADP_TIMER_ADVERTISE && delay == ADP_ADVERTISE_MS);
	carrier = false;
	adp_link_change(a, false);
	assert(a->state == ADP_STATE_DOWN && sends == 1);
	carrier = true;
	// A link return advertises after the LINK_UP draw, 0 to 4 s (Milan v1.2
	// 5.6.3.5.3, Table 5.50), not at the transition.
	adp_link_change(a, true);
	assert(sends == 1 && a->last_draw == ADP_DRAW_DELAY && a->timer == ADP_TIMER_DELAY &&
	       delay <= ADP_DELAY_MAX_MS);
	adp_timer_expired(a);
	assert(sends == 2 && index_sent == 1 && a->timer == ADP_TIMER_ADVERTISE);
	enable_ethernet_adp(false);
	assert(sends == 3 && message == ADP_MSG_ENTITY_DEPARTING);
	puts("PASS startup, unclaimed media, link return and departure");

	// A start on a link already up takes the startup draw, 0 to 2 s (Milan
	// v1.2 5.6.3.5.2); a link return the LINK_UP draw, 0 to 4 s (5.6.3.5.3).
	uint32_t longest_start = 0, longest_return = 0;
	for (seed_value = 1; seed_value <= 1000u; ++seed_value) {
		carrier = true;
		adp_init(a, &entity, &ports, 0, 0);
		enable_ethernet_adp(true);
		assert(a->last_draw == ADP_DRAW_STARTUP && a->timer == ADP_TIMER_DELAY);
		longest_start = delay > longest_start ? delay : longest_start;
		carrier = false;
		adp_link_change(a, false);
		carrier = true;
		adp_link_change(a, true);
		assert(a->last_draw == ADP_DRAW_DELAY && a->timer == ADP_TIMER_DELAY);
		longest_return = delay > longest_return ? delay : longest_return;
	}
	assert(longest_start <= 2000u);
	assert(longest_return > 2000u && longest_return <= 4000u);
	puts("PASS a start with the link up draws 0 to 2 s, a link return 0 to 4 s");
}
