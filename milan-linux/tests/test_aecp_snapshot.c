// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
// A preempted media publisher must not erase the last complete counter sample.
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <unistd.h>

#include "aecp_far.h"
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
    puts("test_aecp_snapshot: PASS (absent/short, busy writer, truncation, short replacement, recovery)");
    return 0;
}
