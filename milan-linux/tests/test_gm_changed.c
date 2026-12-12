// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
// GPTP_GM_CHANGED (Milan v1.2 Table 5.1, "Number of gPTP GM changes, since
// boot") through the real status reader: softfab's poll_gptp reads a
// flexptpd status block this test publishes, and aecp_far_poll counts.
//
// flexptpd reports this clock as grandmaster while its port is down, not
// asCapable, or listening before any Announce arrived. That is no grandmaster
// change: boot, a link flap and a flexptpd restart, with the same foreign
// grandmaster each time, leave the counter at 0. A grandmaster lost while
// Announces were being received, and a different grandmaster, still count.
#include <assert.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <sys/epoll.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

#include "aecp_far.h"
#include "gptp_shm.h"
#include "mbx_contract.h"
#include "shmblk.h"

enum { STALE_WAIT_MS = 2300 };  // past softfab.c's GPTP_STALE_MS (2000)

static const uint64_t OWN = 0x6c191efffef6dd01ull;
static const uint64_t FAR_GM = 0x0011223344556677ull;
static const uint64_t OTHER = 0x8899aabbccddeeffull;

static struct softfab fab;
static struct milan_dp dp;
static struct aecp_far far_side;
static char shm_name[80];
static struct gptp_shm_block *blk;
static int failures;

static uint64_t mono_ms(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000u + (uint64_t)ts.tv_nsec / 1000000u;
}

