// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
// A preempted media publisher must not erase the last complete counter sample.
// CLOCK_DOMAIN 0 is always locked on INTERNAL, whatever flexptpd reports
// (Milan v1.2 5.3.11.2), and LOCKED/UNLOCKED keep their invariant across
// source switches.
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <unistd.h>

#include "aecp_far.h"
#include "mbx_contract.h"
#include "shmblk.h"

static struct softfab fab;
static struct milan_dp dp;
static struct milan_media *media;
static struct aecp_far far_side;

static void poll(void)
{
    far_side.next_media_ms = 0;
    aecp_far_poll(&far_side);
}

// ---- CLOCK_DOMAIN 0's LOCKED/UNLOCKED ---------------------------------------

enum { CLOCK_DOMAIN = 36u, CD_LOCKED = 0, CD_UNLOCKED = 1 };
static const uint64_t CD_BIT = 1ull << MBX_CTRCHG_CLOCK_DOMAIN_FIRST;
static const uint64_t AVB_IF_BIT = 1ull << MBX_CTRCHG_AVB_INTERFACE_FIRST;

static struct softfab cd_fab;
static struct milan_dp cd_dp;
static struct aecp_far cd;
static struct milan_media *cd_media;

static void cd_poll(void)
{
    cd.next_media_ms = 0;
    aecp_far_poll(&cd);
}

// GET_COUNTERS CLOCK_DOMAIN 0 word `word`, as a controller reads it (the CTR window)
static uint64_t cd_word(unsigned word)
{
    uint32_t r[4] = {(uint32_t)CLOCK_DOMAIN << MBX_CTR_REQ_TYPE_LSB | 0u << MBX_CTR_REQ_INDEX_LSB,
                     (uint32_t)word << MBX_CTR_WORD_WORD_LSB, 0, 0};
    uint64_t data = ~0ull;
    assert(cd_fab.model.far->answer(cd_fab.model.far->ctx, 0, MBX_MODEL_WIN_CTR, r, &data) == MBX_MODEL_ANSWER);
    return data;
}

// LOCKED/UNLOCKED are (locks, unlocks), LOCKED is UNLOCKED or UNLOCKED + 1, and
// a COUNTERS_CHANGED for CLOCK_DOMAIN 0 was raised (pending, or posted at
// once) exactly when `notified`. Clears it for the next step.
static void cd_expect(uint32_t locks, uint32_t unlocks, bool notified, const char *what)
{
    uint64_t l = cd_word(CD_LOCKED), u = cd_word(CD_UNLOCKED);
    bool pending = ((cd_fab.model.ctr_pending[0] | cd_fab.model.ctr_seen[0]) & CD_BIT) != 0u;
    if (l != locks || u != unlocks || pending != notified || !(l == u || l == u + 1u)) {
        fprintf(stderr, "test_aecp_snapshot: %s: LOCKED/UNLOCKED %llu/%llu (want %u/%u), notified %d (want %d)\n",
                what, (unsigned long long)l, (unsigned long long)u, locks, unlocks, pending, notified);
        assert(0);
    }
    assert(cd_word(32) == (1u << CD_LOCKED | 1u << CD_UNLOCKED));
    cd_fab.model.ctr_pending[0] &= ~CD_BIT;
    cd_fab.model.ctr_seen[0] &= ~CD_BIT;
}

// The media block's clock, as milan-mediad publishes it; the domain reads the
// copy the previous poll took, so poll twice
static void cd_media_clock(uint8_t source, bool locked)
{
    cd_media->clock.source = source;
    cd_media->clock.locked = locked ? 1u : 0u;
    cd_poll();
    cd_poll();
}

