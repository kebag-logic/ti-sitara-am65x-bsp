#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The CPSW driver's DMA channel lifecycle, compiled from the kernel tree.

The driver's own functions, extracted from the supplied kernel tree and
compiled unchanged: am65_cpsw_nuss_{init,remove,free}_{tx,rx}_chns, the TX
NAPI setup, the RX flow teardown (ethcap 0032), am65_cpsw_nuss_update_tx_rx_chns,
the channels-ready test ndo_open makes, ethtool's set_channels and
set_priv_flags, and the bins/levels part of ethtool -S. Around them, a
K3 UDMA glue, descriptor pool, IRQ and NAPI layer that accounts for every
handle: a channel released twice, a pool destroyed twice, an IRQ freed that
was not requested, a NAPI added twice or deleted with no device (the kernel
takes netdev_lock(napi->dev) first, so that is an oops) stops the case, and
every live resource is counted.

Each case starts from the strict layout as the ethcap device tree sets it
at probe (4 TX channels in bins 3 2 1 0 on bus levels 4 3 2 0, the RX
channel on level 1, 8 RX flows), then makes a runtime change with one
failure injected at one allocation stage:

  TX: the channel request (a TISCI NACK of TX_CH_CFG), the descriptor pool,
      the channel's IRQ number, request_irq; for each of channels 0-3
  RX: the channel request (a TISCI NACK of RX_CH_CFG), the descriptor pool;
      the flow init, the flow's IRQ number, request_irq; for each flow 0-7

once (one-shot: the change fails, the restore succeeds) or every time
(persistent: the restore fails too). The changes are a private flag
(dma-bus-levels off) and a channel count (ethtool -L tx 3).

  one-shot:   the change returns the error, the flags and counts are the
              old ones, every channel, pool, IRQ and NAPI is live exactly
              once, the firmware holds the old bins and levels again, and
              ethtool -S shows them sent
  persistent: the change returns the error, nothing is left (no channel,
              pool, IRQ or NAPI), ndo_open's test refuses the interface,
              ethtool -S shows nothing sent and ethtool -l no channel;
              then, with the fault gone, through the ethtool core's own
              rule (net/ethtool/channels.c: the driver is called only for
              counts that differ from what get_channels shows, and never
              with RX or TX at 0): a retry of the RX or the TX count alone
              is refused, not reported done; ethtool -L tx 4 rx 8, what
              avb-shaper.sh runs, rebuilds the old layout whole (ethcap
              0035; before it, the core took the old counts as nothing to
              do and returned success with no channel); and after the same
              failure again, the same private flags asked again (the ioctl
              path calls the driver) rebuild it too