// a new block under the name, as a (re)started flexptpd makes: its counters from 0
static void publisher_start(void)
{
    if (blk != NULL) {
        munmap(blk, sizeof *blk);
        shm_unlink(shm_name);
    }
    int fd = shm_open(shm_name, O_CREAT | O_EXCL | O_RDWR, 0600);
    assert(fd >= 0);
    assert(ftruncate(fd, sizeof *blk) == 0);
    blk = mmap(NULL, sizeof *blk, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    assert(blk != MAP_FAILED);
    close(fd);
    memset(blk, 0, sizeof *blk);
    memcpy(blk->magic, GPTP_SHM_MAGIC, sizeof GPTP_SHM_MAGIC);
    blk->layout = GPTP_SHM_LAYOUT;
    blk->size = sizeof(struct gptp_status);
    blk->status.version = GPTP_SHM_LAYOUT;
    blk->status.own_identity = OWN;
}

// one poll of the control plane: softfab reads the block, aecp_far counts
static void ctrl_poll(void)
{
    fab.gptp_next_ms = 0;
    softfab_pump(&fab, false);
    far_side.next_media_ms = 0;
    aecp_far_poll(&far_side);
}

// flexptpd publishes a status: port up or not, asCapable or not, the
// grandmaster (0: none, which flexptpd reports as its own vector), and
// `announces` more Announces received. The control plane polls twice, as
// it does between two updates of a real flexptpd.
static void publish(bool up, bool as_capable, uint8_t state, uint64_t gm, unsigned announces)
{
    struct gptp_status *s = &blk->status;
    blk->seq++;
    s->link_up = up;
    s->as_capable = as_capable;
    s->port_state = state;
    s->gm_identity = gm == 0u ? OWN : gm;
    s->gm_present = 1;              // priority1 248 < 255: TRUE even as its own GM (802.1AS 10.3.12.1.4 g)
    s->gm_priority1 = gm == 0u || gm == OWN ? 248 : 246;
    s->announce_rx += announces;
    s->updates++;
    blk->seq++;
    ctrl_poll();
    ctrl_poll();
}

static void expect(uint32_t changes, const char *what)
{
    bool ok = far_side.gm_changes == changes;
    printf("%s %-62s GPTP_GM_CHANGED %u (want %u)\n", ok ? "ok  " : "FAIL", what, far_side.gm_changes, changes);
    failures += !ok;
}

// the first moved read after (re)mapping a block: a baseline read, then one update
static void settle(void)
{
    blk->status.updates++;
    ctrl_poll();
    blk->status.updates++;
    ctrl_poll();
}

// boot: flexptpd starts disabled, the link comes up, the port listens as its
// own grandmaster, then the far grandmaster's Announces arrive and it becomes slave
static void boot_to(uint64_t gm)
{
    publish(false, false, GPTP_PORT_DISABLED, 0, 0);
    publish(true, false, GPTP_PORT_DISABLED, 0, 0);
    publish(true, true, GPTP_PORT_LISTENING, 0, 0);
    publish(true, true, GPTP_PORT_LISTENING, 0, 0);
    publish(true, true, GPTP_PORT_SLAVE, gm, 1);
    for (int k = 0; k < 4; ++k) {
        publish(true, true, GPTP_PORT_SLAVE, gm, 1);
    }
}

static void flap_to(uint64_t gm)
{
    publish(false, false, GPTP_PORT_DISABLED, 0, 0);
    publish(false, false, GPTP_PORT_DISABLED, 0, 0);
    publish(true, false, GPTP_PORT_DISABLED, 0, 0);
    publish(true, true, GPTP_PORT_LISTENING, 0, 0);
    publish(true, true, GPTP_PORT_MASTER, 0, 0);    // announce receipt timeout before the first Announce
    publish(true, true, GPTP_PORT_SLAVE, gm, 1);
    publish(true, true, GPTP_PORT_SLAVE, gm, 1);
}

int main(void)
{
    snprintf(shm_name, sizeof shm_name, "/milan-gm-changed-%ld", (long)getpid());
    struct aecp_far_config cfg = {.n_inputs = 2, .n_outputs = 2, .media_name = "/milan-gm-changed-none"};
    mbx_model_reset(&fab.model);
    fab.model.evt_paused = true;
    fab.pkt_fd = fab.mrp_fd = fab.nl_fd = -1;
    fab.ep_fd = epoll_create1(EPOLL_CLOEXEC);
    assert(fab.ep_fd >= 0);
    fab.t0_ms = mono_ms();
    fab.cfg.gptp_poll_ms = 0;
    assert(gptp_shm_open(&fab.gptp, shm_name) == 0);
    fab.gptp_open = true;
    aecp_far_init(&far_side, &fab, &dp, &cfg);

    // flexptpd not up yet when milan-ctrld starts
    ctrl_poll();
    publisher_start();
    settle();
    boot_to(FAR_GM);
    expect(0, "boot: own clock while listening, then the far grandmaster");

    flap_to(FAR_GM);
    expect(0, "link flap: own clock while down/listening, the far grandmaster again");

    flap_to(FAR_GM);
    flap_to(FAR_GM);
    expect(0, "two more link flaps, the far grandmaster again");

    // asCapable lost alone (pdelay responses lost), the link staying up
    publish(true, false, GPTP_PORT_DISABLED, 0, 0);
    publish(true, true, GPTP_PORT_LISTENING, 0, 0);
    publish(true, true, GPTP_PORT_SLAVE, FAR_GM, 1);
    expect(0, "asCapable lost and back, the far grandmaster again");

    // flexptpd restarted: its old block is left as it was, a new one replaces it
    publisher_start();
    usleep(STALE_WAIT_MS * 1000);
    ctrl_poll();                    // the old mapping expires
    assert(fab.stats.gptp_expiries == 1u);
    settle();
    boot_to(FAR_GM);
    expect(0, "flexptpd restart: own clock while listening, then the far grandmaster");

    // flexptpd restarted on the same block, written in place: its counts from
    // 0 again, and (the worst case) the port up and asCapable at its first write
    blk->status.announce_rx = 0;
    blk->status.updates = 0;
    publish(true, true, GPTP_PORT_LISTENING, 0, 0);
    publish(true, true, GPTP_PORT_LISTENING, 0, 0);
    publish(true, true, GPTP_PORT_SLAVE, FAR_GM, 1);
    publish(true, true, GPTP_PORT_SLAVE, FAR_GM, 1);
    expect(0, "flexptpd restart on the same block: own clock, then the far grandmaster");

    // the far grandmaster stops announcing while the link and asCapable stay: the
    // announce receipt timeout leaves this clock grandmaster. A real loss.
    publish(true, true, GPTP_PORT_MASTER, 0, 0);
    publish(true, true, GPTP_PORT_MASTER, 0, 0);
    expect(1, "the far grandmaster lost while Announces were received: own clock");
    publish(true, true, GPTP_PORT_SLAVE, FAR_GM, 1);
    expect(2, "the far grandmaster back");

    // a better grandmaster takes over while up
    publish(true, true, GPTP_PORT_SLAVE, OTHER, 1);
    expect(3, "another grandmaster while up");

    // a different grandmaster after a flap
    flap_to(FAR_GM);
    expect(4, "link flap, then the far grandmaster instead of the other one");

    // this clock wins the BMCA against what it hears: its own grandmaster
    // after Announces is a grandmaster, and the far grandmaster after it a change
    flap_to(FAR_GM);
    expect(4, "link flap, the far grandmaster again");
    publish(false, false, GPTP_PORT_DISABLED, 0, 0);
    publish(true, true, GPTP_PORT_LISTENING, 0, 0);
    publish(true, true, GPTP_PORT_MASTER, 0, 1);    // an Announce heard, ours is better
    publish(true, true, GPTP_PORT_MASTER, 0, 1);
    expect(5, "link flap, then own clock chosen over Announces heard");

    munmap(blk, sizeof *blk);
    shm_unlink(shm_name);
    if (failures != 0) {
        printf("test_gm_changed: %d FAILED\n", failures);
        return 1;
    }
    printf("test_gm_changed: all passed\n");
    return 0;
}