static void clock_domain(void)
{
    char name[80];
    snprintf(name, sizeof name, "/milan-aecp-cd-%ld", (long)getpid());
    cd_media = milan_media_create(name);
    assert(cd_media != NULL);
    cd_media->clock.source = 0;
    cd_media->clock.locked = 1;
    struct aecp_far_config cfg = {.n_inputs = 2, .n_outputs = 2, .media_name = name};
    mbx_model_reset(&cd_fab.model);
    aecp_far_init(&cd, &cd_fab, &cd_dp, &cfg);
    cd_fab.model.evt_paused = true; // what is raised stays in the model's sources, for the checks below
    cd_fab.gptp_open = true;
    assert(cd.clock_source == 0u);
    cd_expect(0, 0, false, "before the first poll");

    // start on INTERNAL, gPTP not even seen yet: locked once
    cd_poll();
    cd_expect(1, 0, true, "start on INTERNAL, gPTP unseen");

    // flexptpd's servo flag toggling while the status is live: no flap
    cd_fab.gptp_seen = true;
    for (int k = 0; k < 6; ++k) {
        cd_fab.gptp_last.locked = (k & 1) == 0;
        cd_poll();
        cd_expect(1, 0, false, "INTERNAL, flexptpd locked flag toggling");
    }
    // the status expiring and coming back (softfab.c poll_gptp: gptp_seen and
    // asCapable cleared), servo locked or not: no flap, while asCapable's own
    // AVB_INFO notification still goes out as before
    cd_fab.gm_known = true;
    cd_fab.gm_id = 0x0011223344556677ull;
    for (int k = 0; k < 4; ++k) {
        cd_fab.gptp_seen = cd_fab.as_capable = (k & 1) != 0;
        cd_fab.gptp_last.locked = k >= 2;
        uint16_t avb = cd_fab.model.avb_count[0];
        cd_poll();
        cd_expect(1, 0, false, "INTERNAL, gPTP status expiring and live again");
        assert(cd_fab.model.avb_count[0] != avb);
    }
    // the first grandmaster known since boot is not a change of grandmaster:
    // GPTP_GM_CHANGED stays 0 (Milan v1.2 Table 5.1)
    assert(cd.gm_changes == 0u);
    // a grandmaster change is still an AVB_INTERFACE notification, not a CLOCK_DOMAIN one
    cd_fab.model.ctr_pending[0] = cd_fab.model.ctr_seen[0] = 0;
    cd_fab.gm_id = 0x8899aabbccddeeffull;
    uint32_t gm_changes = cd.gm_changes;
    cd_poll();
    assert(cd.gm_changes == gm_changes + 1u && cd.gm_changes == 1u);
    assert(((cd_fab.model.ctr_pending[0] | cd_fab.model.ctr_seen[0]) & AVB_IF_BIT) != 0u);
    cd_expect(1, 0, false, "INTERNAL, grandmaster change");
    cd_fab.model.ctr_pending[0] = cd_fab.model.ctr_seen[0] = 0;

    // INTERNAL -> the AAF input 0 (CLOCK_SOURCE 2): follows it as before. The
    // media clock still on INTERNAL at the switch says nothing of the AAF
    // input: the lock is kept until milan-mediad shows the source, then the
    // input not locked is one UNLOCKED
    cd.clock_source = 2;
    cd_poll();
    cd_expect(1, 0, false, "INTERNAL -> AAF, not yet following");
    cd_media_clock(0, true);
    cd_expect(1, 0, false, "INTERNAL -> AAF, milan-mediad still on INTERNAL");
    cd_media_clock(2, false);
    cd_expect(1, 1, true, "AAF, following, not locked");
    cd_media_clock(2, true);
    cd_expect(2, 1, true, "AAF locked");
    cd_fab.gptp_seen = false; // gPTP has no say on an input either
    cd_poll();
    cd_expect(2, 1, false, "AAF locked, gPTP status expired");
    cd_media_clock(2, false);
    cd_expect(2, 2, true, "AAF unlocked");
    // the unlocked input -> INTERNAL: one LOCKED at the switch, gPTP still expired
    cd.clock_source = 0;
    cd_poll();
    cd_expect(3, 2, true, "unlocked AAF -> INTERNAL");
    cd_media_clock(0, true);
    cd_expect(3, 2, false, "INTERNAL, the media clock back on it");
    // INTERNAL -> an AAF input already locked: SET_CLOCK_SOURCE moves neither
    // counter, before milan-mediad takes the source nor after (no transient
    // UNLOCKED then LOCKED while its block still shows INTERNAL)
    cd.clock_source = 2;
    cd_poll();
    cd_expect(3, 2, false, "INTERNAL -> locked AAF");
    cd_media_clock(0, true);
    cd_expect(3, 2, false, "INTERNAL -> locked AAF, milan-mediad still on INTERNAL");
    cd_media_clock(2, true);
    cd_expect(3, 2, false, "locked AAF followed");
    // a locked input -> another input not locked: kept until milan-mediad
    // shows the new source, then one UNLOCKED; it locking, one LOCKED
    cd.clock_source = 3;
    cd_poll();
    cd_expect(3, 2, false, "locked AAF 0 -> AAF 1");
    cd_media_clock(2, true);
    cd_expect(3, 2, false, "locked AAF 0 -> AAF 1, milan-mediad still on AAF 0");
    cd_media_clock(3, false);
    cd_expect(3, 3, true, "AAF 1 followed, not locked");
    cd_media_clock(3, true);
    cd_expect(4, 3, true, "AAF 1 locked");
    // a locked input -> INTERNAL: no transition
    cd.clock_source = 0;
    cd_poll();
    cd_expect(4, 3, false, "locked AAF -> INTERNAL");
    cd_media_clock(0, true);
    for (int k = 0; k < 4; ++k) {
        cd_fab.gptp_seen = (k & 1) != 0;
        cd_fab.gptp_last.locked = (k & 2) != 0;
        cd_poll();
        cd_expect(4, 3, false, "INTERNAL again, gPTP toggling");
    }
    assert(munmap(cd_media, sizeof *cd_media) == 0);
    assert(shm_unlink(name) == 0);
}

