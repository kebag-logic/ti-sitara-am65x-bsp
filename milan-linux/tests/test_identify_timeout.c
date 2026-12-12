// SPDX-License-Identifier: Apache-2.0
// Exercise the real AECP owner and its wire fan-out with a deterministic clock.
#define main identify_regression
#include "test_identify.c"
#undef main

int main(void)
{
    identify_regression();
    // This deterministic test has no remote thread answering liveness probes.
    for (unsigned i = 0; i < AECP_REGISTRATIONS; ++i)
        core.registry[0][i].deadline = 120000u;
    struct aecp_descriptor *d = NULL;
    for (size_t i = 0; i < model.count; ++i)
        if (desc[i].type == 26 && desc[i].index == 0) d = &desc[i];
    assert(d != NULL);
    // Same reset_time advertised by the daemon's default configuration: microseconds.
    wire_put_be(d->value + 90, 30000000u, 4);
    ms = 100;
    unsigned n0 = notices[0], n1 = notices[1];
    command(0x18, 0x100, 255);
    ms = 30099; pump(); assert(core.identify == 255);
    ms = 30100; pump();
    assert(core.identify == 0 && "FAIL: IDENTIFY did not expire after 30 seconds");
    assert(d->value[108] == 0 && last_value == 0);
    assert(notices[0] == n0 + 1 && notices[1] == n1 + 2);
    command(0x19, 0x100, 0); assert(response_value == 0);
    puts("PASS: default expiry, descriptor/GET value, unsolicited SET_CONTROL to both controllers");

    wire_put_be(d->value + 90, 2000000u, 4);
    ms = 40000; command(0x18, 0x100, 255);
    n0 = notices[0]; n1 = notices[1];
    ms = 41999; command(0x18, 0x100, 255);
    assert(notices[0] == n0 && notices[1] == n1);
    ms = 42000; pump(); assert(core.identify == 255);
    ms = 43998; pump(); assert(core.identify == 255);
    ms = 43999; pump(); assert(core.identify == 0);
    assert(notices[0] == n0 + 1 && notices[1] == n1 + 1);
    puts("PASS: configured interval and repeated SET255 refresh without duplicate notice");

    ms = 50000; command(0x18, 0x100, 255);
    ms = 50100; command(0x18, 0x100, 0);
    n0 = notices[0]; n1 = notices[1];
    ms = 53000; pump(); assert(core.identify == 0);
    assert(notices[0] == n0 && notices[1] == n1);
    struct identify_button b = {.code = KEY_PROG1};
    event(&b, 1, 53000); assert(tick(&b, 53050));
    n0 = notices[0]; n1 = notices[1];
    event(&b, 0, 53100); assert(!tick(&b, 53150));
    event(&b, 1, 53200); assert(tick(&b, 53250));
    assert(core.identify == 0 && last_value == 0);
    assert(notices[0] == n0 + 1 && notices[1] == n1 + 1);
    ms = 56000; pump(); assert(core.identify == 0);
    puts("PASS: SET0 cancellation and debounced button toggles off with both notifications");

    assert(aecp_identify_toggle(&core, 0)); pump();
    n0 = notices[0]; n1 = notices[1];
    ready = false; ms = 58000; pump(); assert(core.identify == 255);
    ready = true; room = false; pump(); assert(core.identify == 0);
    assert(notices[0] == n0 && notices[1] == n1);
    room = true; pump();
    assert(notices[0] == n0 + 1 && notices[1] == n1 + 1 && last_value == 0);
    puts("PASS: button-start expiry retained across face and transport backpressure");

    // A SET0 whose face acknowledgement fails must restore the old deadline too.
    ms = 60000; command(0x18, 0x100, 255);
    allow_status = true; defer = true;
    ms = 60100; command(0x18, 0x100, 0);
    assert(core.identify == 255 && core.waiting);
    ms += AECP_WAIT_MS + 1; pump();
    assert(core.identify == 255 && !core.waiting && response_status != 0);
    defer = false; ready = true; allow_status = false;
    ms = 61999; pump(); assert(core.identify == 255);
    ms = 62000; pump(); assert(core.identify == 0);
    puts("PASS: rejected SET0 rolls back its timer with the value");

    // Millisecond clock wraps; the interval must still be exactly two seconds.
    ms = UINT32_MAX - 1000u; command(0x18, 0x100, 255);
    ms = 998; pump(); assert(core.identify == 255);
    ms = 999; pump(); assert(core.identify == 0);
    puts("PASS: timeout across clock wrap");

    // While a press keeps identification on, IDENTIFY_NOTIFICATION again each second: la_avdecc ends an entity's
    // identification 1.2 s after its last one (ControllerImpl's watchdog, avdeccControllerImplOverrides.cpp)
    wire_put_be(d->value + 90, 5000000u, 4);
    ms = 70000; unsigned k = identifies;
    assert(aecp_identify_toggle(&core, 0)); pump();
    assert(core.identify == 255 && identifies == k + 1);
    ms = 70999; pump(); assert(identifies == k + 1);
    ms = 71000; pump(); assert(identifies == k + 2 && "FAIL: no IDENTIFY_NOTIFICATION a second later");
    ms = 72000; pump(); assert(identifies == k + 3);
    ms = 72500; pump(); assert(identifies == k + 3);
    assert(aecp_identify_toggle(&core, 0)); pump(); assert(core.identify == 0);
    ms = 75000; pump(); assert(identifies == k + 3);
    puts("PASS: IDENTIFY_NOTIFICATION each second while a press keeps identification on, none once a press ends it");

    ms = 80000; assert(aecp_identify_toggle(&core, 0)); pump();
    k = identifies;
    for (ms = 81000; ms <= 84000; ms += 1000) pump();
    ms = 84999; pump(); assert(core.identify == 255 && identifies == k + 4);
    ms = 85000; pump(); assert(core.identify == 0 && identifies == k + 4);
    ms = 88000; pump(); assert(identifies == k + 4);
    ms = 90000; assert(aecp_identify_toggle(&core, 0)); pump();
    k = identifies;
    ms = 90500; command(0x18, 0x100, 0); assert(core.identify == 0);
    ms = 92000; pump(); assert(identifies == k);
    ms = 93000; command(0x18, 0x100, 255);
    ms = 96000; pump(); assert(core.identify == 255 && identifies == k);
    command(0x18, 0x100, 0);
    puts("PASS: none after its expiry or a controller's SET_CONTROL 0; none for a controller's identification");

    // a notice the transport refuses waits, and neither repeats nor blocks the expiry
    wire_put_be(d->value + 90, 2000000u, 4);
    ms = 100000; assert(aecp_identify_toggle(&core, 0)); pump();
    k = identifies;
    room = false; ms = 101000; pump(); assert(identifies == k);
    room = true; pump(); assert(identifies == k + 1);
    pump(); assert(identifies == k + 1);
    room = false; ms = 102000; pump(); assert(core.identify == 0);
    room = true; pump(); assert(core.identify == 0 && identifies == k + 1);
    ms = 104000; pump(); assert(identifies == k + 1);
    puts("PASS: a refused IDENTIFY_NOTIFICATION sent once when the transport takes it; the expiry not held");
    return 0;
}
