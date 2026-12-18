// SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
// SPDX-License-Identifier: Apache-2.0
// GPTP_GM_CHANGED (Milan v1.2 Table 5.1, "Number of gPTP GM changes, since
// boot") through the real status reader: softfab's poll_gptp reads a
// flexptpd status block this test publishes and counts, and aecp_far_poll
// publishes the count and notifies it.
//
// flexptpd reports this clock as grandmaster while its port is down, not
// asCapable, or listening. Before the first grandmaster since boot, that is no
// grandmaster yet: boot leaves the counter at 0, whether a far clock or this
// board (its port MASTER) is the first. From then on every change flexptpd
// counts is counted: the grandmaster lost (link down, its gPTP stopped, Syncs
// lost) and back is two, each notified, also when both fall between two polls;
// this board as grandmaster across a link flap is none.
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

// one poll of the control plane: softfab reads the block and counts, aecp_far publishes
static void ctrl_poll(void)
{
    fab.gptp_next_ms = 0;
    softfab_pump(&fab, false);
    far_side.next_media_ms = 0;
    aecp_far_poll(&far_side);
}

// flexptpd writes a status without a poll: port up or not, asCapable or not,
// the grandmaster (0: none, which flexptpd reports as its own vector; a change
// counted, as its set_grandmaster does), and `announces` more Announces received
static void write_status(bool up, bool as_capable, uint8_t state, uint64_t gm, unsigned announces)
{
    struct gptp_status *s = &blk->status;
    blk->seq++;
    s->gm_changes += s->gm_identity != (gm == 0u ? OWN : gm);
    s->version = GPTP_SHM_LAYOUT;
    s->own_identity = OWN;
    s->link_up = up;
    s->as_capable = as_capable;
    s->port_state = state;
    s->gm_identity = gm == 0u ? OWN : gm;
    s->gm_present = 1;              // priority1 248 < 255: TRUE even as its own GM (802.1AS 10.3.12.1.4 g)
    s->gm_priority1 = gm == 0u || gm == OWN ? 248 : 246;
    s->announce_rx += announces;
    s->updates++;
    blk->seq++;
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
    write_status(false, false, GPTP_PORT_DISABLED, 0, 0);
}

// a flexptpd started on the block a killed one left: it clears it first
static void publisher_restart_in_place(void)
{
    memset(&blk->status, 0, sizeof blk->status);
    blk->seq = 0;
}

// flexptpd writes a status, and the control plane polls twice, as it does
// between two updates of a real flexptpd
static void publish(bool up, bool as_capable, uint8_t state, uint64_t gm, unsigned announces)
{
    write_status(up, as_capable, state, gm, announces);
    fab.link_up = up;               // the carrier, as rtnetlink gives it (softfab.c set_link)
    ctrl_poll();
    ctrl_poll();
}

static void expect(uint32_t changes, const char *what)
{
    bool ok = far_side.gm_changes == changes;
    printf("%s %-62s GPTP_GM_CHANGED %u (want %u)\n", ok ? "ok  " : "FAIL", what, far_side.gm_changes, changes);
    failures += !ok;
}

static void expect_links(uint32_t ups, uint32_t downs, const char *what)
{
    bool ok = far_side.link_ups == ups && far_side.link_downs == downs;
    printf("%s %-62s LINK_UP %u LINK_DOWN %u (want %u %u)\n", ok ? "ok  " : "FAIL", what, far_side.link_ups,
           far_side.link_downs, ups, downs);
    failures += !ok;
}

// the AVB_INTERFACE's COUNTERS_CHANGED, which makes AECP send its unsolicited
// GET_COUNTERS (Milan v1.2 5.4.5.2): raised since the last clear_notified
static void clear_notified(void)
{
    fab.model.ctr_pending[0] = fab.model.ctr_seen[0] = 0;
}

