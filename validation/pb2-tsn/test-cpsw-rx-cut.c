// SPDX-License-Identifier: GPL-2.0
/*
 * test-cpsw-rx-cut.py builds this around extracted.h, cut from the kernel tree it is given: the CPSW driver's receive
 * code, on a model of one RX flow.
 *
 * The model: a free-descriptor ring the driver posts to, and a completion ring the DMA returns to. The DMA rewrites a
 * returned descriptor's header, as the board's does:
 *   - a whole frame: type host, EPIB, 4 protocol words, the length; the source port; the protocol words themselves;
 *   - a frame the teardown cut short: 0x600000b0, the header a board's panic shows (type host, EPIB, NO protocol
 *     words, 176 bytes), no source port, and the protocol words as they were (zero, or the last frame's).
 * Then the teardown marker. Every buffer is a page or an AF_XDP buffer with its state, so one that is lost, given back
 * twice, given back to the wrong owner, or not there at all (the panic) fails its case. Each case is a child process.
 *
 * Exit 0 when every case holds; with --expect-fail, when every case with a cut frame fails and the others hold.
 */
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
typedef int32_t s32;
typedef u64 dma_addr_t;

#define BIT(n) (1UL << (n))
#define GENMASK(hi, lo) (((~0UL) << (lo)) & (~0UL >> (63 - (hi))))
#define ALIGN(x, a) (((x) + (a) - 1) & ~((typeof(x))(a) - 1))
#define __packed __attribute__((packed))
#define __aligned(n) __attribute__((aligned(n)))
#define likely(x) (x)
#define unlikely(x) (x)
#define fallthrough __attribute__((fallthrough))
#define READ_ONCE(x) (x)
#define WARN_ON(cond) ({ bool c_ = (cond); if (c_) warns++; c_; })
#define WARN_ONCE(cond, ...) ({ bool c_ = (cond); if (c_) { warns++; snprintf(warned, sizeof(warned), __VA_ARGS__); } c_; })
#define print_hex_dump(...) do { } while (0)
#define dev_dbg(dev, ...) do { } while (0)
#define dev_err(dev, ...) do { } while (0)
#define dev_info_ratelimited(dev, ...) do { infos++; } while (0)

#define FAIL(...) do { printf("    " __VA_ARGS__); printf("\n"); fflush(stdout); _exit(1); } while (0)
#define CHECK(cond) do { if (!(cond)) FAIL("line %d: %s", __LINE__, #cond); } while (0)

static int warns, infos, bad_unmaps;
static char warned[200];

#include "ti-cppi5.h"

/* buffers: 0 free, 1 the DMA's, 2 the stack's or the socket's */
struct page { int state; char data[4096]; };
struct xdp_buff { int state; void *data, *data_hard_start, *data_end; u32 size; };

#define N 8
static struct page pages[N];
static struct xdp_buff bufs[N];

/* what the driver's own structures hold of these */
struct device { int unused; };
struct napi_struct { int unused; };
struct bpf_prog { int unused; };
struct page_pool { int unused; };
struct net_device { struct { u64 rx_dropped, rx_errors; } stats; };
struct k3_cppi_desc_pool { int unused; };
struct k3_udma_glue_rx_channel { int unused; };
struct am65_cpsw_rx_flow;
struct am65_cpsw_rx_chn {
	struct device *dma_dev;
	struct k3_cppi_desc_pool *desc_pool;
	struct k3_udma_glue_rx_channel *rx_chn;
	struct am65_cpsw_rx_flow *flows;
};
struct xdp_rxq_info { int unused; };
struct am65_cpsw_port {
	struct net_device *ndev;
	u32 port_id;
	struct bpf_prog *xdp_prog;
	bool rx_ts_filter;
	struct xdp_rxq_info xdp_rxq[8];
};
struct am65_cpsw_common {
	struct device *dev;
	struct { u32 quirks; } pdata;
	struct am65_cpsw_rx_chn rx_chns;
	int tdown_complete;
	void *cpts;
};
struct am65_cpsw_rx_flow {
	struct am65_cpsw_common *common;
	u32 id;
	struct napi_struct napi_rx;
	struct page_pool *page_pool;
	void *xsk_pool;
	struct net_device *xsk_ndev;
	u32 xsk_posted;
	u64 zc_rx_packets, zc_rx_dropped;
};
struct am65_cpsw_ndev_priv { bool offload_fwd_mark; };
struct sk_buff { int protocol; };

