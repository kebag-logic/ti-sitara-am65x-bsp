#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
"""The CPSW receive port check, compiled from the patched driver, and its drop paths.

Usage: test-cpsw-rx-port.py KERNEL_DIR
Every 16-bit source tag must give the port its low byte names, or none. The page-pool path must drop a frame
without a port by counting it and posting its page again, with no allocation; the zero-copy path must return the
buffer. Requires a host C compiler. KERNEL_DIR has the BSP ethcap patches applied. No board.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

source = (Path(sys.argv[1]) / "drivers/net/ethernet/ti/am65-cpsw-nuss.c").read_text()


def block(text, start, opening="{"):
    """The text from START to the brace closing the first one after it."""
    at = text.index(start)
    depth = 0
    for i in range(text.index(opening, at), len(text)):
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        if depth == 0:
            return text[at:i + 1]
    raise ValueError(start)


decoder = block(source, "static struct am65_cpsw_port *am65_cpsw_rx_port(")
packets = block(source, "static int am65_cpsw_nuss_rx_packets(")
page_drop = block(packets, "if (unlikely(!port)) {")
requeue = packets[packets.index("requeue:"):].replace("requeue:", "", 1).rsplit("return ret;", 1)[0]
xsk_drop = block(source, "if (unlikely(!port || port->ndev != xsk_ndev)) {")

program = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
typedef unsigned int u32;
typedef unsigned long long u64;
#define unlikely(x) (x)
#define WARN_ON(x) (x)
struct net_device { struct { u64 rx_errors, rx_dropped; } stats; };
struct am65_cpsw_port { struct net_device *ndev; u32 port_id; };
struct am65_cpsw_common { int port_num; struct am65_cpsw_port ports[2]; struct net_device *dma_ndev; };
struct cppi5_host_desc_t { u32 hdr; };
struct page { int posted, put; };
struct xdp_buff { int freed; };
struct am65_cpsw_rx_flow { struct am65_cpsw_common *common; u32 id; u64 zc_rx_dropped, rx_bad_port; };
static int push_fails;
static void cppi5_desc_get_tags_ids(u32 *hdr, u32 *src, u32 *dst) { (void)dst; *src = *hdr; }
static struct am65_cpsw_port *am65_common_get_port(struct am65_cpsw_common *c, u32 id)
{
	assert(id >= 1 && id <= (u32)c->port_num);
	return &c->ports[id - 1];
}
static int am65_cpsw_nuss_rx_push(struct am65_cpsw_common *c, struct page *p, u32 flow)
{
	(void)c; (void)flow;
	if (push_fails) return -1;
	p->posted++;
	return 0;
}
static void am65_cpsw_put_page(struct am65_cpsw_rx_flow *f, struct page *p, int direct) { (void)f; (void)direct; p->put++; }
static void xsk_buff_free(struct xdp_buff *x) { x->freed++; }
""" + decoder + r"""
static void page_path(struct am65_cpsw_rx_flow *flow, struct cppi5_host_desc_t *desc_rx, struct page *page)
{
	struct am65_cpsw_common *common = flow->common;
	struct am65_cpsw_port *port = am65_cpsw_rx_port(common, desc_rx);
	struct net_device *ndev;
	struct page *new_page;
	u32 flow_idx = flow->id;
	int ret = 0;
	(void)flow_idx;
""" + page_drop + r"""
	assert(!"a frame without a port went on");
requeue:
""" + requeue + r"""
}
static void xsk_path(struct am65_cpsw_rx_flow *flow, struct cppi5_host_desc_t *desc_rx, struct xdp_buff *xdp,
		     struct net_device *xsk_ndev)
{
	struct am65_cpsw_port *port = am65_cpsw_rx_port(flow->common, desc_rx);
	for (int once = 0; once < 1; once++) {
""" + xsk_drop + r"""
		assert(!"a frame without this port went on");
	}
}
int main(void)
{
	struct net_device dma = {0}, dev[2] = {{{0}}};
	struct am65_cpsw_common c = { .port_num = 2, .dma_ndev = &dma };
	for (int both = 0; both < 2; both++) {
		c.ports[0] = (struct am65_cpsw_port){ both ? &dev[0] : NULL, 1 };
		c.ports[1] = (struct am65_cpsw_port){ &dev[1], 2 };
		for (u32 tag = 0; tag < 0x10000; tag++) {
			struct cppi5_host_desc_t d = { tag };
			u32 id = tag & 0xff;
			struct am65_cpsw_port *want = id == 2 || (id == 1 && both) ? &c.ports[id - 1] : NULL;
			assert(am65_cpsw_rx_port(&c, &d) == want);
		}
	}
	for (push_fails = 0; push_fails < 2; push_fails++) {
		struct am65_cpsw_rx_flow f = { .common = &c };
		struct cppi5_host_desc_t d = { 0xab00 };
		struct page p = {0};
		memset(&dma, 0, sizeof(dma));
		page_path(&f, &d, &p);
		assert(f.rx_bad_port == 1 && f.zc_rx_dropped == 0 && dma.stats.rx_dropped == 0);
		assert(p.posted == !push_fails && p.put == push_fails);
		assert(dma.stats.rx_errors == (u64)push_fails);
	}
	struct am65_cpsw_rx_flow f = { .common = &c };
	u32 tags[] = { 0x8100, 0x0003, 0x0001 };	/* no port, past the ports, another port's frame */
	for (int i = 0; i < 3; i++) {
		struct cppi5_host_desc_t d = { tags[i] };
		struct xdp_buff x = {0};
		xsk_path(&f, &d, &x, &dev[1]);
		assert(x.freed == 1 && f.zc_rx_dropped == (u64)i + 1);
	}
	puts("CPSW receive port: PASS (131072 tags, 5 drops)");
	return 0;
}
"""
with tempfile.TemporaryDirectory() as tmp:
    c, exe = Path(tmp, "port.c"), Path(tmp, "port")
    c.write_text(program)
    subprocess.run([os.environ.get("CC", "cc"), "-std=gnu11", "-Wall", "-o", exe, c], check=True)
    raise SystemExit(subprocess.run([exe]).returncode)