static void expect_notified(const char *what)
{
    bool ok = ((fab.model.ctr_pending[0] | fab.model.ctr_seen[0]) & (1ull << MBX_CTRCHG_AVB_INTERFACE_FIRST)) != 0u;
    printf("%s %-62s AVB_INTERFACE COUNTERS_CHANGED %s\n", ok ? "ok  " : "FAIL", what, ok ? "raised" : "not raised");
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

// milan-ctrld starts: its counters from 0
static void ctrld_start(void)
{
    static const struct aecp_far_config cfg = {.n_inputs = 2, .n_outputs = 2, .media_name = "/milan-gm-changed-none"};
    if (fab.gptp_open) {
        gptp_shm_close(&fab.gptp);
        close(fab.ep_fd);
    }
    memset(&fab, 0, sizeof fab);
    memset(&far_side, 0, sizeof far_side);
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
}

// the far clock is the first grandmaster since boot
static void test_far_first(void)
{
    // flexptpd not up yet when milan-ctrld starts
    ctrld_start();
    ctrl_poll();
    publisher_start();
    settle();
    boot_to(FAR_GM);
    expect(0, "boot: own clock while listening, then the far grandmaster");
    expect_links(1, 0, "boot: the link up once");

    // (a), (c): the link to the grandmaster lost and back (its cable pulled, it
    // rebooted, eth0 down and up): this clock is grandmaster while the port is
    // down or listening, as GET_AVB_INFO reports, then the far one again
    flap_to(FAR_GM);
    expect(2, "link lost and back: own clock, then the far grandmaster again");
    expect_links(2, 1, "link lost and back");

    flap_to(FAR_GM);
    flap_to(FAR_GM);
    expect(6, "two more link flaps, the far grandmaster again");
    expect_links(4, 3, "two more link flaps");

    // (a): the grandmaster's gPTP stopped and started again, the link staying
    // up: its Syncs stop first (sync receipt timeout, this clock takes over),
    // then asCapable is lost with its Pdelay responses; it comes back as before
    clear_notified();
    publish(true, true, GPTP_PORT_MASTER, 0, 0);
    expect(7, "the grandmaster's gPTP stopped: own clock");
    expect_notified("the grandmaster's gPTP stopped");
    publish(true, false, GPTP_PORT_DISABLED, 0, 0);
    publish(true, true, GPTP_PORT_LISTENING, 0, 0);
    expect(7, "... asCapable lost, then listening: still own clock");
    clear_notified();
    publish(true, true, GPTP_PORT_SLAVE, FAR_GM, 1);
    expect(8, "the grandmaster's gPTP back");
    expect_notified("the grandmaster's gPTP back");
    expect_links(4, 3, "the grandmaster's gPTP stopped and back, the link up");

    // asCapable lost alone (Pdelay responses lost), the link staying up
    publish(true, false, GPTP_PORT_DISABLED, 0, 0);
    publish(true, true, GPTP_PORT_LISTENING, 0, 0);
    publish(true, true, GPTP_PORT_SLAVE, FAR_GM, 1);
    expect(10, "asCapable lost and back, the far grandmaster again");

    // (b): Syncs lost while Announces still come, the same grandmaster again:
    // the sync receipt timeout leaves this clock grandmaster until the next Announce
    publish(true, true, GPTP_PORT_MASTER, 0, 0);
    publish(true, true, GPTP_PORT_MASTER, 0, 0);
    expect(11, "Syncs lost while Announces were received: own clock");
    publish(true, true, GPTP_PORT_SLAVE, FAR_GM, 1);
    expect(12, "the far grandmaster back");

    // this board's flexptpd restarted: its old block is left as it was, a new
    // one replaces it. The stale block changes nothing; the new one's port
    // listens as its own grandmaster, then finds the far one again
    publisher_start();
    usleep(STALE_WAIT_MS * 1000);
    ctrl_poll();                    // the old mapping expires
    assert(fab.stats.gptp_expiries == 1u);
    expect(12, "flexptpd's block gone stale: no change");
    settle();
    boot_to(FAR_GM);
    expect(14, "flexptpd restart: own clock while listening, then the far grandmaster");

    // flexptpd restarted on the same block, written in place (the last one was
    // killed): read once before its first write, then its counts from 0 again,
    // and (the worst case) the port up and asCapable at its first write
    publisher_restart_in_place();
    ctrl_poll();
    expect(14, "flexptpd restart on the same block, nothing written yet: no change");
    publish(true, true, GPTP_PORT_LISTENING, 0, 0);
    publish(true, true, GPTP_PORT_LISTENING, 0, 0);
    publish(true, true, GPTP_PORT_SLAVE, FAR_GM, 1);
    publish(true, true, GPTP_PORT_SLAVE, FAR_GM, 1);
    expect(16, "flexptpd restart on the same block: own clock, then the far grandmaster");

    // a better grandmaster takes over while up
    publish(true, true, GPTP_PORT_SLAVE, OTHER, 1);
    expect(17, "another grandmaster while up");

    // a different grandmaster after a flap
    flap_to(FAR_GM);
    expect(19, "link flap, then the far grandmaster instead of the other one");

    // this clock wins the BMCA against what it hears after a flap
    publish(false, false, GPTP_PORT_DISABLED, 0, 0);
    publish(true, true, GPTP_PORT_LISTENING, 0, 0);
    publish(true, true, GPTP_PORT_MASTER, 0, 1);    // an Announce heard, ours is better
    publish(true, true, GPTP_PORT_MASTER, 0, 1);
    expect(20, "link flap, then own clock chosen over Announces heard");

    // this board the grandmaster, its peer's link lost and back: this clock
    // throughout, no change; LINK_DOWN and LINK_UP one each
    uint32_t ups = far_side.link_ups, downs = far_side.link_downs;
    publish(false, false, GPTP_PORT_DISABLED, 0, 0);
    publish(false, false, GPTP_PORT_DISABLED, 0, 0);
    publish(true, false, GPTP_PORT_DISABLED, 0, 0);
    publish(true, true, GPTP_PORT_LISTENING, 0, 0);
    publish(true, true, GPTP_PORT_MASTER, 0, 0);
    expect(20, "this board grandmaster across a link flap: no change");
    expect_links(ups + 1u, downs + 1u, "this board grandmaster across a link flap");
}

// This board is the first grandmaster since boot: its port becomes MASTER, the
// far side announcing nothing
static void test_own_first(void)
{
    publisher_start();
    ctrld_start();
    settle();
    publish(false, false, GPTP_PORT_DISABLED, 0, 0);
    publish(true, true, GPTP_PORT_LISTENING, 0, 0);
    publish(true, true, GPTP_PORT_MASTER, 0, 0);
    expect(0, "boot: this board the first grandmaster");
    publish(false, false, GPTP_PORT_DISABLED, 0, 0);
    publish(true, true, GPTP_PORT_LISTENING, 0, 0);
    publish(true, true, GPTP_PORT_MASTER, 0, 0);
    expect(0, "this board grandmaster since boot, across a link flap");
    publisher_restart_in_place();
    blk->status.own_identity = OWN; // its first writes: no grandmaster selected yet, its count 0
    settle();
    publish(true, true, GPTP_PORT_LISTENING, 0, 0);
    publish(true, true, GPTP_PORT_MASTER, 0, 0);
    expect(0, "this board grandmaster since boot, across a flexptpd restart");
    clear_notified();
    publish(true, true, GPTP_PORT_SLAVE, FAR_GM, 1);
    expect(1, "a better grandmaster takes over from this board");
    expect_notified("a better grandmaster takes over from this board");
    publish(true, true, GPTP_PORT_MASTER, 0, 0);
    expect(2, "this board grandmaster again");

    ctrld_start();
    settle();
    expect(0, "milan-ctrld restart, this board grandmaster");
    publish(true, true, GPTP_PORT_SLAVE, FAR_GM, 1);
    expect(1, "a better grandmaster takes over after that restart");
}

// Changes between two polls: the grandmaster read is the same, or one change
// away, and flexptpd's count tells how many there were
static void test_between_polls(void)
{
    // at boot: the far grandmaster found, lost and found again in one poll
    publisher_start();
    ctrld_start();
    settle();
    publish(true, true, GPTP_PORT_LISTENING, 0, 0);
    write_status(true, true, GPTP_PORT_SLAVE, FAR_GM, 1);
    write_status(true, true, GPTP_PORT_MASTER, 0, 0);
    publish(true, true, GPTP_PORT_SLAVE, FAR_GM, 1);
    expect(2, "boot: the first grandmaster lost and back between two polls");

    clear_notified();
    write_status(true, true, GPTP_PORT_MASTER, 0, 0);
    publish(true, true, GPTP_PORT_SLAVE, FAR_GM, 1);
    expect(4, "the grandmaster lost and back between two polls");
    expect_notified("the grandmaster lost and back between two polls");
    write_status(true, true, GPTP_PORT_MASTER, 0, 0);
    write_status(true, true, GPTP_PORT_SLAVE, OTHER, 1);
    publish(true, true, GPTP_PORT_SLAVE, FAR_GM, 1);
    expect(7, "lost, another one, back, between two polls");

    // flexptpd's count wraps: milan-ctrld started late, at any count
    blk->status.gm_changes = UINT32_MAX;
    ctrld_start();
    settle();
    expect(0, "milan-ctrld starts on a grandmaster already chosen");
    write_status(true, true, GPTP_PORT_MASTER, 0, 0);
    publish(true, true, GPTP_PORT_SLAVE, FAR_GM, 1);
    assert(blk->status.gm_changes == 1u);
    expect(2, "two changes between two polls, flexptpd's count wrapping");
    publish(true, true, GPTP_PORT_SLAVE, OTHER, 1);
    expect(3, "one more change after the wrap");
}

// flexptpd as its own grandmaster with its port MASTER, or slave to the far one
static void own_master(void)
{
    write_status(true, true, GPTP_PORT_MASTER, 0, 0);
}

static void far_slave(void)
{
    write_status(true, true, GPTP_PORT_SLAVE, FAR_GM, 1);
}

// The first read of a block, before it is seen to move: what it shows is kept
// and counted from at the next read that shows it live
static void test_first_reads(void)
{
    // milan-ctrld restarted while flexptpd runs: one read, then a change before the next
    publisher_start();
    own_master();
    ctrld_start();
    ctrl_poll();
    far_slave();
    ctrl_poll();
    ctrl_poll();
    expect(1, "milan-ctrld restart on this board MASTER, taken over before the next poll");
    publisher_start();
    far_slave();
    ctrld_start();
    ctrl_poll();
    own_master();
    ctrl_poll();
    ctrl_poll();
    expect(1, "milan-ctrld restart on the far grandmaster, lost before the next poll");

    // a new flexptpd's block replaces the old one, the far grandmaster known
    publisher_start();
    far_slave();
    ctrld_start();
    settle();
    publisher_start();
    usleep(STALE_WAIT_MS * 1000);
    ctrl_poll();                    // the old mapping expires
    ctrl_poll();                    // the new block, read once: this clock standing in
    far_slave();
    ctrl_poll();
    ctrl_poll();
    expect(2, "a new flexptpd's block: this clock, then the far grandmaster");
    for (int k = 0; k < 4; ++k) {
        settle();                   // the old flexptpd runs on: its updates beyond a new one's
    }
    publisher_start();
    far_slave();
    usleep(STALE_WAIT_MS * 1000);
    ctrl_poll();
    settle();
    expect(4, "a new flexptpd's block already on the far grandmaster when read");
    for (int k = 0; k < 4; ++k) {
        settle();
    }
    publisher_start();              // one selection only, the far grandmaster: the same as before
    blk->status.gm_identity = FAR_GM;
    usleep(STALE_WAIT_MS * 1000);
    ctrl_poll();
    settle();
    expect(4, "a new flexptpd's block whose one selection is the same grandmaster: no change");

    // flexptpd's count wraps to exactly 0
    publisher_start();
    far_slave();
    blk->status.gm_changes = UINT32_MAX;
    ctrld_start();
    settle();
    own_master();
    ctrl_poll();
    ctrl_poll();
    assert(blk->status.gm_changes == 0u);
    expect(1, "flexptpd's count wraps to 0: one change");
    far_slave();
    own_master();
    ctrl_poll();
    ctrl_poll();
    expect(3, "then two changes between two polls, from 0");

    // the stated limit: this board MASTER for less than a poll at boot, then a
    // better grandmaster, reads as an ordinary boot beside that one
    publisher_start();
    ctrld_start();
    settle();
    publish(true, true, GPTP_PORT_LISTENING, 0, 0);
    own_master();
    far_slave();
    ctrl_poll();
    ctrl_poll();
    expect(0, "limit: MASTER then taken over inside one poll at boot, not seen");
}

int main(void)
{
    snprintf(shm_name, sizeof shm_name, "/milan-gm-changed-%ld", (long)getpid());
    test_far_first();
    test_own_first();
    test_between_polls();
    test_first_reads();
    munmap(blk, sizeof *blk);
    shm_unlink(shm_name);
    if (failures != 0) {
        printf("test_gm_changed: %d FAILED\n", failures);
        return 1;
    }
    printf("test_gm_changed: all passed\n");
    return 0;
}