#define PAGE_SIZE 4096
#define AM65_CPSW_HEADROOM 256
#define AM65_CPSW_MAX_PACKET_SIZE 2024
#define AM64_CPSW_QUIRK_DMA_RX_TDOWN_IRQ 1
#define DMA_FROM_DEVICE 2
enum { AM65_CPSW_XDP_PASS, AM65_CPSW_XDP_REDIRECT = 1, AM65_CPSW_XDP_CONSUMED = 2, AM65_CPSW_XDP_TX = 4 };
enum { XDP_ABORTED, XDP_DROP, XDP_PASS, XDP_TX, XDP_REDIRECT };

static struct device dev;
static struct net_device ndev;
static struct bpf_prog redirect;
static struct page_pool the_pool;
static struct k3_cppi_desc_pool desc_pool;
static struct am65_cpsw_rx_flow flows[8];
static struct am65_cpsw_port port = { .ndev = &ndev, .port_id = 1 };
static struct am65_cpsw_common common = {
	.dev = &dev, .pdata = { AM64_CPSW_QUIRK_DMA_RX_TDOWN_IRQ },
	.rx_chns = { .dma_dev = &dev, .desc_pool = &desc_pool, .flows = flows },
};

/* descriptors: 128 bytes each, a DMA address is the offset in the pool plus a base */
#define DESC_SIZE 128
#define DESC_BASE 0x1000
static u8 descs[N][DESC_SIZE] __attribute__((aligned(128)));
static bool desc_used[N];

static void *k3_cppi_desc_pool_alloc(struct k3_cppi_desc_pool *pool)
{
	for (int i = 0; i < N; i++)
		if (!desc_used[i]) {
			desc_used[i] = true;
			return descs[i];
		}
	return NULL;
}

static void k3_cppi_desc_pool_free(struct k3_cppi_desc_pool *pool, void *desc)
{
	int i = ((u8 *)desc - descs[0]) / DESC_SIZE;

	if (!desc_used[i])
		FAIL("descriptor %d freed twice", i);
	desc_used[i] = false;
}

static dma_addr_t k3_cppi_desc_pool_virt2dma(struct k3_cppi_desc_pool *pool, void *desc)
{
	return DESC_BASE + ((u8 *)desc - descs[0]);
}

static void *k3_cppi_desc_pool_dma2virt(struct k3_cppi_desc_pool *pool, dma_addr_t dma)
{
	return descs[0] + (dma - DESC_BASE);
}

/* the rings */
struct ring { dma_addr_t e[64]; int head, tail; };
static struct ring fdq, cq;

static int ring_pop(struct ring *r, dma_addr_t *dma)
{
	if (r->head == r->tail)
		return -ENODATA;
	*dma = r->e[r->head++];
	return 0;
}

static int k3_udma_glue_push_rx_chn(struct k3_udma_glue_rx_channel *chn, u32 flow, void *desc, dma_addr_t dma)
{
	fdq.e[fdq.tail++] = dma;
	return 0;
}

static int k3_udma_glue_pop_rx_chn(struct k3_udma_glue_rx_channel *chn, u32 flow, dma_addr_t *dma)
{
	return ring_pop(&cq, dma);
}

static void k3_udma_glue_rx_dma_to_cppi5_addr(struct k3_udma_glue_rx_channel *chn, dma_addr_t *addr) { }
static void k3_udma_glue_rx_cppi5_to_dma_addr(struct k3_udma_glue_rx_channel *chn, dma_addr_t *addr) { }
static void complete(int *done) { (*done)++; }

/* pages */
static void *page_address(struct page *page)
{
	if (!page)
		FAIL("no page in the descriptor (the panic)");
	return page->data;
}

static struct page *page_pool_dev_alloc_pages(struct page_pool *pool)
{
	for (int i = 0; i < N; i++)
		if (!pages[i].state) {
			pages[i].state = 2;
			return &pages[i];
		}
	return NULL;
}

static void page_pool_put_full_page(struct page_pool *pool, struct page *page, bool direct)
{
	if (!page)
		FAIL("no page in the descriptor given back (the panic)");
	if (pool != &the_pool)
		FAIL("a page given back to a flow without a page pool");
	if (!page->state)
		FAIL("page %d given back twice", (int)(page - pages));
	page->state = 0;
}

static dma_addr_t dma_map_single(struct device *d, void *p, size_t len, int dir)
{
	((struct page *)((char *)p - AM65_CPSW_HEADROOM - offsetof(struct page, data)))->state = 1;
	return (uintptr_t)p;
}

