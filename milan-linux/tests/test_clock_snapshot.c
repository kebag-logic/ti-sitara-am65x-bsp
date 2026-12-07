// SPDX-License-Identifier: Apache-2.0
// A busy datapath publisher must not turn a selected AAF source into INTERNAL.
#define main mediad_program_main
#include "../src/milan_mediad.c"
#undef main
#include "../src/listener.c"
#include <assert.h>

int main(void)
{
    struct milan_dp dp = {0};
    struct media_ref refs[5] = {0};
    struct media_clock mc;
    struct listener ls = {0};
    struct input in = {.state=L_RUNNING, .on_clock=LOCK_RUNS, .ref=&refs[4]};
    const unsigned source = MEDIA_CLOCK_AAF0 + 3;
    dp.clock_source = source;
    media_clock_init(&mc);
    refs[4] = (struct media_ref){.run=1, .locked=true, .first_ts=1000000000,
                               .last_ts=1025000000, .samples=1200};
    // Stream packets are on the grid, but its selected reference is not mature yet.
    follow_clock_source(&mc, &dp, refs, true, 4, 1025000000);
    ls.clock=mc;
    set_locked(&in.rep, synchronized(&ls,3,&in,source));
    assert(!in.rep.locked);
    struct media_clock before=mc;
    shmblk_begin(&dp);
    follow_clock_source(&mc, &dp, refs, true, 4, 1026000000);
    ls.clock=mc;
    set_locked(&in.rep, synchronized(&ls,3,&in,source));
    if (memcmp(&mc,&before,sizeof mc) || in.rep.locked) {
        fprintf(stderr,"FAIL busy datapath switched source %u -> %u; AAF locks %llu/%llu\n",
                source, mc.source, (unsigned long long)in.rep.media_locked, (unsigned long long)in.rep.media_unlocked);
        return 1;
    }
    shmblk_end(&dp);
    follow_clock_source(&mc, &dp, refs, true, 4, 1027000000);
    ls.clock=mc; set_locked(&in.rep,synchronized(&ls,3,&in,source));
    refs[4].last_ts=1250000000; refs[4].samples=12000;
    follow_clock_source(&mc, &dp, refs, true, 4, 1250000000);
    ls.clock=mc; set_locked(&in.rep,synchronized(&ls,3,&in,source));
    assert(in.rep.media_locked==1 && in.rep.media_unlocked==0);
    // A real source selection is still honored, including INTERNAL and absent dp.
    dp.clock_source=MEDIA_CLOCK_INTERNAL;
    follow_clock_source(&mc, &dp, refs, true, 4, 1251000000);
    assert(mc.source==MEDIA_CLOCK_INTERNAL);
    follow_clock_source(&mc, NULL, refs, true, 4, 1252000000);
    assert(mc.source==MEDIA_CLOCK_INTERNAL);
    puts("PASS clock snapshot: busy writer, AAF 1/0 acquisition, valid source change");
    return 0;
}
