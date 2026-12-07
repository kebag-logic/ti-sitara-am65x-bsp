#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check every strict-priority knob the patched driver programs.

Usage: test-cpsw-strict.py PATCHED_KERNEL

The statements are extracted from the supplied kernel tree (ethcap 0025-0027)
and compiled against a model of the device tree, of the TISCI request and of
the firmware's TCHAN_TST_SCHED (TRM SPRUIV7D Table 14-17634):
  - the device tree at probe: ti,tx-dma-channels, ti,tx-dma-strict-priority,
    ti,host-port-fixed-priority, and an inconsistent tree refused
  - each TX channel's scheduling bin sent with SCHED_PRIORITY_VALID when the
    channel is requested, the highest channel in bin 0, one channel per bin;
    with the flag never on, no bin sent (the reset behaviour)
  - a firmware NACK fails the channel request: no channel, no silent round
    robin, k3-udma-glue names the firmware's refusal (and nothing else does),
    ethtool -S does not show the bins as sent, and a failed flag change
    leaves the host port as it was (never strict bins with round robin)
  - ethtool: the tx-dma-strict-bins flag shown and changed, the channels
    requested again on a change, every bin back to 0 when it goes off; refused
    with more than four TX channels, with p0-rx-ptype-rrobin on, under mqprio;
    ethtool -L above four refused while it is on; ethtool -S shows the bins
    sent (not a readback on the board), equal to the firmware's register in
    the model
  - the bins again after ethtool -L, and after a suspend/resume's re-request
  - ethtool -L with fewer TX channels than an attached mqprio's classes use
    refused before any channel is released (ethcap 0036): at open the kernel
    would map class A's priority to tc 0, the shared channel
  - P0_PRI_CTL.RX_PTYPE fixed, P0_TX_PRI_MAP 0x00007600 in strict Q8, the
    reset map otherwise; the external port (ethcap 0031) at priority 2 with
    DSCP on and an all-zero DSCP map under strict priority, so that toward
    the host class A (PCP 3) comes first, untagged non-IP control (2) second
    and untagged IP (0) last; port priority 0 otherwise or with dscp_map
  - AF_XDP transmit only on the class A channel, XDP_TX only on channel 0
  - the bus priority levels (ethcap 0028-0030, TCHAN_TPRI_CTRL and
    RCHAN_RPRI_CTRL, Tables 14-17625 and 14-17640): with
    ti,dma-bus-priority-levels every DMA channel's level sent with
    PRIORITY_VALID at channel request, the TX channels in their bins' order
    around the RX channel's level (ti,rx-dma-bus-priority, default 1), no
    two channels on one level; the dma-bus-levels flag needs
    tx-dma-strict-bins, turning it off sets every level back to 0, a
    firmware refusal of a level fails the request and is named as such;
    without the property no level is ever sent