static void dma_unmap_single(struct device *d, dma_addr_t dma, size_t len, int dir)
{
	struct page *page = (void *)(uintptr_t)(dma - AM65_CPSW_HEADROOM - offsetof(struct page, data));

	/* the board does not notice this one: the driver goes on */
	if (page < pages || page >= pages + N || page->state != 1 || len != AM65_CPSW_MAX_PACKET_SIZE) {
		bad_unmaps++;
		return;
	}
	page->state = 2;
}

static int dma_mapping_error(struct device *d, dma_addr_t dma) { return 0; }

/* AF_XDP buffers */
static dma_addr_t xsk_buff_xdp_get_dma(struct xdp_buff *xdp) { return 0x100000 + (xdp - bufs) * 0x1000; }

static void xsk_buff_free(struct xdp_buff *xdp)
{
	if (xdp < bufs || xdp >= bufs + N)
		FAIL("no AF_XDP buffer in the descriptor given back");
	if (!xdp->state)
		FAIL("AF_XDP buffer %d given back twice", (int)(xdp - bufs));
	xdp->state = 0;
}

static void xsk_buff_set_size(struct xdp_buff *xdp, u32 size) { xdp->size = size; }
static void xsk_buff_dma_sync_for_cpu(struct xdp_buff *xdp) { }

/* frames that came up whole: their number, the last one's length, port and checksum word */
static struct { int n; u32 len, port, csum; } up;

static struct am65_cpsw_port *am65_common_get_port(struct am65_cpsw_common *c, u32 id)
{
	if (id != 1)
		FAIL("a frame from port %u", id);
	up.port = id;
	return &port;
}

static u32 bpf_prog_run_xdp(struct bpf_prog *prog, struct xdp_buff *xdp) { return XDP_REDIRECT; }
static void bpf_warn_invalid_xdp_action(struct net_device *d, struct bpf_prog *prog, u32 act) { }
static void trace_xdp_exception(struct net_device *d, struct bpf_prog *prog, u32 act) { }

static int xdp_do_redirect(struct net_device *d, struct xdp_buff *xdp, struct bpf_prog *prog)
{
	xdp->state = 2;
	up.n++;
	up.len = xdp->size;
	return 0;
}

static void am65_cpsw_xsk_rx_skb(struct am65_cpsw_rx_flow *f, struct am65_cpsw_port *p, struct xdp_buff *xdp, u32 csum)
{
	up.n++;
	up.len = xdp->size;
	up.csum = csum;
	xsk_buff_free(xdp);
}

static bool am65_cpsw_xsk_rx_xdp_tx(struct am65_cpsw_rx_flow *f, struct net_device *d, struct xdp_buff *xdp)
{
	return false;
}

static int am65_cpsw_run_xdp(struct am65_cpsw_rx_flow *f, struct am65_cpsw_port *p, struct xdp_buff *xdp, u32 *len)
{
	return AM65_CPSW_XDP_PASS;
}

static void xdp_init_buff(struct xdp_buff *xdp, u32 size, struct xdp_rxq_info *rxq) { }
static void xdp_prepare_buff(struct xdp_buff *xdp, void *start, int headroom, int len, bool meta) { }
static struct page *virt_to_head_page(void *p) { return NULL; }

static struct sk_buff the_skb;
static struct am65_cpsw_ndev_priv the_priv;

static struct sk_buff *am65_cpsw_build_skb(void *addr, struct net_device *d, unsigned int len, unsigned int headroom)
{
	return &the_skb;
}

static void *netdev_priv(struct net_device *d) { return &the_priv; }
static void am65_cpsw_nuss_set_offload_fwd_mark(struct sk_buff *skb, bool mark) { }
static void skb_put(struct sk_buff *skb, u32 len) { up.len = len; }
static void am65_cpts_rx_timestamp(void *cpts, u32 id, struct sk_buff *skb) { }
static void skb_mark_for_recycle(struct sk_buff *skb) { }
static int eth_type_trans(struct sk_buff *skb, struct net_device *d) { return 0; }
static void am65_cpsw_nuss_rx_csum(struct sk_buff *skb, u32 csum) { up.csum = csum; }
static void napi_gro_receive(struct napi_struct *napi, struct sk_buff *skb) { up.n++; }
static void dev_sw_netstats_rx_add(struct net_device *d, u32 len) { }
static bool netif_dormant(struct net_device *d) { return false; }

#include "extracted.h"