int main(void)
{
    char name[80];
    snprintf(name, sizeof name, "/milan-aecp-snapshot-%ld", (long)getpid());
    struct aecp_far_config cfg = {.n_inputs = 2, .n_outputs = 2, .media_name = name};
    mbx_model_reset(&fab.model);
    aecp_far_init(&far_side, &fab, &dp, &cfg);
    poll();
    assert(!far_side.media_valid);
    assert(far_side.input[0].valid == 0);

    // A publisher may be preempted between shm_open and ftruncate.
    int fd = shm_open(name, O_CREAT | O_EXCL | O_RDWR, 0600);
    assert(fd >= 0);
    poll();
    assert(!far_side.media_valid);
    assert(ftruncate(fd, sizeof(struct milan_media) - 1) == 0);
    poll();
    assert(!far_side.media_valid);
    media = milan_media_create(name);
    assert(media != NULL);
    dp.n_sinks = 2;
    media->n_listeners = media->n_talkers = 1;
    media->listener[0].milan.valid = media->crf.milan.valid = MILAN_SI_VALID;
    media->talker[0].milan.valid = media->crf_tx.milan.valid = MILAN_SO_VALID;
    media->listener[0].milan.value[MILAN_SI_STREAM_INTERRUPTED] = 7;
    media->listener[0].milan.value[MILAN_SI_SEQ_NUM_MISMATCH] = 9;
    poll();
    assert(far_side.media_valid);
    assert(far_side.input[0].valid == MILAN_SI_VALID);
    assert(far_side.input[0].value[MILAN_SI_STREAM_INTERRUPTED] == 7);
    struct milan_media previous = far_side.media_copy;
    struct aecp_far_counters input[AECP_FAR_COUNTED], output[AECP_FAR_COUNTED];
    memcpy(input, far_side.input, sizeof input);
    memcpy(output, far_side.output, sizeof output);
    fab.model.ctr_pending[0] = fab.model.ctr_seen[0] = 0;

    // A real seqlock writer is descheduled after modifying part of its block.
    shmblk_begin(media);
    media->listener[0].milan.value[MILAN_SI_STREAM_INTERRUPTED] = 8;
    poll();
    assert(far_side.media_valid);
    assert(memcmp(&previous, &far_side.media_copy, sizeof previous) == 0);
    assert(memcmp(input, far_side.input, sizeof input) == 0);
    assert(memcmp(output, far_side.output, sizeof output) == 0);
    assert((fab.model.ctr_pending[0] | fab.model.ctr_seen[0]) == 0);

    // Completion must publish the genuine change and still notify controllers.
    shmblk_end(media);
    poll();
    assert(far_side.input[0].value[MILAN_SI_STREAM_INTERRUPTED] == 8);
    assert(far_side.input[0].value[MILAN_SI_SEQ_NUM_MISMATCH] == 9);
    assert((fab.model.ctr_pending[0] | fab.model.ctr_seen[0]) != 0);
    // Truncation after a successful read must not SIGBUS the control daemon.
    previous = far_side.media_copy;
    assert(ftruncate(fd, 0) == 0);
    poll();
    assert(memcmp(&previous, &far_side.media_copy, sizeof previous) == 0);
    assert(munmap(media, sizeof *media) == 0);
    assert(close(fd) == 0);
    assert(shm_unlink(name) == 0);

    // Reopen/replacement must validate size again, then recover to the new inode.
    fd = shm_open(name, O_CREAT | O_EXCL | O_RDWR, 0600);
    assert(fd >= 0);
    assert(ftruncate(fd, sizeof(struct milan_media) - 1) == 0);
    poll();
    assert(memcmp(&previous, &far_side.media_copy, sizeof previous) == 0);
    media = milan_media_create(name);
    assert(media != NULL);
    media->n_listeners = 1;
    media->listener[0].milan.valid = MILAN_SI_VALID;
    media->listener[0].milan.value[MILAN_SI_STREAM_INTERRUPTED] = 23;
    poll();
    assert(far_side.input[0].value[MILAN_SI_STREAM_INTERRUPTED] == 23);
    assert(munmap(media, sizeof *media) == 0);
    assert(close(fd) == 0);
    assert(shm_unlink(name) == 0);
    clock_domain();
    puts("test_aecp_snapshot: PASS (absent/short, busy writer, truncation, short replacement, recovery, "
         "CLOCK_DOMAIN locked on INTERNAL)");
    return 0;
}
