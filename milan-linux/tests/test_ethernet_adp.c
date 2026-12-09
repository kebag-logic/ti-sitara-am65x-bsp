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
	// Control becomes available before any of the five destinations is claimed.
	enable_ethernet_adp(true);
	assert(a->enabled && a->timer == ADP_TIMER_DELAY && delay == 91);
	adp_timer_expired(a);
	assert(sends == 1 && message == ADP_MSG_ENTITY_AVAILABLE && index_sent == 0);
	// The startup ENTITY_AVAILABLE is the first of the link-up frames,
	// 500 ms apart (patches/milan-fpga/0019).
	assert(!dp->maap_valid && a->timer == ADP_TIMER_DELAY && delay == 500);
	carrier = false;
	adp_link_change(a, false);
	assert(a->state == ADP_STATE_DOWN && sends == 1);
	carrier = true;
	// The link return advertises at once (IEEE 1722.1-2021 Figure 6-3,
	// LINK_STATE_CHANGE), then repeats 500 ms later.
	adp_link_change(a, true);
	assert(sends == 2 && index_sent == 1);
	assert(a->timer == ADP_TIMER_DELAY && delay == 500);
	enable_ethernet_adp(false);
	assert(sends == 3 && message == ADP_MSG_ENTITY_DEPARTING);
	puts("PASS startup, unclaimed media, link return and departure");
}