#define FLOW (&flows[2])
#define CUT_HEADER 0x600000b0u		/* the panic's */
#define POSTED 3

static void post(bool zc)
{
	if (zc) {
		for (int i = 0; i < N; i++)
			if (!bufs[i].state) {
				bufs[i].state = 1;
				CHECK(!am65_cpsw_xsk_rx_push(FLOW, &bufs[i]));
				FLOW->xsk_posted++;
				return;
			}
		FAIL("no AF_XDP buffer left");
	}
	CHECK(!am65_cpsw_nuss_rx_push(&common, page_pool_dev_alloc_pages(&the_pool), FLOW->id));
}

static void setup(bool zc, u32 stale)
{
	for (int i = 0; i < 8; i++)
		flows[i] = (struct am65_cpsw_rx_flow){ .common = &common, .id = i, .page_pool = &the_pool };
	/* the protocol words no one clears: the pool's memory, or the last frame's */
	for (int i = 0; i < N; i++)
		for (int w = 0; w < DESC_SIZE / 4; w++)
			((u32 *)descs[i])[w] = stale;
	if (zc) {
		FLOW->xsk_pool = &the_pool;
		FLOW->xsk_ndev = &ndev;
	}
	for (int i = 0; i < POSTED; i++)
		post(zc);
}

/* the DMA takes the next posted descriptor and returns it with a whole frame, or cut short */
static void dma_returns(bool whole, u32 len)
{
	struct cppi5_host_desc_t *desc;
	dma_addr_t dma;

	CHECK(!ring_pop(&fdq, &dma));
	desc = k3_cppi_desc_pool_dma2virt(&desc_pool, dma);
	if (whole) {
		desc->hdr.pkt_info0 = 0x60000000 | 4 << 22 | len;
		desc->hdr.src_dst_tag = 1 << 16;
		for (int w = 0; w < 4; w++)
			desc->epib[4 + w] = 0xc5000000 + w;
	} else {
		desc->hdr.pkt_info0 = CUT_HEADER;
		desc->hdr.src_dst_tag = 0;
	}
	cq.e[cq.tail++] = dma;
}

static void dma_teardown_marker(void) { cq.e[cq.tail++] = 1; }

/* one poll, as am65_cpsw_nuss_rx_poll() runs it */
static int poll(bool zc)
{
	int state, ret, n = 0;

	if (zc) {
		n = am65_cpsw_xsk_rx_packets(FLOW, 64, &state);
		while (FLOW->xsk_posted < POSTED)
			post(true);
		return n;
	}
	while (n < 64) {
		ret = am65_cpsw_nuss_rx_packets(FLOW, &state);
		if (ret)
			break;
		n++;
	}
	return n;
}

/* am65_cpsw_destroy_rxq(): the completion ring, then the free-descriptor ring; then nothing may be out any more */
static void stop_and_count(int with_the_stack)
{
	int used = 0, out = 0;
	dma_addr_t dma;

	while (!ring_pop(&cq, &dma))
		if (!(dma & 1))
			am65_cpsw_nuss_rx_cleanup(&common.rx_chns, dma);
	while (!ring_pop(&fdq, &dma))
		am65_cpsw_nuss_rx_cleanup(&common.rx_chns, dma);
	for (int i = 0; i < N; i++) {
		used += desc_used[i];
		CHECK(pages[i].state != 1 && bufs[i].state != 1);
		out += !!pages[i].state + !!bufs[i].state;
	}
	CHECK(!bad_unmaps);
	if (used || out != with_the_stack || FLOW->xsk_posted)
		FAIL("left over: %d descriptors, %d buffers (the stack has %d), %u counted as posted", used, out,
		     with_the_stack, FLOW->xsk_posted);
}

static int posted(void) { return fdq.tail - fdq.head; }

static void whole_frames(bool zc)
{
	setup(zc, 0);
	dma_returns(true, 300);
	dma_returns(true, 1200);
	poll(zc);
	CHECK(up.n == 2 && up.len == 1200 && up.port == 1 && up.csum == 0xc5000002);
	CHECK(posted() == POSTED && !warns && !infos);
	stop_and_count(zc ? 0 : 2);
}

/* the panic: the NAPI takes the cut frame, then the teardown marker */
static void cut_frame(bool zc, u32 stale)
{
	setup(zc, stale);
	dma_returns(true, 300);
	dma_returns(false, 0);
	dma_teardown_marker();
	poll(zc);
	CHECK(up.n == 1 && up.len == 300);
	CHECK(common.tdown_complete == 1);
	CHECK(posted() == POSTED && !warns && infos == 1);
	CHECK(FLOW->zc_rx_dropped == zc);
	stop_and_count(zc ? 0 : 1);
}