Every case runs in a child process, so a fault in one names that case.
usage: test-cpsw-lifecycle.py KERNEL-TREE [--expect-fail]
--expect-fail: the tree is one without ethcap 0032 or 0035; pass when the
harness finds the faults (a mutation control), fail when it does not.
"""
from pathlib import Path
import re
import subprocess
import sys
import tempfile

kernel = Path(sys.argv[1])
expect_fail = '--expect-fail' in sys.argv[2:]
nuss = (kernel / 'drivers/net/ethernet/ti/am65-cpsw-nuss.c').read_text()
ethtool = (kernel / 'drivers/net/ethernet/ti/am65-cpsw-ethtool.c').read_text()
header = (kernel / 'drivers/net/ethernet/ti/am65-cpsw-nuss.h').read_text()


def fail(why):
    print(f'FAIL {why}')
    sys.exit(1)


def function(source, signature, required=True):
    """The whole function whose definition starts with `signature`."""
    m = re.search(r'^' + re.escape(signature) + r'\(', source, re.M)
    if not m:
        if required:
            fail(f'no {signature}() in the kernel tree')
        return None
    start = source.index('{', m.end())
    depth, end = 1, start + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[m.start():end]


def define(source, name):
    for l in source.splitlines():
        if re.match(r'#define\s+' + name + r'[\s(]', l):
            return l
    fail(f'no #define {name}')


funcs = [function(nuss, s) for s in (
    'u8 am65_cpsw_tx_bus_level', 'bool am65_cpsw_dma_bus_levels_ok',
    'static void am65_cpsw_nuss_free_tx_chns', 'static void am65_cpsw_nuss_remove_tx_chns',
    'static int am65_cpsw_nuss_ndev_add_tx_napi', 'static int am65_cpsw_nuss_init_tx_chns',
    'static void am65_cpsw_nuss_free_rx_chns')]
del_flow = function(nuss, 'static void am65_cpsw_nuss_del_rx_flow', required=not expect_fail)
if del_flow:
    funcs.append(del_flow)
funcs += [function(nuss, s) for s in (
    'static void am65_cpsw_nuss_remove_rx_chns', 'static int am65_cpsw_nuss_init_rx_chns',
    'int am65_cpsw_nuss_update_tx_rx_chns')]
ready = (function(nuss, 'bool am65_cpsw_nuss_chns_ready', required=False) or
         function(nuss, 'static bool am65_cpsw_nuss_chns_ready', required=not expect_fail))
if not ready:  # before 0032: what ndo_open would have needed, for the accounting
    ready = '''static bool am65_cpsw_nuss_chns_ready(struct am65_cpsw_common *common)
{ for (int i = 0; i < common->tx_ch_num; i++) if (!common->tx_chns[i].tx_chn) return false;
  return common->rx_chns.rx_chn; }'''
funcs.append(ready)
funcs += [function(ethtool, s) for s in ('static void am65_cpsw_get_channels', 'static int am65_cpsw_set_channels',
                                         'static int am65_cpsw_set_ethtool_priv_flags')]
# the ethtool core's set_channels, which the harness's user_set() follows: the
# driver's get_channels first, then the requested counts; no change, no call
# (success); RX or TX at 0, refused; only then the driver's set_channels
core = kernel / 'net/ethtool/channels.c'
if not core.exists():
    fail(f'no {core}: the ethtool core\'s set_channels rules are read from the kernel tree')
core = function(core.read_text(), 'ethnl_set_channels')
for rule in ('dev->ethtool_ops->get_channels(dev, &channels);', 'if (!mod)\n\t\treturn 0;',
             'if (!channels.combined_count && !channels.rx_count)', 'else if (!channels.combined_count && !channels.tx_count)',
             'ret = dev->ethtool_ops->set_channels(dev, &channels);'):
    if rule not in core:
        fail(f'net/ethtool/channels.c ethnl_set_channels() has no "{rule}": the harness\'s user_set() no longer follows it')
stats = function(ethtool, 'static void am65_cpsw_get_ethtool_stats')
stats = stats[stats.index('\tsent = 1;'):stats.rindex('}')]
defines = '\n'.join([define(header, n) for n in ('AM65_CPSW_MAX_QUEUES', 'AM65_CPSW_TX_SCHED_BINS',
                                                  'AM65_CPSW_DMA_BUS_LEVELS')] +
                    [l for l in ethtool.splitlines() if re.match(r'#define\s+AM65_CPSW_PRIV_', l)])

code = r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>
typedef uint32_t u32; typedef uint64_t u64; typedef uint8_t u8; typedef int8_t s8; typedef int spinlock_t;
#define BIT(n) (1U << (n))
#define ALIGN(x, a) (((x) + (a) - 1) / (a) * (a))
#define MAX_SKB_FRAGS 17
#define AM65_CPSW_MAX_TX_DESC 500
#define AM65_CPSW_MAX_RX_DESC 500
#define AM65_CPSW_NAV_PS_DATA_SIZE 16
#define AM65_CPSW_NAV_SW_DATA_SIZE 16
#define ERR_PTR(e) ((void *)(intptr_t)(e))
#define PTR_ERR(p) ((int)(intptr_t)(p))
#define IS_ERR(p) ((uintptr_t)(p) >= (uintptr_t)-4095)
#define IS_ERR_OR_NULL(p) (!(p) || IS_ERR(p))
#define max_t(t, a, b) ((t)(a) > (t)(b) ? (t)(a) : (t)(b))
#define BUILD_BUG_ON(x) ((void)0)
#define WARN_ON(x) ((void)(x))
#define spin_lock_init(l) ((void)(l))
static int __fls(unsigned long x) { return 63 - __builtin_clzl(x); }
static int logs;
#define dev_name(d) "8000000.ethernet"
#define dev_err(dev, ...) ((void)logs++)
#define dev_info(dev, ...) ((void)0)
#define dev_err_probe(dev, err, ...) ((void)logs++, (err))
#define netdev_err(nd, ...) ((void)logs++)
@@DEFINES@@
/* fault injection: one stage, one channel or flow, once or every time */
enum { NONE, TX_REQ, TX_POOL, TX_IRQ, TX_REQIRQ, RX_REQ, RX_POOL, RX_FLOW, RX_IRQ, RX_REQIRQ, NSTAGES };
static const char *stage_name[] = { "none", "TX channel request (TISCI NACK)", "TX descriptor pool", "TX IRQ number",
    "TX request_irq", "RX channel request (TISCI NACK)", "RX descriptor pool", "RX flow init", "RX flow IRQ number",
    "RX flow request_irq" };
static int f_stage, f_index, f_persistent, f_fired;
static bool fault(int stage, int index) {
    if (stage != f_stage || index != f_index || (f_fired && !f_persistent)) return false;
    f_fired++;
    return true;
}
static void die(const char *why) { printf("    fault: %s\n", why); fflush(stdout); _exit(3); }
#define CHECK(c, why) do { if (!(c)) die(why); } while (0)
/* the accounting */
static int live_tx, live_rx, live_pools, live_irqs, live_napis;
static u8 tst_sched[64], tpri[64], rpri[64];   /* the firmware's TCHAN_TST_SCHED, TCHAN_TPRI_CTRL, RCHAN_RPRI_CTRL */
struct device { int unused; };
struct net_device { int unused; };
struct hrtimer { int unused; };
#define NAPI_LISTED 1UL
struct napi_struct { struct net_device *dev; unsigned long state; };
static void netif_napi_add_(struct net_device *dev, struct napi_struct *napi) {
    CHECK(dev, "netif_napi_add without a device");
    CHECK(!(napi->state & NAPI_LISTED), "a NAPI added twice");
    napi->dev = dev; napi->state |= NAPI_LISTED; live_napis++;
}
#define netif_napi_add(dev, napi, poll) netif_napi_add_((dev), (napi))
static void netif_napi_del(struct napi_struct *napi) {
    /* __netif_napi_del: netdev_lock(napi->dev), then the LISTED test */
    CHECK(napi->dev, "netif_napi_del on a NAPI with no device: netdev_lock(NULL), a kernel oops");
    if (!(napi->state & NAPI_LISTED)) return;
    napi->state &= ~NAPI_LISTED; live_napis--;
}
#define hrtimer_setup(...) ((void)0)
static void *irq_owner[512];
static int devm_request_irq_(int irq, void *data) {
    if (irq >= 100 && irq < 108 && fault(TX_REQIRQ, irq - 100)) return -EBUSY;
    if (irq >= 200 && irq < 208 && fault(RX_REQIRQ, irq - 200)) return -EBUSY;
    CHECK(irq > 0 && irq < 512 && !irq_owner[irq], "request_irq of an IRQ already requested");
    irq_owner[irq] = data; live_irqs++;
    return 0;
}
#define devm_request_irq(dev, irq, handler, flags, name, data) devm_request_irq_((irq), (data))
static void devm_free_irq(struct device *dev, int irq, void *data) {
    (void)dev;
    CHECK(irq > 0 && irq < 512 && irq_owner[irq] == data, "devm_free_irq of an IRQ not requested (freed twice)");
    irq_owner[irq] = 0; live_irqs--;
}
struct k3_cppi_desc_pool { int live; };
static struct k3_cppi_desc_pool pools[64]; static int npools;
static struct k3_cppi_desc_pool *k3_cppi_desc_pool_create_name(struct device *d, u32 n, u32 size, const char *name) {
    (void)d; (void)n; (void)size;
    if (!strcmp(name, "rx") ? fault(RX_POOL, 0) : fault(TX_POOL, name[2] - '0')) return ERR_PTR(-ENOMEM);
    CHECK(npools < 64, "pool table full");
    pools[npools].live = 1; live_pools++;
    return &pools[npools++];
}
static void k3_cppi_desc_pool_destroy(struct k3_cppi_desc_pool *p) {
    CHECK(p >= pools && p < pools + 64 && p->live, "a descriptor pool destroyed twice");
    p->live = 0; live_pools--;
}
static u32 k3_cppi_desc_pool_desc_size(struct k3_cppi_desc_pool *p) { (void)p; return 128; }
#define cppi5_hdesc_calc_size(a, b, c) 128
struct am65_cpsw_swdata { int unused; };
#define K3_RINGACC_RING_ELSIZE_8 3
#define K3_RINGACC_RING_MODE_RING 0
#define K3_RINGACC_RING_SHARED 1
#define K3_RINGACC_RING_ID_ANY (-1)
#define K3_UDMA_GLUE_SRC_TAG_LO_USE_REMOTE_SRC_TAG 4
struct k3_ring_cfg { u32 size; int elm_size, mode; u32 flags; };
struct k3_udma_glue_tx_channel_cfg { struct k3_ring_cfg tx_cfg, txcq_cfg; u32 swdata_size;
    bool tx_sched_valid; u8 tx_sched_priority; bool tx_prio_valid; u8 tx_priority; };
struct k3_udma_glue_rx_channel_cfg { u32 swdata_size; int flow_id_base, flow_id_num; bool rx_prio_valid; u8 rx_priority; };
struct k3_udma_glue_rx_flow_cfg { struct k3_ring_cfg rx_cfg, rxfdq_cfg; int ring_rxq_id, ring_rxfdq0_id, src_tag_lo_sel; };
/* the glue: a refused configuration is released inside the request (k3-udma-glue.c) */
struct k3_udma_glue_tx_channel { int live, id; };
static struct k3_udma_glue_tx_channel tx_handles[64]; static int ntx;
static struct device dma_dev;
static struct k3_udma_glue_tx_channel *k3_udma_glue_request_tx_chn(struct device *d, const char *name,
                                                                   struct k3_udma_glue_tx_channel_cfg *cfg) {
    int id = name[2] - '0';
    (void)d;
    CHECK(!strncmp(name, "tx", 2) && id >= 0 && id < 8, "a TX channel name not txN");
    if (fault(TX_REQ, id)) return ERR_PTR(-ENODEV);   /* ti_sci: the NACK */
    if (cfg->tx_sched_valid) { CHECK(cfg->tx_sched_priority <= 3, "bin out of range"); tst_sched[19 + id] = cfg->tx_sched_priority; }
    if (cfg->tx_prio_valid) { CHECK(cfg->tx_priority <= 7, "level out of range"); tpri[19 + id] = cfg->tx_priority; }
    CHECK(ntx < 64, "TX handle table full");
    tx_handles[ntx].live = 1; tx_handles[ntx].id = id; live_tx++;
    return &tx_handles[ntx++];
}
static void k3_udma_glue_release_tx_chn(struct k3_udma_glue_tx_channel *h) {
    CHECK(h >= tx_handles && h < tx_handles + 64 && h->live, "a TX channel released twice");
    h->live = 0; live_tx--;
}
static struct device *k3_udma_glue_tx_get_dma_device(struct k3_udma_glue_tx_channel *h) { (void)h; return &dma_dev; }
static int k3_udma_glue_tx_get_irq(struct k3_udma_glue_tx_channel *h) {
    CHECK(h->live, "the IRQ of a released TX channel");
    return fault(TX_IRQ, h->id) ? -ENXIO : 100 + h->id;
}
struct k3_udma_glue_rx_channel { int live; };
static struct k3_udma_glue_rx_channel rx_handles[64]; static int nrx;
static struct k3_udma_glue_rx_channel *k3_udma_glue_request_rx_chn(struct device *d, const char *name,
                                                                   struct k3_udma_glue_rx_channel_cfg *cfg) {
    (void)d; (void)name;
    CHECK(cfg->flow_id_num > 0 && cfg->flow_id_num <= 8, "flow count out of range");
    if (fault(RX_REQ, 0)) return ERR_PTR(-ENODEV);
    if (cfg->rx_prio_valid) { CHECK(cfg->rx_priority <= 7, "level out of range"); rpri[16] = cfg->rx_priority; }
    CHECK(nrx < 64, "RX handle table full");
    rx_handles[nrx].live = 1; live_rx++;
    return &rx_handles[nrx++];
}
static void k3_udma_glue_release_rx_chn(struct k3_udma_glue_rx_channel *h) {
    CHECK(h >= rx_handles && h < rx_handles + 64 && h->live, "the RX channel released twice");
    h->live = 0; live_rx--;
}
static struct device *k3_udma_glue_rx_get_dma_device(struct k3_udma_glue_rx_channel *h) { (void)h; return &dma_dev; }
static u32 k3_udma_glue_rx_get_flow_id_base(struct k3_udma_glue_rx_channel *h) { (void)h; return 16; }
static int k3_udma_glue_rx_flow_init(struct k3_udma_glue_rx_channel *h, u32 i, struct k3_udma_glue_rx_flow_cfg *c) {
    (void)c; CHECK(h->live, "a flow of a released RX channel");
    return fault(RX_FLOW, i) ? -ENOMEM : 0;
}
static u32 k3_udma_glue_rx_flow_get_fdq_id(struct k3_udma_glue_rx_channel *h, u32 i) { (void)h; (void)i; return 5; }
static int k3_udma_glue_rx_get_irq(struct k3_udma_glue_rx_channel *h, u32 i) {
    CHECK(h->live, "the IRQ of a released RX channel");
    return fault(RX_IRQ, i) ? -ENXIO : 200 + (int)i;
}
static void cpsw_ale_classifier_setup_default(void *ale, int n) { (void)ale; (void)n; }
/* the driver's structures, the fields these functions use */
struct am65_cpsw_common;
struct am65_cpsw_tx_chn { struct device *dma_dev; struct napi_struct napi_tx; struct am65_cpsw_common *common;
    struct k3_cppi_desc_pool *desc_pool; struct k3_udma_glue_tx_channel *tx_chn; spinlock_t lock;
    struct hrtimer tx_hrtimer; int irq; u32 id; u32 descs_num; unsigned char dsize_log2; char tx_chn_name[128];
    s8 sched_bin; s8 bus_level; };
struct am65_cpsw_rx_flow { u32 id; struct napi_struct napi_rx; struct am65_cpsw_common *common; int irq;
    struct hrtimer rx_hrtimer; void *page_pool; char name[32]; };
struct am65_cpsw_rx_chn { struct device *dev; struct device *dma_dev; struct k3_cppi_desc_pool *desc_pool;
    struct k3_udma_glue_rx_channel *rx_chn; u32 descs_num; unsigned char dsize_log2;
    struct am65_cpsw_rx_flow flows[AM65_CPSW_MAX_QUEUES]; s8 bus_level; };
struct am65_cpsw_pdata { int fdqring_mode; };
struct am65_cpsw_common { struct device *dev; struct net_device *dma_ndev; void *ale; struct am65_cpsw_pdata pdata;
    int tx_ch_num; u32 tx_ch_rate_msk; int rx_ch_num_flows; u32 rx_flow_id_base; int usage_count; bool est_enabled;
    struct am65_cpsw_tx_chn tx_chns[AM65_CPSW_MAX_QUEUES]; struct am65_cpsw_rx_chn rx_chns;
    bool pf_p0_rx_ptype_rrobin, pf_tx_dma_strict_bins, pf_dma_bus_levels, pf_tx_dma_bins_reset;
    bool tx_sched_bins_set, dma_bus_levels_set; u8 rx_dma_bus_level; };
struct ethtool_channels { u32 max_rx, max_tx, max_other, max_combined, rx_count, tx_count, other_count, combined_count; };
static struct am65_cpsw_common the_common; static struct device the_dev; static struct net_device the_ndev;
#define am65_ndev_to_common(n) ((void)(n), &the_common)
static bool am65_cpsw_q8_layout(void) { return true; }
static bool am65_cpsw_any_mqprio(struct am65_cpsw_common *c) { (void)c; return false; }
/* ethcap 0036: no port has an mqprio here, so every TX count fits; the
 * refusal below an mqprio's classes is test-cpsw-strict.py's */
static bool am65_cpsw_mqprio_fits(struct am65_cpsw_common *c, int n) { (void)c; (void)n; return true; }
#define am65_cpsw_nuss_tx_timer_callback 0
#define am65_cpsw_nuss_rx_timer_callback 0
@@FUNCS@@
static void sent_stats(struct am65_cpsw_common *common, u64 *data) { u32 i; u64 sent;
@@STATS@@
}
#define S AM65_CPSW_PRIV_TX_DMA_STRICT_BINS
#define L AM65_CPSW_PRIV_DMA_BUS_LEVELS
/* the state a case compares: what is live and what the firmware and ethtool -S hold */
struct snap { int tx_ch_num, rx_flows, live_tx, live_rx, live_pools, live_irqs, live_napis; bool strict, levels;
    u8 tst[4], tpri[4], rpri; u64 stats[16]; };
static struct snap take(void) {
    struct am65_cpsw_common *c = &the_common; struct snap s; memset(&s, 0, sizeof(s));
    s.tx_ch_num = c->tx_ch_num; s.rx_flows = c->rx_ch_num_flows; s.live_tx = live_tx; s.live_rx = live_rx;
    s.live_pools = live_pools; s.live_irqs = live_irqs; s.live_napis = live_napis;
    s.strict = c->pf_tx_dma_strict_bins; s.levels = c->pf_dma_bus_levels;
    for (int i = 0; i < 4; i++) { s.tst[i] = tst_sched[19 + i]; s.tpri[i] = tpri[19 + i]; }
    s.rpri = rpri[16]; sent_stats(c, s.stats);
    return s;
}
/* every channel, pool, IRQ and NAPI of the layout live exactly once */
static void whole(int tx, int flows) {
    struct am65_cpsw_common *c = &the_common;
    CHECK(am65_cpsw_nuss_chns_ready(c), "channels not ready");
    CHECK(live_tx == tx && live_rx == 1 && live_pools == tx + 1, "channels or pools leaked or missing");
    CHECK(live_irqs == tx + flows && live_napis == tx + flows, "IRQs or NAPIs leaked or missing");
    for (int i = 0; i < tx; i++)
        CHECK(c->tx_chns[i].napi_tx.state & NAPI_LISTED && irq_owner[100 + i] == &c->tx_chns[i], "a TX channel without its NAPI or IRQ");
    for (int i = 0; i < flows; i++)
        CHECK(c->rx_chns.flows[i].napi_rx.state & NAPI_LISTED && irq_owner[200 + i] == &c->rx_chns.flows[i], "an RX flow without its NAPI or IRQ");
}
/* nothing left, and nothing shown as sent */
static void empty(void) {
    struct am65_cpsw_common *c = &the_common; u64 d[16];
    CHECK(!am65_cpsw_nuss_chns_ready(c), "ndo_open would open an interface without channels");
    CHECK(!live_tx && !live_rx && !live_pools && !live_irqs && !live_napis, "a resource left after the failed restore");
    sent_stats(c, d);
    CHECK(d[0] == 0 && d[1 + c->tx_ch_num] == 0, "ethtool -S shows bins or levels sent with no channel");
}
static void same(struct snap a, struct snap b, const char *what) {
    CHECK(a.tx_ch_num == b.tx_ch_num && a.rx_flows == b.rx_flows, what);
    CHECK(a.live_tx == b.live_tx && a.live_rx == b.live_rx && a.live_pools == b.live_pools &&
          a.live_irqs == b.live_irqs && a.live_napis == b.live_napis, what);
    CHECK(a.strict == b.strict && a.levels == b.levels, what);
    CHECK(!memcmp(a.tst, b.tst, 4) && !memcmp(a.tpri, b.tpri, 4) && a.rpri == b.rpri, what);
    CHECK(!memcmp(a.stats, b.stats, sizeof(a.stats)), what);
}
/* probe with the ethcap device tree: strict bins and bus levels, 4 TX, 8 flows */
static void boot(void) {
    struct am65_cpsw_common *c = &the_common;
    memset(c, 0, sizeof(*c));
    c->dev = &the_dev; c->dma_ndev = &the_ndev; c->rx_flow_id_base = -1; c->rx_dma_bus_level = 1;
    c->pf_tx_dma_strict_bins = c->pf_dma_bus_levels = true; c->tx_ch_num = 4; c->rx_ch_num_flows = 8;
    for (int i = 0; i < AM65_CPSW_MAX_QUEUES; i++) c->tx_chns[i].sched_bin = c->tx_chns[i].bus_level = -1;
    c->rx_chns.bus_level = -1;
    CHECK(am65_cpsw_nuss_init_tx_chns(c) == 0 && am65_cpsw_nuss_init_rx_chns(c) == 0, "probe");
    whole(4, 8);
    CHECK(tst_sched[19] == 3 && tst_sched[22] == 0 && tpri[22] == 0 && tpri[19] == 4 && rpri[16] == 1, "probe layout");
}
/* ethtool -L as the ethtool core runs it (ethnl_set_channels): the counts
 * get_channels shows, the requested ones over them (-1: not given), no change
 * no call; RX or TX at 0 refused; then the driver */
static int user_set(int rx, int tx) {
    struct ethtool_channels ch = { 0 }; bool mod = false;
    am65_cpsw_get_channels(&the_ndev, &ch);
    if (rx >= 0 && (u32)rx != ch.rx_count) { ch.rx_count = rx; mod = true; }
    if (tx >= 0 && (u32)tx != ch.tx_count) { ch.tx_count = tx; mod = true; }
    if (!mod) return 0;
    if (ch.rx_count > ch.max_rx || ch.tx_count > ch.max_tx) return -EINVAL;
    if (!ch.combined_count && (!ch.rx_count || !ch.tx_count)) return -EINVAL;
    return am65_cpsw_set_channels(&the_ndev, &ch);
}
enum { OP_FLAGS, OP_CHANNELS };
static int op(int which) {
    struct ethtool_channels ch = { .rx_count = 8, .tx_count = 3 };
    return which == OP_FLAGS ? am65_cpsw_set_ethtool_priv_flags(&the_ndev, S)   /* dma-bus-levels off */
                             : am65_cpsw_set_channels(&the_ndev, &ch);          /* ethtool -L tx 3 */
}
/* one case: 0 pass, else the child's fault */
static int run_case(int which, int stage, int index, int persistent) {
    pid_t pid; int st;
    fflush(stdout);
    pid = fork();
    if (pid == 0) {
        boot();
        struct snap before = take();
        f_stage = stage; f_index = index; f_persistent = persistent; f_fired = 0;
        int ret = op(which);
        if (!f_fired) {   /* the change never reached this stage (ethtool -L tx 3 has no channel 3) */
            CHECK(ret == 0, "the change failed with no fault injected");
            whole(the_common.tx_ch_num, the_common.rx_ch_num_flows);
            _exit(0);
        }
        CHECK(ret != 0, "the change reported success over a refusal");
        CHECK(the_common.pf_tx_dma_strict_bins && the_common.pf_dma_bus_levels, "the old flags not kept");
        if (!persistent) {
            whole(4, 8);
            same(before, take(), "the restored layout differs from the one before the change");
        } else {
            empty();
            struct ethtool_channels shown = { 0 };
            am65_cpsw_get_channels(&the_ndev, &shown);
            CHECK(shown.tx_count == 0 && shown.rx_count == 0, "ethtool -l shows channels where there is none");
            f_stage = NONE;
            CHECK(user_set(8, -1) != 0, "ethtool -L rx 8 reported success with no channel");
            CHECK(user_set(-1, 4) != 0, "ethtool -L tx 4 reported success with no channel");
            empty();
            CHECK(user_set(8, 4) == 0, "ethtool -L tx 4 rx 8 (the service's retry) refused");
            whole(4, 8);
            same(before, take(), "the layout rebuilt by ethtool -L tx 4 rx 8 differs from the one before the change");
            /* the same failure again, then the same private flags asked again */
            f_stage = stage; f_fired = 0;
            CHECK(op(which) != 0, "the change reported success over a refusal, the second time");
            empty();
            f_stage = NONE;
            CHECK(am65_cpsw_set_ethtool_priv_flags(&the_ndev, S | L) == 0, "the same private flags again did not rebuild");
            whole(4, 8);
            same(before, take(), "the layout rebuilt by the same private flags differs from the one before the change");
        }
        _exit(0);
    }
    waitpid(pid, &st, 0);
    return WIFEXITED(st) ? WEXITSTATUS(st) : 128 + WTERMSIG(st);
}
int main(void) {
    static const int stages[] = { TX_REQ, TX_POOL, TX_IRQ, TX_REQIRQ, RX_REQ, RX_POOL, RX_FLOW, RX_IRQ, RX_REQIRQ };
    int cases = 0, failed = 0;
    for (int which = 0; which < 2; which++)
        for (unsigned s = 0; s < sizeof(stages) / sizeof(stages[0]); s++) {
            int st = stages[s], n = st <= TX_REQIRQ ? 4 : (st == RX_REQ || st == RX_POOL) ? 1 : 8;
            for (int index = 0; index < n; index++)
                for (int persistent = 0; persistent < 2; persistent++) {
                    int r = run_case(which, st, index, persistent);
                    cases++;
                    if (r) {
                        failed++;
                        printf("  FAIL  %s, %s %d, %s\n", which == OP_FLAGS ? "dma-bus-levels off" : "ethtool -L tx 3",
                               stage_name[st], index, persistent ? "persistent" : "one-shot");
                    }
                }
        }
    printf("%d cases, %d failed\n", cases, failed);
    return failed ? 1 : 0;
}
'''
code = code.replace('@@DEFINES@@', defines).replace('@@FUNCS@@', '\n'.join(funcs)).replace('@@STATS@@', stats)
with tempfile.TemporaryDirectory(prefix='cpsw-lifecycle-') as d:
    src, exe = Path(d) / 'lifecycle.c', Path(d) / 'lifecycle'
    src.write_text(code)
    cc = subprocess.run(['cc', '-std=gnu11', '-O1', '-Wall', '-Wno-unused-function', '-Wno-unused-variable',
                         '-Wno-unused-but-set-variable', '-o', str(exe), str(src)], capture_output=True, text=True)
    if cc.returncode:
        print(cc.stderr[-4000:])
        fail('the lifecycle harness does not compile against this kernel tree')
    run = subprocess.run([str(exe)], capture_output=True, text=True)
out = run.stdout + run.stderr
summary = out.strip().splitlines()[-1] if out.strip() else ''
if expect_fail:
    if run.returncode == 0:
        print(out)
        fail('the tree without ethcap 0032 or 0035 passed: the harness finds nothing')
    print('\n'.join(l for l in out.splitlines() if 'fault:' in l or 'FAIL' in l))
    print(f'PASS mutation control: the tree without ethcap 0032 or 0035 fails the lifecycle ({summary})')
    sys.exit(0)
if run.returncode:
    print(out)
    fail(f'DMA channel lifecycle ({summary})')
print(f'PASS DMA channel lifecycle, the driver\'s own functions: {summary}; a TISCI NACK or an allocation '
      'failure at every stage of every TX channel and RX flow, one-shot (the old layout restored whole, '
      'firmware and ethtool -S as before) and persistent (nothing left, ndo_open refused, ethtool -l no channel; '
      'through the ethtool core: rx or tx alone refused, ethtool -L tx 4 rx 8 rebuilds, the same flags again rebuild)')
