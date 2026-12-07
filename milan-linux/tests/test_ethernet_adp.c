// SPDX-License-Identifier: Apache-2.0
// Exercise the host readiness transitions against the real PAAD-AE.
#define main ctrld_main
#include "../src/milan_ctrld.c"
#undef main
#include <assert.h>

static bool carrier;
static unsigned sends;
static uint8_t message;
static uint32_t index_sent, delay;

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
	return 0x5eed;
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
	dp->maap_valid = true;
	dp->maap_count = 5;
	update_ethernet_adp(0);
	assert(!a->enabled && a->timer == ADP_TIMER_NONE);
	ethernet_control_ready = true;
	dp->maap_count = 4;
	update_ethernet_adp(0);
	assert(!a->enabled && a->timer == ADP_TIMER_NONE && sends == 0);
	dp->maap_count = 5;
	update_ethernet_adp(0);
	assert(a->state == ADP_STATE_DELAY &&
	       a->last_draw == ADP_DRAW_STARTUP && delay == 91);
	adp_timer_expired(a);
	assert(sends == 1 && message == ADP_MSG_ENTITY_AVAILABLE &&
	       index_sent == 0);
	assert(a->state == ADP_STATE_WAITING &&
	       a->timer == ADP_TIMER_ADVERTISE && delay == 5000);
	dp->maap_valid = false;
	update_ethernet_adp(0);
	assert(!a->enabled && a->state == ADP_STATE_DOWN &&
	       a->timer == ADP_TIMER_NONE);
	assert(sends == 2 && message == ADP_MSG_ENTITY_DEPARTING &&
	       index_sent == 1);
	dp->maap_valid = true;
	update_ethernet_adp(0);
	assert(a->state == ADP_STATE_DELAY && a->last_draw == ADP_DRAW_STARTUP);
	adp_timer_expired(a);
	assert(sends == 3 && message == ADP_MSG_ENTITY_AVAILABLE &&
	       index_sent == 0);
	for (unsigned order = 0; order < 2; ++order) {
		unsigned before = sends;
		carrier = fab.link_up = false;
		if (order == 0) adp_link_change(a, false);
		dp->maap_valid = false;
		update_ethernet_adp(0);
		if (order == 1) adp_link_change(a, false);
		assert(!a->enabled && sends == before);
		carrier = fab.link_up = true;
		adp_link_change(a, true);
		assert(a->timer == ADP_TIMER_NONE);
		dp->maap_valid = true;
		update_ethernet_adp(0);
		assert(a->last_draw == ADP_DRAW_DELAY && delay <= 4000);
		adp_timer_expired(a);
		assert(index_sent == order + 1);
	}
	puts("PASS readiness, 91 ms expiry, 5 s timer, withdrawal, departure, reacquisition and link draw");
}
