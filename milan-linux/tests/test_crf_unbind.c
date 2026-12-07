// SPDX-License-Identifier: Apache-2.0
// Exercise the actual expiry transition after the binding changes while RX waits.
#include "../src/crf_rx.c"
#include <assert.h>
#include <stdio.h>

int main(void)
{
    struct milan_dp dp = {.n_sinks = 1};
    struct milan_dp_sink bound = {.stream_id=1,.dest_mac=0x91e0f000fe01ULL,
        .vlan_id=2,.listening=1,.bound=1,.binds=1,.format=CRF_MILAN_FORMAT,.started=1};
    struct crf_rx x = {.cfg={.dp=&dp,.sink=0}};
    struct milan_media_crf running = {.stream_id=1,.active=1,.locked=1};
    running.milan.binds=1;
    running.milan.valid=MILAN_SI_VALID;
    running.milan.value[MILAN_SI_MEDIA_LOCKED]=1;
    for (unsigned scenario=0; scenario<5; scenario++) {
        dp.sinks[0]=bound;
        struct milan_media_crf rep=running;
        enum cstate state=C_RUNNING;
        bool have_seq=true;
        struct grid grid={.have=true};
        // The receive loop cached C_RUNNING before poll(). The controller may
        // unbind, stop, or rebind while poll waits and the old deadline expires.
        if (scenario==0) dp.sinks[0].bound=dp.sinks[0].listening=0;
        if (scenario==1) dp.sinks[0].started=0;
        if (scenario==2) dp.sinks[0].binds++;
        if (scenario==3) shmblk_begin(&dp);
        interrupt(&x,&rep,&state,&have_seq,&grid);
        if (scenario==3) shmblk_end(&dp);
        if (scenario<4) {
            assert(rep.milan.value[MILAN_SI_STREAM_INTERRUPTED]==0);
            assert(rep.stream_interrupted==0 && rep.locked && rep.active);
            assert(state==C_RUNNING && have_seq && grid.have);
        } else {
            // An unchanged live binding must still count genuine packet loss.
            assert(rep.milan.value[MILAN_SI_STREAM_INTERRUPTED]==1);
            assert(rep.stream_interrupted==1 && !rep.locked && !rep.active);
            assert(rep.milan.value[MILAN_SI_MEDIA_UNLOCKED]==1);
            assert(state==C_WAITING && !have_seq && !grid.have);
        }
    }
    puts("test_crf_unbind: PASS (unbind, stop, rebind, busy writer, genuine loss)");
    return 0;
}