Exit 0 = every check passed. A tree without the patches fails.
"""
from pathlib import Path
import re
import subprocess
import sys
import tempfile

kernel = Path(sys.argv[1])
glue = (kernel / 'drivers/dma/ti/k3-udma-glue.c').read_text()
nuss = (kernel / 'drivers/net/ethernet/ti/am65-cpsw-nuss.c').read_text()
qos = (kernel / 'drivers/net/ethernet/ti/am65-cpsw-qos.c').read_text()
ethtool = (kernel / 'drivers/net/ethernet/ti/am65-cpsw-ethtool.c').read_text()
header = (kernel / 'drivers/net/ethernet/ti/am65-cpsw-nuss.h').read_text()
glue_h = (kernel / 'include/linux/dma/k3-udma-glue.h').read_text()


def fail(why):
    print(f'FAIL {why}')
    sys.exit(1)


def body(source, name):
    """The statements of function `name` (without its outer braces)."""
    at = source.find(name + '(')
    if at < 0:
        fail(f'no {name}() in the driver: ethcap 0025-0034 not applied')
    start = source.index('{', at)
    depth, end = 1, start + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start + 1:end - 1]


def between(source, first, last, what):
    """From the line holding `first` up to the line holding `last`."""
    if first not in source or last not in source[source.index(first):]:
        fail(f'no {what} in the driver: ethcap 0025-0034 not applied')
    a = source.rindex('\n', 0, source.index(first)) + 1
    z = source.rindex('\n', 0, source.index(last, a)) + 1
    return source[a:z]


def line(source, text):
    """The statement containing `text`, up to its ';'."""
    at = source.find(text)
    if at < 0:
        fail(f'no "{text}" in the driver: ethcap 0025-0034 not applied')
    start = source.rindex('\n', 0, at) + 1
    return source[start:source.index(';', at) + 1]


def define(source, name):
    for l in source.splitlines():
        if re.match(r'#define\s+' + name + r'[\s(]', l):
            return l
    fail(f'no #define {name}: ethcap 0025-0034 not applied')


cfg_tx = body(glue, 'static int k3_udma_glue_cfg_tx_chn')
request = body(glue, 'k3_udma_glue_request_tx_chn')
range_check = between(request, 'cfg->tx_sched_valid &&', 'tx_chn = devm_kzalloc', 'scheduling-bin range check')
copy_cfg = '\n'.join(line(request, f'tx_chn->{f} = cfg->') for f in
                     ('tx_sched_valid', 'tx_sched_priority', 'tx_prio_valid', 'tx_priority'))
cfg_rx = body(glue, 'static int k3_udma_glue_cfg_rx_chn')
request_rx = body(glue, 'k3_udma_glue_request_rx_chn_priv')
rx_range = between(request_rx, 'if (cfg->rx_prio_valid &&', 'rx_chn = devm_kzalloc', 'bus-level range check')
rx_copy = '\n'.join(line(request_rx, f'rx_chn->{f} = cfg->') for f in ('rx_prio_valid', 'rx_priority'))
init_rx = body(nuss, 'static int am65_cpsw_nuss_init_rx_chns')
init_rx_levels = between(init_rx, 'rx_chn->bus_level = -1;', 'rx_chn->dma_dev =', 'RX bus level at channel request')
tx_bus_level = body(nuss, 'u8 am65_cpsw_tx_bus_level')
levels_ok = body(nuss, 'bool am65_cpsw_dma_bus_levels_ok')
init_tx = body(nuss, 'static int am65_cpsw_nuss_init_tx_chns')
init_bins = between(init_tx, 'tx_chn->sched_bin = -1;', 'tx_chn->dma_dev =', 'bin at channel request')
of_tx_dma = body(nuss, 'static int am65_cpsw_nuss_of_tx_dma')
update = body(nuss, 'int am65_cpsw_nuss_update_tx_rx_chns')
ptype = body(nuss, 'void am65_cpsw_nuss_set_p0_ptype')
common_open = body(nuss, 'static int am65_cpsw_nuss_common_open')
p0_map = between(common_open, 'if (am65_cpsw_q8_layout())', '/* enable statistic */', 'P0_TX_PRI_MAP write')
xsk_tx = line(body(nuss, 'static int am65_cpsw_xsk_pool_enable'), 'bool tx = ')
xdp_chn = body(nuss, 'static struct am65_cpsw_tx_chn *am65_cpsw_xdp_tx_chn')
set_dscp = body(nuss, 'static int am65_cpsw_port_set_dscp_map')
enable_ip_dscp = body(nuss, 'static void am65_cpsw_port_enable_ip_dscp')
strict_rx_pri = body(nuss, 'static void am65_cpsw_port_strict_rx_pri')
port_open = body(nuss, 'static int am65_cpsw_nuss_ndo_slave_open')
if not re.search(r'am65_cpsw_init_port_(emac|switch)_ale\(port\);\s*am65_cpsw_port_strict_rx_pri\(port\);', port_open):
    fail('the port priority not set after the port VLAN register at open: ethcap 0031 not applied')
set_channels = body(ethtool, 'static int am65_cpsw_set_channels')
set_priv = body(ethtool, 'static int am65_cpsw_set_ethtool_priv_flags')
get_priv = body(ethtool, 'static u32 am65_cpsw_get_ethtool_priv_flags')
any_mqprio = body(ethtool, 'static bool am65_cpsw_any_mqprio')
if 'static bool am65_cpsw_mqprio_fits(' not in ethtool or 'am65_cpsw_mqprio_fits(common, chs->tx_count)' not in set_channels:
    fail('ethtool -L does not check the mqprio classes against the TX count: ethcap 0036 not applied')
mqprio_fits = body(ethtool, 'static bool am65_cpsw_mqprio_fits')
# set_priv calls it since ethcap 0035
chns_ready = body(nuss, 'bool am65_cpsw_nuss_chns_ready') if 'bool am65_cpsw_nuss_chns_ready(' in nuss else 'return true;'
stats = body(ethtool, 'static void am65_cpsw_get_ethtool_stats')
stats = stats[stats.index('\tsent = 1;'):] if '\tsent = 1;' in stats else fail('no bins sent in ethtool -S')
if 'rx_chns.bus_level' not in stats:
    fail('no bus levels sent in ethtool -S: ethcap 0030 not applied')
strings = body(ethtool, 'static void am65_cpsw_get_strings')
strings = between(strings, 'ethtool_puts(&p, "tx_dma_sched_bins_sent")', 'break;', 'bin names in ethtool -S')
sset = body(ethtool, 'static int am65_cpsw_get_sset_count')
sched_stats = define(ethtool, 'AM65_CPSW_TX_SCHED_STATS') + '\n' + define(ethtool, 'AM65_CPSW_DMA_BUS_STATS')
strict_getter = body(qos, 'bool am65_cpsw_strict_prio')
# CBS on class A only (strict: tc 3), the mqprio shaper refused under strict, and
# the external port's priority set again after a devlink switch-mode change
cbs_tc = line(body(qos, 'static int am65_cpsw_qos_setup_cbs'), 'if (q8_layout && tc != ')
mqprio_shaper = between(body(qos, 'static int am65_cpsw_setup_mqprio'), '/* strict priority shapes class A',
                        'ret = am65_cpsw_mqprio_verify_shaper', 'the mqprio shaper refusal under strict priority')
switch_mode = body(nuss, 'static int am65_cpsw_dl_switch_mode_set')
for ale in ('switch', 'emac'):
    if not re.search(r'if \(netif_running\(sl_ndev\)\) \{\s*am65_cpsw_init_port_' + ale +
                     r'_ale\(port\);\s*am65_cpsw_port_strict_rx_pri\(port\);\s*\}', switch_mode):
        fail(f'devlink switch mode ({ale}): the port priority not set again after the port VLAN: ethcap 0031')
flags = [l for l in ethtool.splitlines() if re.match(r'#define\s+AM65_CPSW_PRIV_', l)]
names = ethtool[ethtool.index('am65_cpsw_ethtool_priv_flags[]'):]
names = re.findall(r'"([a-z0-9-]+)"', names[:names.index('};')])
if names != ['p0-rx-ptype-rrobin', 'tx-dma-strict-bins', 'dma-bus-levels', 'tx-dma-bins-reset']:
    fail(f'private flags {names}: want p0-rx-ptype-rrobin, tx-dma-strict-bins, dma-bus-levels, tx-dma-bins-reset '
         '(ethcap 0034)')
# every XDP transmit takes its channel from am65_cpsw_xdp_tx_chn() (ethcap 0033): XDP_TX from the page-pool
# path, XDP_TX from the zero-copy path and ndo_xdp_xmit; no other channel choice by CPU
run_xdp = body(nuss, 'static int am65_cpsw_run_xdp')
xdp_tx_case = run_xdp[run_xdp.index('case XDP_TX:'):]
xdp_tx_case = xdp_tx_case[:xdp_tx_case.index('case ', 5)] if 'case ' in xdp_tx_case[5:] else xdp_tx_case
if 'tx_chn = am65_cpsw_xdp_tx_chn(common, cpu);' not in xdp_tx_case or 'tx_chns[' in xdp_tx_case:
    fail('XDP_TX from the page-pool RX path does not take am65_cpsw_xdp_tx_chn(): ethcap 0033 not applied')
for name in ('static bool am65_cpsw_xsk_rx_xdp_tx', 'static int am65_cpsw_ndo_xdp_xmit'):
    if 'am65_cpsw_xdp_tx_chn(common, cpu)' not in body(nuss, name):
        fail(f'{name.split()[-1]}() does not take am65_cpsw_xdp_tx_chn()')
if nuss.count('am65_cpsw_xdp_tx_chn(common, cpu)') != 3:
    fail('an XDP transmit path that does not take am65_cpsw_xdp_tx_chn(), or one more than the three known')
outside = nuss.replace(xdp_chn, '')
if re.search(r'tx_chns\[[^]]*cpu', outside):
    fail('a TX channel chosen by CPU outside am65_cpsw_xdp_tx_chn()')
defines = '\n'.join([define(header, 'AM65_CPSW_TX_SCHED_BINS'), define(glue_h, 'K3_UDMA_GLUE_TX_SCHED_PRIORITY_LOW'),
                     define(header, 'AM65_CPSW_DMA_BUS_LEVELS'), define(glue_h, 'K3_UDMA_GLUE_BUS_PRIORITY_LOW'),
                     sched_stats] + flags + [define(nuss, n) for n in (
    'AM65_CPSW_STRICT_P0_TX_PRI_MAP', 'AM65_CPSW_P0_TX_PRI_MAP_RESET', 'AM65_CPSW_P0_REG_TX_PRI_MAP',
    'AM65_CPSW_PORT_REG_PRI_CTL', 'AM65_CPSW_PORT_REG_RX_PRI_MAP', 'AM65_CPSW_PORT_REG_PRI_CTL_RX_PTYPE_RROBIN',
    'AM65_CPSW_DEFAULT_TX_CHNS', 'AM65_CPSW_STRICT_PORT_PRI', 'AM65_CPSW_PORT_VLAN_PRI_SHIFT', 'AM65_CPSW_PORTN_REG_CTL',
    'AM65_CPSW_PORTN_REG_DSCP_MAP', 'AM65_CPSW_PN_REG_CTL_DSCP_IPV4_EN', 'AM65_CPSW_PN_REG_CTL_DSCP_IPV6_EN',
    'AM65_CPSW_DSCP_MAX', 'AM65_CPSW_PRI_MAX', 'AM65_CPSW_DSCP_PRI_PER_REG', 'AM65_CPSW_DSCP_PRI_SIZE')] +
    [define(header, 'AM65_CPSW_PORT_VLAN_REG_OFFSET')])

code = r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
typedef uint32_t u32; typedef uint64_t u64; typedef uint8_t u8; typedef int8_t s8;
#define BIT(n) (1U << (n))
#define GENMASK(h, l) (((~0U) << (l)) & (~0U >> (31 - (h))))
#define AM65_CPSW_MAX_QUEUES 8
#define EPROBE_DEFER 517
#define TI_SCI_MSG_VALUE_RM_UDMAP_CH_PAUSE_ON_ERR_VALID BIT(0)
#define TI_SCI_MSG_VALUE_RM_UDMAP_CH_TX_FILT_EINFO_VALID BIT(1)
#define TI_SCI_MSG_VALUE_RM_UDMAP_CH_TX_FILT_PSWORDS_VALID BIT(2)
#define TI_SCI_MSG_VALUE_RM_UDMAP_CH_ATYPE_VALID BIT(3)
#define TI_SCI_MSG_VALUE_RM_UDMAP_CH_CHAN_TYPE_VALID BIT(4)
#define TI_SCI_MSG_VALUE_RM_UDMAP_CH_PRIORITY_VALID BIT(5)
#define TI_SCI_MSG_VALUE_RM_UDMAP_CH_FETCH_SIZE_VALID BIT(6)
#define TI_SCI_MSG_VALUE_RM_UDMAP_CH_CQ_QNUM_VALID BIT(7)
#define TI_SCI_MSG_VALUE_RM_UDMAP_CH_SCHED_PRIORITY_VALID BIT(8)
#define TI_SCI_MSG_VALUE_RM_UDMAP_CH_TX_SUPR_TDPKT_VALID BIT(11)
#define TI_SCI_RM_UDMAP_CHAN_TYPE_PKT_PBRR 2
#define ERR_PTR(e) ((void *)(intptr_t)(e))
#define PTR_ERR(p) ((int)(intptr_t)(p))
#define IS_ERR(p) ((uintptr_t)(p) >= (uintptr_t)-4095)
#define max_t(t, a, b) ((t)(a) > (t)(b) ? (t)(a) : (t)(b))
static int logged; static const char *glue_err, *probe_err;
#define netdev_err(...) ((void)logged++)
#define dev_err(dev, fmt, ...) ((void)logged++, glue_err = (fmt))
#define dev_err_probe(dev, err, fmt, ...) ((void)logged++, probe_err = (fmt), (err))
#define FW_REFUSAL "TISCI refused the configuration with scheduling priority"
#define FW_LEVEL_REFUSAL "TISCI refused the configuration with bus priority"
#define readl(addr) (*(u32 *)(void *)(addr))
#define writel(v, addr) (*(u32 *)(void *)(addr) = (v))
@@DEFINES@@
/* the firmware: TCHAN_TST_SCHED per tchan, reset 0; set only on an accepted
 * request carrying SCHED_PRIORITY_VALID; nack: it refuses that field.
 * TCHAN_TPRI_CTRL per tchan and RCHAN_RPRI_CTRL per rchan, reset 0; set only
 * on an accepted request carrying PRIORITY_VALID; nack_prio: it refuses that
 * field. A configuration is applied whole or not at all. */
static u8 tst_sched[64], tpri[64], rpri[64];
static int fw_nack, fw_nack_prio, requests, sched_requests, prio_requests;
struct ti_sci_msg_rm_udmap_tx_ch_cfg { u32 valid_params; int nav_id, index; u8 tx_pause_on_err, tx_filt_einfo,
    tx_filt_pswords, tx_chan_type, tx_supr_tdpkt, tx_atype, tx_sched_priority, tx_priority;
    unsigned tx_fetch_size, txcq_qnum; };
struct ti_sci_msg_rm_udmap_rx_ch_cfg { u32 valid_params; int nav_id, index; u8 rx_chan_type, rx_atype, rx_priority;
    unsigned rx_fetch_size, rxcq_qnum, flowid_start, flowid_cnt; };
struct ops { int (*tx_ch_cfg)(void *, struct ti_sci_msg_rm_udmap_tx_ch_cfg *);
             int (*rx_ch_cfg)(void *, struct ti_sci_msg_rm_udmap_rx_ch_cfg *); };
static int firmware(void *h, struct ti_sci_msg_rm_udmap_tx_ch_cfg *req) {
    bool sched = req->valid_params & TI_SCI_MSG_VALUE_RM_UDMAP_CH_SCHED_PRIORITY_VALID;
    bool prio = req->valid_params & TI_SCI_MSG_VALUE_RM_UDMAP_CH_PRIORITY_VALID;
    (void)h; requests++;
    sched_requests += sched; prio_requests += prio;
    if ((sched && fw_nack) || (prio && fw_nack_prio)) return -ENODEV;  /* ti_sci: a NACK */
    if (sched) { assert(req->tx_sched_priority <= 3); tst_sched[req->index] = req->tx_sched_priority; }
    if (prio) { assert(req->tx_priority <= 7); tpri[req->index] = req->tx_priority; }
    return 0;
}
static int firmware_rx(void *h, struct ti_sci_msg_rm_udmap_rx_ch_cfg *req) {
    bool prio = req->valid_params & TI_SCI_MSG_VALUE_RM_UDMAP_CH_PRIORITY_VALID;
    (void)h; requests++; prio_requests += prio;
    if (prio && fw_nack_prio) return -ENODEV;
    if (prio) { assert(req->rx_priority <= 7); rpri[req->index] = req->rx_priority; }
    return 0;
}
static const struct ops tisci_ops = { firmware, firmware_rx };
struct udma_tisci_rm { int tisci_dev_id; void *tisci; const struct ops *tisci_udmap_ops; };
static const struct udma_tisci_rm rm = { 25, 0, &tisci_ops };
struct k3_udma_glue_tx_channel { struct { const struct udma_tisci_rm *tisci_rm; u32 hdesc_size; int atype_asel;
    struct device *dev; } common;
    int udma_tchan_id; void *ringtxcq; bool tx_pause_on_err, tx_filt_einfo, tx_filt_pswords, tx_supr_tdpkt,
    tx_sched_valid; u8 tx_sched_priority; bool tx_prio_valid; u8 tx_priority; };
struct k3_udma_glue_tx_channel_cfg { bool tx_sched_valid; u8 tx_sched_priority; bool tx_prio_valid; u8 tx_priority; };
static int k3_ringacc_get_ring_id(void *r) { (void)r; return 1; }
static int k3_udma_glue_cfg_tx_chn(struct k3_udma_glue_tx_channel *tx_chn) {
    const struct udma_tisci_rm *tisci_rm = tx_chn->common.tisci_rm;
    struct ti_sci_msg_rm_udmap_tx_ch_cfg req;
    int ret;
    memset(&req, 0, sizeof(req));
    @@CFG_TX_TAIL@@
}
/* channel "txN" is tchan 19 + N */
struct device_node { int unused; };
struct device { struct device_node *of_node; };
static struct k3_udma_glue_tx_channel chans[AM65_CPSW_MAX_QUEUES];
static struct k3_udma_glue_tx_channel *k3_udma_glue_request_tx_chn(struct device *dev, const char *name,
                                                                   struct k3_udma_glue_tx_channel_cfg *cfg) {
    struct k3_udma_glue_tx_channel *tx_chn; int ret;
    (void)dev;
    @@RANGE@@
    tx_chn = &chans[name[2] - '0'];
    memset(tx_chn, 0, sizeof(*tx_chn));
    tx_chn->common.tisci_rm = &rm; tx_chn->common.hdesc_size = 64; tx_chn->udma_tchan_id = 19 + (name[2] - '0');
    @@COPY_CFG@@
    ret = k3_udma_glue_cfg_tx_chn(tx_chn);
    return ret ? ERR_PTR(ret) : tx_chn;
}
/* the RX channel "rx" is rchan 16; the statements from its bus level on */
struct k3_udma_glue_rx_channel { struct { const struct udma_tisci_rm *tisci_rm; struct device *dev; } common;
    int udma_rchan_id; bool rx_prio_valid; u8 rx_priority; };
struct k3_udma_glue_rx_channel_cfg { int flow_id_num; bool rx_prio_valid; u8 rx_priority; };
static struct k3_udma_glue_rx_channel rchan;
static int k3_udma_glue_cfg_rx_chn(struct k3_udma_glue_rx_channel *rx_chn) {
    const struct udma_tisci_rm *tisci_rm = rx_chn->common.tisci_rm;
    struct ti_sci_msg_rm_udmap_rx_ch_cfg req;
    int ret;
    memset(&req, 0, sizeof(req));
    req.index = rx_chn->udma_rchan_id;
    @@CFG_RX_TAIL@@
}
static struct k3_udma_glue_rx_channel *k3_udma_glue_request_rx_chn(struct device *dev, const char *name,
                                                                   struct k3_udma_glue_rx_channel_cfg *cfg) {
    struct k3_udma_glue_rx_channel *rx_chn; int ret;
    (void)dev; (void)name;
    @@RX_RANGE@@
    rx_chn = &rchan;
    memset(rx_chn, 0, sizeof(*rx_chn));
    rx_chn->common.tisci_rm = &rm; rx_chn->udma_rchan_id = 16;
    @@RX_COPY@@
    ret = k3_udma_glue_cfg_rx_chn(rx_chn);
    return ret ? ERR_PTR(ret) : rx_chn;
}
/* the device tree */
static struct { bool has_ch; u32 ch; bool strict, fixed, levels, has_rx; u32 rx; } dt;
static int of_property_read_u32(const struct device_node *np, const char *name, u32 *v) {
    (void)np;
    if (!strcmp(name, "ti,tx-dma-channels") && dt.has_ch) { *v = dt.ch; return 0; }
    if (!strcmp(name, "ti,rx-dma-bus-priority") && dt.has_rx) { *v = dt.rx; return 0; }
    return -EINVAL;
}
static bool of_property_read_bool(const struct device_node *np, const char *name) {
    (void)np;
    if (!strcmp(name, "ti,tx-dma-strict-priority")) return dt.strict;
    if (!strcmp(name, "ti,host-port-fixed-priority")) return dt.fixed;
    if (!strcmp(name, "ti,dma-bus-priority-levels")) return dt.levels;
    assert(0);
}
/* the driver */
static bool q8_layout;
struct am65_cpsw_tx_chn { int id; struct k3_udma_glue_tx_channel *tx_chn; s8 sched_bin, bus_level; char tx_chn_name[16]; };
struct am65_cpsw_rx_flow { void *page_pool; };
struct am65_cpsw_rx_chn { struct device *dev; u32 descs_num; struct am65_cpsw_rx_flow flows[AM65_CPSW_MAX_QUEUES];
    struct k3_udma_glue_rx_channel *rx_chn; s8 bus_level; };
struct netdev_tc_txq { unsigned short count, offset; };
struct net_device { int num_tc; struct netdev_tc_txq tc_to_txq[16]; };
struct am65_cpsw_port { struct net_device *ndev; };
struct am65_cpsw_common { struct device *dev; int tx_ch_num, rx_ch_num_flows, usage_count, est_enabled, port_num;
    bool pf_p0_rx_ptype_rrobin, pf_tx_dma_strict_bins, tx_sched_bins_set, pf_dma_bus_levels, dma_bus_levels_set,
         pf_tx_dma_bins_reset;
    u8 rx_dma_bus_level; int rx_flow_id_base;
    struct am65_cpsw_tx_chn tx_chns[AM65_CPSW_MAX_QUEUES]; struct am65_cpsw_rx_chn rx_chns;
    struct am65_cpsw_port *ports; };
static struct device the_dev;
static struct net_device the_ndev;
static struct am65_cpsw_port the_port = { &the_ndev };
static struct am65_cpsw_common the_common;
static bool am65_cpsw_q8_layout(void) { return q8_layout; }
bool am65_cpsw_strict_prio(struct am65_cpsw_common *common) { @@STRICT_GETTER@@ }
u8 am65_cpsw_tx_bus_level(struct am65_cpsw_common *common, int i) { @@TX_BUS_LEVEL@@ }
bool am65_cpsw_dma_bus_levels_ok(struct am65_cpsw_common *common, int num_tx) { @@LEVELS_OK@@ }
#define netdev_get_num_tc(n) ((n)->num_tc)
#define am65_ndev_to_common(n) ((void)(n), &the_common)
static int am65_cpsw_nuss_of_tx_dma(struct am65_cpsw_common *common) { @@OF_TX_DMA@@ }
static int am65_cpsw_nuss_init_tx_chns(struct am65_cpsw_common *common) {
    struct k3_udma_glue_tx_channel_cfg tx_cfg = { 0 };
    struct device *dev = common->dev;
    int i, ret = 0;
    for (i = 0; i < common->tx_ch_num; i++) {
        struct am65_cpsw_tx_chn *tx_chn = &common->tx_chns[i];
        snprintf(tx_chn->tx_chn_name, sizeof(tx_chn->tx_chn_name), "tx%d", i);
        tx_chn->id = i;
        @@INIT_BINS@@
    }
    return 0;
err:
    return ret;
}
static void am65_cpsw_nuss_remove_tx_chns(struct am65_cpsw_common *common) {
    for (int i = 0; i < AM65_CPSW_MAX_QUEUES; i++) {
        common->tx_chns[i].tx_chn = 0; common->tx_chns[i].sched_bin = -1; common->tx_chns[i].bus_level = -1;
    }
}
static void am65_cpsw_nuss_remove_rx_chns(struct am65_cpsw_common *common) {
    common->rx_chns.rx_chn = 0; common->rx_chns.bus_level = -1;
}
static int am65_cpsw_nuss_init_rx_chns(struct am65_cpsw_common *common) {
    struct am65_cpsw_rx_chn *rx_chn = &common->rx_chns;
    struct k3_udma_glue_rx_channel_cfg rx_cfg = { 0 };
    u32 max_desc_num = 500;
    struct device *dev = common->dev;
    struct am65_cpsw_rx_flow *flow;
    int i, ret = 0;
    rx_cfg.flow_id_num = common->rx_ch_num_flows;
    @@INIT_RX_LEVELS@@
    return 0;
err:
    return ret;
}
int am65_cpsw_nuss_update_tx_rx_chns(struct am65_cpsw_common *common, int num_tx, int num_rx) { @@UPDATE@@ }
static u32 p0[0x100];  /* the host port's registers */
struct am65_cpsw_host { char *port_base; };
static struct am65_cpsw_host host = { (char *)p0 };
#define am65_common_get_host(c) ((void)(c), &host)
static void set_p0_ptype(struct am65_cpsw_common *common) { @@PTYPE_BODY@@ }
static void open_p0(struct am65_cpsw_common *common) {
    struct am65_cpsw_host *host_p = am65_common_get_host(common);
    set_p0_ptype(common);
    @@P0_MAP@@
}
struct ethtool_channels { unsigned rx_count, tx_count; };
bool am65_cpsw_nuss_chns_ready(struct am65_cpsw_common *common) { @@CHNS_READY@@ }
static bool am65_cpsw_mqprio_fits(struct am65_cpsw_common *common, int num_tx) { @@MQPRIO_FITS@@ }
static int set_channels(struct net_device *ndev, struct ethtool_channels *chs) { @@SET_CHANNELS@@ }
static bool am65_cpsw_any_mqprio(struct am65_cpsw_common *common) { @@ANY_MQPRIO@@ }
static int set_priv(struct net_device *ndev, u32 flags) { @@SET_PRIV@@ }
static u32 get_priv(struct net_device *ndev) { @@GET_PRIV@@ }
#define ETH_SS_STATS 0
#define ETH_SS_PRIV_FLAGS 1
#define ARRAY_SIZE(a) 0
static int sset(struct net_device *ndev, int sset) {
    struct am65_cpsw_common *common = am65_ndev_to_common(ndev);
    switch (sset) {
    case ETH_SS_STATS: return AM65_CPSW_TX_SCHED_STATS(common) + AM65_CPSW_DMA_BUS_STATS(common);
    default: return 0;
    }
}
static char names[32][32]; static int nnames;
#define ethtool_puts(p, s) (snprintf(names[nnames++], 32, "%s", (s)))
#define ethtool_sprintf(p, ...) (snprintf(names[nnames++], 32, __VA_ARGS__))
static void strings(struct am65_cpsw_common *common) { u32 i; char **p = 0; (void)p; nnames = 0;
    @@STRINGS@@ }
static void stats(struct am65_cpsw_common *common, u64 *data) { u32 i; u64 sent; @@STATS@@ }
static bool xsk_tx(struct am65_cpsw_common *common, unsigned short qid) { @@XSK_TX@@ return tx; }
static int cbs_tc(struct am65_cpsw_common *common, int tc) {
@@CBS_TC@@
    return 0;
}
#define TC_MQPRIO_F_SHAPER 0x2          /* include/uapi/linux/pkt_sched.h */
#define TC_MQPRIO_SHAPER_DCB 0
#define TC_MQPRIO_SHAPER_BW_RATE 1
struct tc_mqprio_qopt_offload { u32 flags; int shaper; };
static int mqprio_shaper(struct net_device *ndev, struct am65_cpsw_common *common, struct tc_mqprio_qopt_offload *mqprio) {
    int ret = 0;
    @@MQPRIO_SHAPER@@
    return 0;
exit_put:
    return ret;
}
static struct am65_cpsw_tx_chn *xdp_chn(struct am65_cpsw_common *common, int cpu) { @@XDP_CHN@@ }
/* the external port's registers: PORTN_REG_CTL, PORT_VLAN, the DSCP map */
static u32 p2[0x100];
static bool dscp_map;
struct am65_cpsw_slave_port { char *port_base; struct am65_cpsw_common *common; };
#define am65_cpsw_port am65_cpsw_slave_port
static struct am65_cpsw_port ext = { (char *)p2, &the_common };
static int am65_cpsw_port_set_dscp_map(struct am65_cpsw_port *slave, u8 dscp, u8 pri) { @@SET_DSCP@@ }
static void am65_cpsw_port_enable_ip_dscp(struct am65_cpsw_port *slave) { @@ENABLE_IP_DSCP@@ }
static void strict_rx_pri(struct am65_cpsw_port *port) { @@STRICT_RX_PRI@@ }
#undef am65_cpsw_port
#define P2(off) p2[(off) / 4]
/* the receive priority of an untagged frame (TRM 12.3.1.4.6.2 items 2-4) */
static int rx_pri(bool ip, u8 dscp) {
    u32 ctl = P2(AM65_CPSW_PORTN_REG_CTL);
    if (ip && (ctl & (AM65_CPSW_PN_REG_CTL_DSCP_IPV4_EN | AM65_CPSW_PN_REG_CTL_DSCP_IPV6_EN)))
        return (P2(AM65_CPSW_PORTN_REG_DSCP_MAP + dscp / 8 * 4) >> (dscp % 8 * 4)) & 7;
    return (P2(AM65_CPSW_PORT_VLAN_REG_OFFSET) >> 13) & 7;
}
static int host_fifo(int pri) { return (p0[AM65_CPSW_P0_REG_TX_PRI_MAP / 4] >> (4 * pri)) & 7; }
#define REG(off) p0[(off) / 4]
#define R AM65_CPSW_PRIV_P0_RX_PTYPE_RROBIN
#define S AM65_CPSW_PRIV_TX_DMA_STRICT_BINS
#define L AM65_CPSW_PRIV_DMA_BUS_LEVELS
#define B AM65_CPSW_PRIV_TX_DMA_BINS_RESET
static int checks;
/* probe: the device tree, then the channels requested */
static int probe(void) {
    struct am65_cpsw_common *c = &the_common;
    memset(c, 0, sizeof(*c)); memset(tst_sched, 0, sizeof(tst_sched));
    c->dev = &the_dev; c->port_num = 1; c->ports = &the_port; c->rx_ch_num_flows = 8;
    memset(tpri, 0, sizeof(tpri)); memset(rpri, 0, sizeof(rpri));
    for (int i = 0; i < AM65_CPSW_MAX_QUEUES; i++) c->tx_chns[i].sched_bin = c->tx_chns[i].bus_level = -1;
    c->rx_chns.bus_level = -1;
    int ret = am65_cpsw_nuss_of_tx_dma(c);
    if (!ret) ret = am65_cpsw_nuss_init_tx_chns(c);
    return ret ? ret : am65_cpsw_nuss_init_rx_chns(c);
}
/* the bus levels ethtool -S shows equal the firmware's registers in the
 * model: the TX channels in their bins' order around the RX channel's level,
 * all distinct; or all 0 with the flag off */
static void levels_are(int n, int rx, int on) {
    struct am65_cpsw_common *c = &the_common; u64 d[64]; int seen[8] = {0};
    int base = 1 + n;  /* after the bins */
    assert(sset(0, ETH_SS_STATS) == base + 2 + n);
    strings(c); stats(c, d);
    assert(!strcmp(names[base], "dma_bus_levels_sent") && d[base] == 1);
    assert(!strcmp(names[base + 1], "rx_dma_bus_level_sent") && d[base + 1] == (u64)(on ? rx : 0));
    assert(rpri[16] == d[base + 1]); checks += 3;
    if (on) seen[rx]++;
    for (int i = 0; i < n; i++) {
        char want[32]; int rank = n - 1 - i;
        snprintf(want, sizeof(want), "tx%d_dma_bus_level_sent", i);
        assert(!strcmp(names[base + 2 + i], want));
        assert(d[base + 2 + i] == (u64)(on ? (rank < rx ? rank : rank + 1) : 0));
        assert(tpri[19 + i] == d[base + 2 + i]);
        if (on) seen[d[base + 2 + i]]++;
        checks += 3;
    }
    if (on) {
        for (int l = 0; l < 8; l++) { assert(seen[l] <= 1); checks++; }
        assert(d[base + 2 + n - 1] == 0 || rx == 0); checks++;  /* the highest TX channel at 0 */
    }
}
/* ethtool -S's bins sent equal the firmware's register in the model, the
 * highest channel in bin 0 */
static void bins_are(int n, int strict) {
    struct am65_cpsw_common *c = &the_common; u64 d[64]; int seen[4] = {0};
    assert(sset(0, ETH_SS_STATS) == (n + 1) + (n + 2));  /* the bins, then the bus levels */
    strings(c); stats(c, d);
    assert(nnames == 2 * n + 3 && !strcmp(names[0], "tx_dma_sched_bins_sent") && d[0] == 1);
    for (int i = 0; i < n; i++) {
        char want[32]; snprintf(want, sizeof(want), "tx%d_dma_sched_bin_sent", i);
        assert(!strcmp(names[1 + i], want));
        assert(d[1 + i] == (u64)(strict ? n - 1 - i : 0));
        assert(tst_sched[19 + i] == d[1 + i]);
        seen[d[1 + i]]++; checks += 3;
    }
    if (strict) for (int b = 0; b < n; b++) { assert(seen[b] == 1); checks++; }
}
int main(void) {
    struct am65_cpsw_common *c = &the_common; struct ethtool_channels ch; u64 d[64];
    q8_layout = true;

    /* 1. the ethcap device tree: strict from probe, no ethtool */
    dt.has_ch = true; dt.ch = 4; dt.strict = true; dt.fixed = true;
    requests = sched_requests = 0;
    assert(probe() == 0); checks++;
    assert(c->tx_ch_num == 4 && c->pf_tx_dma_strict_bins && !c->pf_p0_rx_ptype_rrobin); checks++;
    assert(sched_requests == 4 && requests == 5 && prio_requests == 0); checks++;  /* 4 TX, 1 RX */
    assert(get_priv(0) == S); checks++;
    bins_are(4, 1);
    for (unsigned i = 0; i < 0x100; i++) p0[i] = 0;
    REG(AM65_CPSW_P0_REG_TX_PRI_MAP) = 0x76543210; REG(AM65_CPSW_PORT_REG_RX_PRI_MAP) = 0x76543210;
    open_p0(c);
    assert(!(REG(AM65_CPSW_PORT_REG_PRI_CTL) & AM65_CPSW_PORT_REG_PRI_CTL_RX_PTYPE_RROBIN));
    assert(REG(AM65_CPSW_PORT_REG_RX_PRI_MAP) == 0x76543210);
    assert(REG(AM65_CPSW_P0_REG_TX_PRI_MAP) == 0x00007600); checks += 3;
    for (int pcp = 0; pcp < 8; pcp++)  /* class A strictly above every other header priority toward the host */
        if (pcp != 3) { u32 m = REG(AM65_CPSW_P0_REG_TX_PRI_MAP); assert(((m >> 12) & 7) > ((m >> (4 * pcp)) & 7)); checks++; }
    assert(xsk_tx(c, 3) && !xsk_tx(c, 2) && !xsk_tx(c, 1) && !xsk_tx(c, 0) && !xsk_tx(c, 7)); checks++;
    for (int cpu = 0; cpu < 4; cpu++) { assert(xdp_chn(c, cpu)->id == 0); checks++; }
    /* the external port at open: priority 2, DSCP on, every DSCP to 0; the
     * VLAN id and the other control bits kept */
    for (unsigned i = 0; i < 0x100; i++) p2[i] = 0x11111111;  /* a DSCP map left by dscp_map */
    P2(AM65_CPSW_PORT_VLAN_REG_OFFSET) = 0x002a; P2(AM65_CPSW_PORTN_REG_CTL) = 0x10000;
    strict_rx_pri(&ext);
    assert(P2(AM65_CPSW_PORT_VLAN_REG_OFFSET) == (0x002a | 2 << 13)); checks++;
    assert(P2(AM65_CPSW_PORTN_REG_CTL) == (0x10000 | AM65_CPSW_PN_REG_CTL_DSCP_IPV4_EN |
                                           AM65_CPSW_PN_REG_CTL_DSCP_IPV6_EN)); checks++;
    for (int dscp = 0; dscp < 64; dscp++) { assert(rx_pri(true, dscp) == 0); checks++; }
    assert(rx_pri(false, 0) == 2); checks++;
    /* toward the host: class A (PCP 3) > untagged non-IP control > untagged IP */
    assert(host_fifo(3) == 7 && host_fifo(rx_pri(false, 0)) == 6 && host_fifo(rx_pri(true, 46)) == 0); checks++;
    for (int pcp = 0; pcp < 8; pcp++)  /* no other priority ahead of untagged control */
        if (pcp != 3 && pcp != 2) { assert(host_fifo(pcp) == 0); checks++; }
    strict_rx_pri(&ext);  /* again: idempotent */
    assert(P2(AM65_CPSW_PORT_VLAN_REG_OFFSET) == (0x002a | 2 << 13)); checks++;
    /* with dscp_map the port priority goes back to 0, the map left to it */
    dscp_map = true; strict_rx_pri(&ext);
    assert(P2(AM65_CPSW_PORT_VLAN_REG_OFFSET) == 0x002a); checks++;
    dscp_map = false;

    /* 2. ethtool: refusals leave everything as it was */
    ch.rx_count = 8; ch.tx_count = 5;
    assert(set_channels(0, &ch) == -EINVAL && c->tx_ch_num == 4); checks++;
    assert(set_priv(0, R | S) == -EINVAL && get_priv(0) == S); checks++;
    the_ndev.num_tc = 4;
    assert(set_priv(0, 0) == -EBUSY && get_priv(0) == S); checks++;  /* mqprio installed */
    the_ndev.num_tc = 0;
    c->usage_count = 1;
    assert(set_priv(0, 0) == -EBUSY && set_channels(0, &ch) == -EBUSY); checks++;  /* a port up */
    c->usage_count = 0;
    bins_are(4, 1);

    /* 3. ethtool -L within four: requested again, each in its bin */
    ch.tx_count = 3; sched_requests = 0;
    assert(set_channels(0, &ch) == 0 && c->tx_ch_num == 3 && sched_requests == 3); checks++;
    bins_are(3, 1);
    ch.tx_count = 4; assert(set_channels(0, &ch) == 0); bins_are(4, 1);

    /* 4. suspend/resume: the channels removed and requested again */
    memset(tst_sched, 0, sizeof(tst_sched));  /* the firmware lost the context */
    assert(am65_cpsw_nuss_update_tx_rx_chns(c, c->tx_ch_num, c->rx_ch_num_flows) == 0); checks++;
    bins_are(4, 1);

    /* 5. the flag off at run time: requested again, every bin 0, as at reset */
    sched_requests = 0;
    assert(set_priv(0, 0) == 0 && get_priv(0) == 0 && sched_requests == 4); checks++;
    bins_are(4, 0);
    open_p0(c);
    assert(REG(AM65_CPSW_P0_REG_TX_PRI_MAP) == AM65_CPSW_P0_TX_PRI_MAP_RESET); checks++;
    /* strict off: the external port's priority back to 0 */
    P2(AM65_CPSW_PORT_VLAN_REG_OFFSET) = 0x002a | 2 << 13; strict_rx_pri(&ext);
    assert(P2(AM65_CPSW_PORT_VLAN_REG_OFFSET) == 0x002a && rx_pri(false, 0) == 0); checks++;
    assert(xsk_tx(c, 2) && xdp_chn(c, 1)->id == 1); checks++;
    /* eight channels allowed off; the flag then refused */
    ch.tx_count = 8; assert(set_channels(0, &ch) == 0 && c->tx_ch_num == 8); checks++;
    assert(set_priv(0, S) == -EINVAL && get_priv(0) == 0); checks++;
    ch.tx_count = 4; assert(set_channels(0, &ch) == 0);
    assert(set_priv(0, S) == 0 && get_priv(0) == S); checks++;
    bins_are(4, 1);

    /* 6. a firmware NACK of SCHED_PRIORITY: the request fails, nothing silent */
    fw_nack = 1; logged = 0; glue_err = probe_err = 0;
    assert(set_priv(0, 0) != 0 && logged > 0); checks++;
    assert(glue_err && strstr(glue_err, FW_REFUSAL)); checks++;  /* the glue names the firmware */
    assert(probe_err && !strstr(probe_err, "refused") && !strstr(probe_err, "bin")); checks++;
    /* restored the previous state, still unable to set a bin: no channel claims one */
    stats(c, d); assert(d[0] == 0); checks++;
    assert(get_priv(0) == S); checks++;
    /* rrobin on with strict off, refused by the firmware: rrobin stays off,
     * never strict bins with a round robin host port */
    assert(set_priv(0, R) != 0 && get_priv(0) == S && !c->pf_p0_rx_ptype_rrobin); checks++;
    open_p0(c);
    assert(!(REG(AM65_CPSW_PORT_REG_PRI_CTL) & AM65_CPSW_PORT_REG_PRI_CTL_RX_PTYPE_RROBIN)); checks++;
    assert(probe() != 0); checks++;  /* the strict device tree: the probe fails */
    fw_nack = 0;
    /* a successful change still sets rrobin once the bins hold */
    assert(probe() == 0 && set_priv(0, R) == 0 && get_priv(0) == R && c->pf_p0_rx_ptype_rrobin); checks++;
    assert(set_priv(0, S) == 0 && get_priv(0) == S); checks++;

    /* 7. no strict device tree: no bin ever sent, the reset behaviour */
    dt.has_ch = false; dt.strict = false; dt.fixed = false;
    requests = sched_requests = 0;
    assert(probe() == 0 && c->tx_ch_num == AM65_CPSW_DEFAULT_TX_CHNS && c->pf_p0_rx_ptype_rrobin &&
           !c->pf_tx_dma_strict_bins && requests == 9 && sched_requests == 0 && prio_requests == 0); checks++;
    stats(c, d); assert(d[0] == 0); checks++;
    for (int i = 0; i < 8; i++) { assert(tst_sched[19 + i] == 0 && d[1 + i] == 0); checks++; }
    assert(get_priv(0) == R); checks++;

    /* 8. inconsistent device trees refused at probe */
    dt.has_ch = true; dt.ch = 8; dt.strict = true; dt.fixed = true; assert(probe() == -EINVAL); checks++;
    dt.ch = 4; dt.fixed = false; assert(probe() == -EINVAL); checks++;
    dt.ch = 9; dt.strict = false; assert(probe() == -EINVAL); checks++;
    dt.ch = 0; assert(probe() == -EINVAL); checks++;

    /* 9. the glue refuses a bin past 3 before it asks the firmware, and does
     * not call that a firmware refusal */
    struct k3_udma_glue_tx_channel_cfg bad = { true, 4, false, 0 };
    requests = 0; glue_err = 0;
    assert(IS_ERR(k3_udma_glue_request_tx_chn(&the_dev, "tx0", &bad)) && requests == 0); checks++;
    assert(!glue_err || !strstr(glue_err, FW_REFUSAL)); checks++;

    /* 10. the ethcap device tree: every DMA channel on a bus level of its
     * own, tx3 0, rx 1, tx2 2, tx1 3, tx0 4 */
    dt.has_ch = true; dt.ch = 4; dt.strict = true; dt.fixed = true; dt.levels = true; dt.has_rx = true; dt.rx = 1;
    prio_requests = 0;
    assert(probe() == 0 && get_priv(0) == (S | L) && prio_requests == 5); checks++;
    bins_are(4, 1); levels_are(4, 1, 1);
    assert(tpri[22] == 0 && rpri[16] == 1 && tpri[21] == 2 && tpri[20] == 3 && tpri[19] == 4); checks++;
    dt.has_rx = false; assert(probe() == 0); levels_are(4, 1, 1);  /* the RX level defaults to 1 */
    for (u32 rx = 0; rx < 8; rx++)  /* any RX level, any TX count: no level shared */
        for (u32 n = 1; n <= 4; n++) {
            dt.has_rx = true; dt.rx = rx; dt.ch = n;
            assert(probe() == 0); levels_are(n, rx, 1); bins_are(n, 1);
        }
    dt.ch = 4; dt.rx = 1; assert(probe() == 0);
    /* ethtool -L: the levels follow the channels */
    ch.rx_count = 8; ch.tx_count = 3; assert(set_channels(0, &ch) == 0); levels_are(3, 1, 1);
    ch.tx_count = 4; assert(set_channels(0, &ch) == 0); levels_are(4, 1, 1);
    /* the flag: refused without strict bins; off sets every level back to 0 */
    assert(set_priv(0, L) == -EINVAL && get_priv(0) == (S | L)); checks++;
    prio_requests = 0;
    assert(set_priv(0, S) == 0 && get_priv(0) == S && prio_requests == 5); checks++;
    levels_are(4, 1, 0); bins_are(4, 1);
    assert(set_priv(0, S | L) == 0 && get_priv(0) == (S | L)); checks++;
    levels_are(4, 1, 1);
    assert(set_priv(0, 0) == 0 && get_priv(0) == 0); checks++;
    levels_are(4, 1, 0); bins_are(4, 0);
    assert(set_priv(0, S | L) == 0); levels_are(4, 1, 1);
    /* suspend/resume: the levels again */
    memset(tpri, 0, sizeof(tpri)); memset(rpri, 0, sizeof(rpri));
    assert(am65_cpsw_nuss_update_tx_rx_chns(c, c->tx_ch_num, c->rx_ch_num_flows) == 0); checks++;
    levels_are(4, 1, 1);
    /* the firmware refuses PRIORITY_VALID: the request fails, the glue names
     * the refusal, the flags stay; with the ethcap tree the probe fails */
    fw_nack_prio = 1; logged = 0; glue_err = 0;
    assert(set_priv(0, S) != 0 && get_priv(0) == (S | L) && !c->pf_p0_rx_ptype_rrobin); checks++;
    assert(glue_err && strstr(glue_err, FW_LEVEL_REFUSAL)); checks++;
    assert(probe() != 0); checks++;
    fw_nack_prio = 0;
    /* device trees refused at probe */
    dt.rx = 8; assert(probe() == -EINVAL); checks++;
    dt.rx = 1; dt.strict = false; assert(probe() == -EINVAL); checks++;  /* levels without strict bins */
    dt.strict = true;
    /* a strict tree without the property: no level ever sent, all at 0 */
    dt.levels = false; dt.has_rx = false; prio_requests = 0;
    assert(probe() == 0 && get_priv(0) == S && prio_requests == 0); checks++;
    stats(c, d); assert(d[5] == 0 && d[6] == 0); checks++;
    for (int i = 0; i < 4; i++) { assert(tpri[19 + i] == 0 && d[7 + i] == 0); checks++; }
    assert(rpri[16] == 0); checks++;
    assert(set_priv(0, S | L) == 0); levels_are(4, 1, 1);  /* at run time */

    /* 12. tx-dma-bins-reset (ethcap 0034, a bench A/B of the bins alone):
     * the strict layout kept (4 channels, FIFOs 4-7, class A first toward
     * the host, the bus levels), every channel sent bin 0 as at reset;
     * refused without strict bins; off again: bins 3 2 1 0 */
    assert(set_priv(0, B) == -EINVAL && get_priv(0) == (S | L)); checks++;
    sched_requests = 0;
    assert(set_priv(0, S | L | B) == 0 && get_priv(0) == (S | L | B) && sched_requests == 4); checks++;
    bins_are(4, 0); levels_are(4, 1, 1);
    assert(c->tx_ch_num == 4 && am65_cpsw_strict_prio(c)); checks++;
    open_p0(c);
    assert(REG(AM65_CPSW_P0_REG_TX_PRI_MAP) == 0x00007600); checks++;
    for (int cpu = 0; cpu < 4; cpu++) { assert(xdp_chn(c, cpu)->id == 0); checks++; }
    assert(set_priv(0, S | B) == 0 && get_priv(0) == (S | B)); checks++;   /* bins reset, levels off */
    bins_are(4, 0); levels_are(4, 1, 0);
    assert(set_priv(0, S | L) == 0 && get_priv(0) == (S | L)); checks++;
    bins_are(4, 1); levels_are(4, 1, 1);
    /* a NACK of the reset bins: refused, the flags as before */
    fw_nack = 1;
    assert(set_priv(0, S | L | B) != 0 && get_priv(0) == (S | L)); checks++;
    fw_nack = 0;
    assert(probe() == 0 && set_priv(0, S | L) == 0 && get_priv(0) == (S | L)); bins_are(4, 1);   /* this tree: levels at run time */

    /* 13. XDP transmit (ethcap 0033): under strict priority every CPU's on
     * channel 0, the lowest bin, for any channel count; otherwise the CPU's
     * channel among those that exist */
    for (int n = 1; n <= 8; n++)
        for (int cpu = 0; cpu < 8; cpu++) {
            c->tx_ch_num = n;
            c->pf_tx_dma_strict_bins = n <= 4;
            struct am65_cpsw_tx_chn *t = xdp_chn(c, cpu);
            assert(t >= c->tx_chns && t < c->tx_chns + n); checks++;
            assert(t - c->tx_chns == (n <= 4 ? 0 : cpu % n)); checks++;
            c->pf_tx_dma_strict_bins = false;
            t = xdp_chn(c, cpu);
            assert(t - c->tx_chns == cpu % n); checks++;
        }
    assert(probe() == 0);

    /* 14. CBS on class A only: with Q8 and strict priority tc 3 (FIFO 7) and no
     * other class; Q8 without strict, tc 7; and the mqprio bw_rlimit shaper
     * refused under strict priority, kept otherwise */
    assert(probe() == 0 && am65_cpsw_strict_prio(c));
    for (int tc = 0; tc < 8; tc++) { assert(cbs_tc(c, tc) == (tc == 3 ? 0 : -EOPNOTSUPP)); checks++; }
    struct tc_mqprio_qopt_offload mq = { TC_MQPRIO_F_SHAPER, TC_MQPRIO_SHAPER_BW_RATE };
    assert(mqprio_shaper(&the_ndev, c, &mq) == -EOPNOTSUPP); checks++;
    mq.flags = 0; assert(mqprio_shaper(&the_ndev, c, &mq) == 0); checks++;
    mq.flags = TC_MQPRIO_F_SHAPER; mq.shaper = TC_MQPRIO_SHAPER_DCB; assert(mqprio_shaper(&the_ndev, c, &mq) == 0); checks++;
    assert(set_priv(0, 0) == 0 && !am65_cpsw_strict_prio(c));
    for (int tc = 0; tc < 8; tc++) { assert(cbs_tc(c, tc) == (tc == 7 ? 0 : -EOPNOTSUPP)); checks++; }
    mq.shaper = TC_MQPRIO_SHAPER_BW_RATE; assert(mqprio_shaper(&the_ndev, c, &mq) == 0); checks++;
    q8_layout = false;
    for (int tc = 0; tc < 8; tc++) { assert(cbs_tc(c, tc) == 0); checks++; }   /* not Q8: upstream's rules */
    q8_layout = true;
    assert(probe() == 0 && set_priv(0, S | L) == 0);

    /* 15. ethtool -L under an mqprio (ethcap 0036): fewer TX channels than
     * its classes use refused before any channel is released, so class A's
     * tc 3 stays on channel 3; a count that keeps every class, or no mqprio,
     * goes on as before */
    assert(probe() == 0 && set_priv(0, S | L) == 0);
    the_ndev.num_tc = 4;   /* the strict layout: 1@0 1@1 1@2 1@3 */
    for (int tc = 0; tc < 4; tc++) { the_ndev.tc_to_txq[tc].offset = tc; the_ndev.tc_to_txq[tc].count = 1; }
    ch.rx_count = 8; ch.tx_count = 3; sched_requests = 0;
    assert(set_channels(0, &ch) == -EBUSY && c->tx_ch_num == 4 && sched_requests == 0); checks++;
    bins_are(4, 1);
    ch.tx_count = 4; assert(set_channels(0, &ch) == 0 && c->tx_ch_num == 4); checks++;
    the_ndev.num_tc = 3;   /* 1@0 1@1 1@2 */
    ch.tx_count = 3; assert(set_channels(0, &ch) == 0 && c->tx_ch_num == 3); checks++;
    ch.tx_count = 2; assert(set_channels(0, &ch) == -EBUSY && c->tx_ch_num == 3); checks++;
    the_ndev.num_tc = 0;
    ch.tx_count = 2; assert(set_channels(0, &ch) == 0 && c->tx_ch_num == 2); checks++;
    memset(the_ndev.tc_to_txq, 0, sizeof(the_ndev.tc_to_txq));
    assert(probe() == 0 && set_priv(0, S | L) == 0);

    /* 11. the glue refuses a level past 7 before it asks the firmware */
    struct k3_udma_glue_tx_channel_cfg badl = { false, 0, true, 8 };
    struct k3_udma_glue_rx_channel_cfg badr = { 1, true, 8 };
    requests = 0; glue_err = 0;
    assert(IS_ERR(k3_udma_glue_request_tx_chn(&the_dev, "tx0", &badl)) && requests == 0); checks++;
    assert(IS_ERR(k3_udma_glue_request_rx_chn(&the_dev, "rx", &badr)) && requests == 0); checks++;
    assert(!glue_err); checks++;

    printf("PASS strict TX DMA priority, driver code: %d checks; device tree at probe (4 TX channels, bins 3,2,1,0 sent "
           "with SCHED_PRIORITY_VALID at channel request, host port fixed priority, P0_TX_PRI_MAP 0x00007600, external "
           "port priority 2 with an all-zero DSCP map: class A > untagged control > IP toward the host); ethtool "
           "flag shown/changed with re-request, refusals (>4 TX, rrobin on, mqprio, port up), ethtool -S bins sent equal "
           "to the firmware model; bins again after ethtool -L and resume; off = all bins 0; firmware NACK fails loudly, "
           "named by the glue as the firmware's, rrobin kept off after a refused change; "
           "without the device tree no bin sent; bad device trees refused; AF_XDP TX on channel 3 only, XDP_TX on 0; "
           "bus levels: tx3 0, rx 1, tx2 2, tx1 3, tx0 4 sent with PRIORITY_VALID, every RX level and TX count "
           "without a shared level, flag needs strict bins, off = all levels 0, again after ethtool -L and resume, "
           "a firmware refusal named and fatal at probe, none sent without the property; tx-dma-bins-reset: every bin 0 "
           "with the strict layout kept, refused without strict bins; XDP transmit on an existing channel for 1-8 "
           "channels and 8 CPUs, channel 0 under strict priority, through one helper on all three XDP paths; CBS "
           "accepted on class A's tc 3 only, the mqprio rate shaper refused under strict; the port priority set again "
           "after a devlink switch-mode change, in both modes; ethtool -L below an mqprio's classes refused before "
           "any channel is released, class A kept on channel 3\n",
           checks);
    return 0;
}
'''
cfg_tail = cfg_tx[cfg_tx.index('\treq.valid_params ='):]
cfg_rx_tail = cfg_rx[cfg_rx.index('\tif (rx_chn->rx_prio_valid) {'):]
parts = dict(DEFINES=defines, CFG_TX_TAIL=cfg_tail, RANGE=range_check, COPY_CFG=copy_cfg, STRICT_GETTER=strict_getter,
             OF_TX_DMA=of_tx_dma, INIT_BINS=init_bins, UPDATE=update, PTYPE_BODY=ptype, P0_MAP=p0_map,
             SET_CHANNELS=set_channels, ANY_MQPRIO=any_mqprio, SET_PRIV=set_priv, GET_PRIV=get_priv, STRINGS=strings,
             STATS=stats, XSK_TX=xsk_tx, XDP_CHN=xdp_chn, CFG_RX_TAIL=cfg_rx_tail, RX_RANGE=rx_range,
             RX_COPY=rx_copy, INIT_RX_LEVELS=init_rx_levels, TX_BUS_LEVEL=tx_bus_level, LEVELS_OK=levels_ok,
             SET_DSCP=set_dscp, ENABLE_IP_DSCP=enable_ip_dscp, STRICT_RX_PRI=strict_rx_pri, CBS_TC=cbs_tc,
             MQPRIO_SHAPER=mqprio_shaper, MQPRIO_FITS=mqprio_fits, CHNS_READY=chns_ready)
for key, value in parts.items():
    code = code.replace('@@' + key + '@@', value)
out = Path(tempfile.mkdtemp(prefix='cpsw-strict-'))  # compiler fixture kept
(out / 'test.c').write_text(code)
cc = subprocess.run(['cc', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter', '-Wno-unused-function',
                     '-Wno-sign-compare',  # as the kernel's W=1
                     str(out / 'test.c'), '-o', str(out / 'test')], capture_output=True, text=True)
if cc.returncode:
    print(cc.stderr[-3000:])
    fail(f'compiling the extracted driver statements ({out})')
run = subprocess.run([str(out / 'test')], capture_output=True, text=True)
print(run.stdout.strip() or run.stderr.strip())
sys.exit(run.returncode)
