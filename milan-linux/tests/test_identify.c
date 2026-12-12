// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
//
// test_identify.c - the local Identify toggle in the AECP core and the USER
// key's debounce, without the daemon (IDENTIFY.md, "Host checks"). A press
// that starts identification also sends IDENTIFY_NOTIFICATION (IEEE
// 1722.1-2021 7.4.39, Milan v1.2 5.4.5.4) as la_avdecc, the controller Hive
// runs, takes it (CommandStateMachine::handleAecpResponse): an AEM unsolicited
// response to the identification multicast address 91:e0:f0:01:00:01 with
// controller_entity_id 90:e0:f0:ff:fe:01:00:01 (AemAecpdu::Identify_Mac_Address,
// Identify_ControllerEntityID). Its payload is SET_CONTROL's for the IDENTIFY
// control (la_avdecc reads only the target_entity_id).

#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "identify.h"
#include "aecp.h"
#include "aecp_image.h"
#include "aecp_entity_gen.h"
#include "wire.h"
// Weak only so this exact test runs against the unmodified core, failing at runtime.
extern bool aecp_identify_toggle(struct aecp *, uint16_t) __attribute__((weak));
static struct aecp core;
static struct aecp_model model;
static struct aecp_descriptor desc[AECP_ENTITY_DESCRIPTORS];
static uint8_t values[AECP_ENTITY_VALUE_BYTES];
static struct aecp_event events[AECP_ENTITY_DESCRIPTORS];
static uint32_t latency[AECP_ENTITY_OUTPUTS];
static unsigned notices[2], responses, changes;
static uint8_t last_value, response_value;
static uint32_t ms;
static bool ready = true, room = true, defer;
static bool allow_status;
static unsigned response_status;
// IDENTIFY_NOTIFICATIONs sent, the SET_CONTROL notices sent before the last, and its sequence_id
static unsigned identifies, notices_before_identify;
static uint16_t identify_seq;
static bool send_frame(void *ctx, unsigned iface, const uint8_t *f, size_t n, uint32_t cookie)
{
	(void)ctx; (void)iface; (void)cookie;
	if (!room) return false;
	assert(n >= 38);
	unsigned cmd = wire_be16(f + 36);
	if (cmd == 0x8018) {
		assert(n == 43 && (f[16] >> 3) == 0);
		assert(wire_be16(f + 38) == 26 && wire_be16(f + 40) == 0);
		uint64_t controller = wire_be64(f + 26);
		assert(controller == 0x100 || controller == 0x200);
		++notices[controller == 0x200];
		last_value = f[42];
	} else if (cmd == 0x8026) {
		assert(n == 43 && (f[15] & 15) == 1 && (f[16] >> 3) == 0 && (wire_be16(f + 16) & 0x7ff) == 12 + 5);
		assert(((uint64_t)wire_be32(f) << 16 | wire_be16(f + 4)) == 0x91e0f0010001ull);
		assert(((uint64_t)wire_be32(f + 6) << 16 | wire_be16(f + 10)) == 0x020000000001ull);
		assert(wire_be64(f + 18) == 0x020000fffe000001ull && wire_be64(f + 26) == 0x90e0f0fffe010001ull);
		assert(wire_be16(f + 38) == 26 && wire_be16(f + 40) == 0 && f[42] == 255);
		assert(identifies == 0 || (uint16_t)(wire_be16(f + 34) - identify_seq) == 1);
		identify_seq = (uint16_t)wire_be16(f + 34);
		notices_before_identify = notices[0] + notices[1];
		++identifies;
	} else {
		++responses;
		if (cmd == 0x19 || cmd == 0x18) {
			response_status = f[16] >> 3;
			assert(response_status == 0 || allow_status);
			response_value = f[42];
		}
	}
	return true;
}
static uint32_t clock_ms(void *p) { (void)p; return ms; }
static void timer(void *p, bool on, uint32_t at) { (void)p; (void)on; (void)at; }
static bool applied(void *p) { (void)p; return ready; }
static void changed(void *p, enum aecp_change k, uint16_t t, uint16_t i)
{ (void)p; assert(k == AECP_CHANGE_IDENTIFY && t == 26 && i == 0); ++changes; if (defer) ready = false; }
static void pump(void) { for (unsigned i = 0; i < 10; ++i) (void)aecp_poll(&core); }
static void command(unsigned cmd, uint64_t controller, unsigned value)
{
	uint8_t f[43] = {0};
	wire_put_be(f, 0x020000000001ull, 6);
	wire_put_be(f + 6, 0x020000000002ull, 6);
	wire_put_be(f + 12, 0x22f0, 2);
	f[14] = 0xfb;
	unsigned bytes = (cmd == 0x24 ? 0 : cmd == 0x18 ? 5 : 4);
	wire_put_be(f + 16, 12 + bytes, 2);
	wire_put_be(f + 18, 0x020000fffe000001ull, 8);
	wire_put_be(f + 26, controller, 8);
	wire_put_be(f + 36, cmd, 2);
	wire_put_be(f + 38, 26, 2); f[42] = value;
	aecp_rx(&core, 0, f, 38 + bytes); pump();
}
static void event(struct identify_button *b, int v, uint64_t at)
{
	struct input_event e = {.type = EV_KEY, .code = KEY_PROG1, .value = v};
	identify_button_event(b, &e, at);
}
static bool tick(struct identify_button *b, uint64_t at)
{
	if (!identify_button_tick(b, at)) return false;
	assert(aecp_identify_toggle != NULL && "FAIL: no local IDENTIFY owner API");
	assert(aecp_identify_toggle(&core, 0));
	pump(); return true;
}
int main(void)
{
	assert(aecp_image_load(&model, aecp_entity_image, sizeof aecp_entity_image, AECP_ENTITY_CRC,
		desc, AECP_ENTITY_DESCRIPTORS, values, sizeof values));
	static struct aecp_ports ports = {.send = send_frame, .now_ms = clock_ms, .random = clock_ms,
		.timer = timer, .changed = changed, .applied = applied};
	static struct aecp_config cfg = {.entity_id = 0x020000fffe000001ull, .mac = {0x020000000001ull},
		.interfaces = 1, .model = &model, .events = events, .latency = latency};
	assert(aecp_init(&core, &cfg, &ports)); aecp_open(&core);
	command(0x24, 0x100, 0); command(0x24, 0x200, 0);
	command(0x19, 0x100, 0); assert(response_value == 0);
	struct identify_button b = {.code = KEY_PROG1};
	event(&b, 1, 100); event(&b, 0, 105); event(&b, 1, 110);
	assert(!tick(&b, 159)); assert(tick(&b, 160));
	assert(core.identify == 255 && last_value == 255 && changes == 1);
	assert(notices[0] == 1 && notices[1] == 1);
	assert(identifies == 1 && "FAIL: a press that starts identification sent no IDENTIFY_NOTIFICATION");
	assert(notices_before_identify == 2); // after the SET_CONTROL fan-out, which is unchanged
	unsigned before = responses; pump(); assert(responses == before); // local has no solicited reply
	event(&b, 2, 200); assert(!tick(&b, 4200)); // >3 s hold: no extra action
	event(&b, 0, 4210); assert(!tick(&b, 4260));
	event(&b, 1, 4300); assert(tick(&b, 4350));
	assert(core.identify == 0 && notices[0] == 2 && notices[1] == 2);
	assert(identifies == 1); // ending it is not announced: la_avdecc reads any notification as identifying
	command(0x19, 0x100, 0); assert(response_value == 0);
	command(0x18, 0x100, 255); assert(core.identify == 255 && response_value == 255);
	assert(notices[0] == 2 && notices[1] == 3); // requesting controller excluded
	assert(identifies == 1); // a controller's change: its SET_CONTROL fan-out only
	command(0x18, 0x100, 255); assert(notices[1] == 3); // no change, no notice
	command(0x19, 0x100, 0); assert(response_value == 255);
	ready = false; assert(!aecp_identify_toggle(&core, 0)); ready = true;
	room = false; assert(aecp_identify_toggle(&core, 0)); pump();
	assert(!aecp_identify_toggle(&core, 0)); // backpressure retains one change
	room = true; pump(); assert(notices[0] == 3 && notices[1] == 4 && last_value == 0);
	assert(identifies == 1);
	assert(!aecp_identify_toggle(&core, 99));
	defer = true;
	assert(aecp_identify_toggle(&core, 0)); pump();
	assert(notices[0] == 3 && notices[1] == 4); // no notification before face acknowledgement
	assert(identifies == 1);
	defer = false; ready = true; pump();
	assert(notices[0] == 4 && notices[1] == 5 && last_value == 255);
	assert(identifies == 2 && notices_before_identify == 9);
	core.locked = true; core.lock_owner = 0x100; core.lock_deadline = 100000;
	assert(aecp_identify_toggle(&core, 0)); pump(); // local button is not a foreign controller
	assert(last_value == 0 && notices[0] == 5 && notices[1] == 6);
	assert(identifies == 2);
	core.locked = false;
	// transport backpressure: the SET_CONTROL fan-out and the IDENTIFY_NOTIFICATION each delivered once
	room = false; assert(aecp_identify_toggle(&core, 0)); pump();
	assert(identifies == 2);
	room = true; pump();
	assert(notices[0] == 6 && notices[1] == 7 && last_value == 255);
	assert(identifies == 3 && notices_before_identify == 13);
	pump(); assert(identifies == 3);
	assert(aecp_identify_toggle(&core, 0)); pump();
	assert(core.identify == 0 && notices[0] == 7 && notices[1] == 8 && identifies == 3);
	struct input_event dropped = {.type = EV_SYN, .code = SYN_DROPPED};
	identify_button_event(&b, &dropped, 5000); event(&b, 0, 5001); event(&b, 1, 5100);
	assert(!tick(&b, 5200));
	// the board's key by its evdev name: PB2's USER gpio-key, the SK's PMIC push button (SW5)
	const struct identify_source *pb2 = identify_source_find("pb2-identify");
	const struct identify_source *pmic = identify_source_find("tps65219-pwrbutton");
	assert(pb2 != NULL && pb2->code == KEY_PROG1);
	assert(pmic != NULL && pmic->code == KEY_POWER);
	assert(identify_source_find("gpio-keys") == NULL && identify_source_find("") == NULL);
	struct identify_button sw5 = {.code = pmic->code};
	struct input_event prog1 = {.type = EV_KEY, .code = KEY_PROG1, .value = 1};
	identify_button_event(&sw5, &prog1, 6000);
	assert(!identify_button_tick(&sw5, 6100)); // not this board's key
	struct input_event power = {.type = EV_KEY, .code = KEY_POWER, .value = 1};
	identify_button_event(&sw5, &power, 6200);
	assert(!identify_button_tick(&sw5, 6249) && identify_button_tick(&sw5, 6250));
	power.value = 0; identify_button_event(&sw5, &power, 6300);
	assert(!identify_button_tick(&sw5, 6400)); // a release is no action
	puts("PASS: identify sources: pb2-identify KEY_PROG1, tps65219-pwrbutton KEY_POWER, other keys ignored");
	puts("PASS: debounced presses, hold/repeat, GET/SET, exact fan-out, backpressure, resync suppression, "
	     "IDENTIFY_NOTIFICATION on a press that starts identification only");
	return 0;
}