/* the NAPI was off first: the stop's own drain takes it */
static void cut_frame_drained(bool zc, u32 stale)
{
	setup(zc, stale);
	dma_returns(false, 0);
	dma_teardown_marker();
	stop_and_count(0);
	CHECK(!warns);
}

/* never, but it must not crash: a buffer of the other type goes back to its own owner, with a warning */
static void other_owner(bool zc)
{
	setup(!zc, 0);
	FLOW->xsk_pool = zc ? &the_pool : NULL;
	FLOW->xsk_ndev = &ndev;
	dma_returns(true, 300);
	if (zc) {
		int state;

		CHECK(am65_cpsw_xsk_rx_packets(FLOW, 64, &state) == 1);
	} else {
		poll(false);
	}
	CHECK(!up.n && warns == 1);
	CHECK(!strcmp(warned, zc ? "am65-cpsw: page buffer on zero-copy flow 2\n" :
				   "am65-cpsw: umem buffer on page-pool flow 2\n"));
	stop_and_count(0);
}

/* never either: a descriptor that names no owner frees nothing */
static void no_owner(bool zc)
{
	struct cppi5_host_desc_t *desc;

	setup(zc, 0);
	dma_returns(true, 300);
	desc = k3_cppi_desc_pool_dma2virt(&desc_pool, cq.e[cq.head]);
	memset(&desc->epib[8], 0, 16);
	poll(zc);
	CHECK(!up.n && warns == 2);
}

static void page_whole(void) { whole_frames(false); }
static void zc_whole(void) { whole_frames(true); }
static void page_cut(void) { cut_frame(false, 0); }
static void zc_cut(void) { cut_frame(true, 0); }
static void page_cut_stale(void) { cut_frame(false, 0xa5a5a5a5); }
static void zc_cut_stale(void) { cut_frame(true, 0xa5a5a5a5); }
static void page_drained(void) { cut_frame_drained(false, 0); }
static void zc_drained(void) { cut_frame_drained(true, 0); }
static void page_other(void) { other_owner(false); }
static void zc_other(void) { other_owner(true); }
static void page_no_owner(void) { no_owner(false); }
static void zc_no_owner(void) { no_owner(true); }

/* old: how the driver does in the case without ethcap 0044 */
static const struct { const char *name; void (*run)(void); enum { HOLDS, FAILS } old; } CASES[] = {
	{"page pool: whole frames", page_whole, HOLDS},
	{"zero-copy: whole frames", zc_whole, HOLDS},
	{"page pool: a frame cut short, then the teardown marker", page_cut, FAILS},
	{"zero-copy: a frame cut short, then the teardown marker (the panic)", zc_cut, FAILS},
	{"page pool: the same, stale protocol words", page_cut_stale, FAILS},
	{"zero-copy: the same, stale protocol words", zc_cut_stale, FAILS},
	{"page pool: a frame cut short, drained with the NAPI off", page_drained, FAILS},
	{"zero-copy: a frame cut short, drained with the NAPI off", zc_drained, FAILS},
	{"page pool: an AF_XDP buffer on the flow", page_other, FAILS},
	{"zero-copy: a page on the flow", zc_other, HOLDS},
	{"page pool: a descriptor that names no owner", page_no_owner, FAILS},
	{"zero-copy: a descriptor that names no owner", zc_no_owner, FAILS},
};

int main(int argc, char **argv)
{
	bool expect_fail = argc > 1 && !strcmp(argv[1], "--expect-fail");
	int wrong = 0;

	for (size_t i = 0; i < sizeof(CASES) / sizeof(CASES[0]); i++) {
		bool held, right;
		int status;
		pid_t pid;

		fflush(stdout);
		pid = fork();
		if (!pid) {
			CASES[i].run();
			_exit(0);
		}
		waitpid(pid, &status, 0);
		if (WIFSIGNALED(status))
			printf("    killed by signal %d\n", WTERMSIG(status));
		held = WIFEXITED(status) && !WEXITSTATUS(status);
		right = held == !(expect_fail && CASES[i].old == FAILS);
		wrong += !right;
		printf("%s %s%s\n", right ? "PASS" : "FAIL", CASES[i].name,
		       !expect_fail ? "" : held ? ": holds without 0044" : ": fails without 0044, as it must");
	}
	return !!wrong;
}
