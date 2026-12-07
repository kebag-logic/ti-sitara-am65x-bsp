#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The kernel's NETDEV_CMD_NAPI_GET dump, with ethcap 0023: every NAPI ID once.

0023 gives each CPSW TX channel's NAPI an ID. The CPSW's NAPIs have no config, so each is added at the head of the
device's NAPI list and takes its ID when it is enabled (TX channels added first, RX flows enabled first), and a
restarted queue takes a new ID where it stands. The dump must still put every valid ID in once, in descending order,
with no warning, also when it is split across messages (the fill fails with -EMSGSIZE and the dump resumes from the
cursor).

This compiles netdev_nl_napi_dump_one() unchanged from <kernel>/net/core/netdev-genl.c against a stub device whose
list is given in order, and checks the IDs it emits for the driver's order, queue restarts, a down/up, random list
orders and every split.
    test-napi-dump.py <kernel tree with the Ethernet Cap patches applied>
"""
from pathlib import Path
import random
import subprocess
import sys
import tempfile

kernel = Path(sys.argv[1])
net = (kernel/'net/core/netdev-genl.c').read_text()
start = net.index('static int\nnetdev_nl_napi_dump_one')
dump_one = net[start:net.index('\n}\n', start) + 3]

# the driver's order, as the test models it: TX channels' NAPIs added before RX flows', RX flows enabled first
drv = (kernel/'drivers/net/ethernet/ti/am65-cpsw-nuss.c').read_text()
assert drv.index('ret = am65_cpsw_nuss_init_tx_chns(common);') < drv.index('ret = am65_cpsw_nuss_init_rx_chns(common);')
assert drv.index('ret = am65_cpsw_create_rxqs(common);') < drv.index('ret = am65_cpsw_create_txqs(common);')
assert 'netif_napi_add(common->dma_ndev, &tx_chn->napi_tx,' in drv, 'not the TX NAPI ID patch (0023)'

src = r'''
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
struct napi_struct { unsigned int napi_id; struct napi_struct *next; };
struct net_device { int up; struct napi_struct *napi_list; };
struct sk_buff { int unused; };
struct genl_info { int unused; };
struct netdev_nl_dump_ctx { unsigned int napi_id; };
#define list_for_each_entry(x, list, member) for (x = *(list); x; x = x->next)
#define napi_id_valid(i) ((i) >= 512)
#define WARN_ON_ONCE(cond) ((cond) ? (printf(" WARN"), 1) : 0)
static int budget, used;
/* one message holds <budget> NAPIs (0: all) */
static int netdev_nl_napi_fill_one(struct sk_buff *rsp, struct napi_struct *napi, const struct genl_info *info)
{
	(void)rsp; (void)info;
	if (budget && used == budget)
		return -EMSGSIZE;
	used++;
	printf(" %u", napi->napi_id);
	return 0;
}
''' + dump_one + r'''
/* dump-loop <budget> <up> <ID of the list's 1st NAPI> ...: the IDs, a "|" after each message */
int main(int argc, char **argv)
{
	static struct napi_struct n[256];
	struct net_device d = { .up = atoi(argv[2]) };
	struct napi_struct **tail = &d.napi_list;
	struct netdev_nl_dump_ctx ctx = { 0 };
	int i, rc, msgs;

	budget = atoi(argv[1]);
	for (i = 3; i < argc; i++) {
		n[i].napi_id = strtoul(argv[i], NULL, 0);
		*tail = &n[i];
		tail = &n[i].next;
	}
	for (msgs = 0; msgs < 300; msgs++) {
		used = 0;
		rc = netdev_nl_napi_dump_one(&d, NULL, NULL, &ctx);
		printf(" |");
		if (!rc)
			break;
		if (rc != -EMSGSIZE || !used) {
			printf(" rc %d\n", rc);
			return 1;
		}
	}
	puts("");
	return 0;
}
'''
work = Path(tempfile.mkdtemp(prefix='napi-dump-'))
(work/'dump.c').write_text(src)
subprocess.run(['cc', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-O2', str(work/'dump.c'), '-o', str(work/'dump-loop')],
               check=True)

fails = 0
checks = 0


def dump(order, budget, up=1):
    r = subprocess.run([str(work/'dump-loop'), str(budget), str(up), *map(str, order)],
                       capture_output=True, text=True, check=True)
    return r.stdout


def check(name, order, up=1, quiet=False):
    """Every split of the dump of a device whose NAPI list is <order> (IDs, head first)."""
    global fails, checks
    want = sorted({i for i in order if i >= 512}, reverse=True) if up else []
    for budget in range(len(want) + 1):
        out = dump(order, budget, up)
        got = [int(t) for t in out.split() if t.isdigit()]
        bad = []
        if 'WARN' in out:
            bad.append('a warning')
        if got != want:
            bad.append(f'IDs {got}, want {want}')
        checks += 1
        if bad:
            fails += 1
            what = 'one message' if budget == 0 else f'{budget} a message'
            print(f'FAIL {name}, {what}: ' + ', '.join(bad))
            return
    if not quiet:
        print(f'ok {name}: {len(want)} IDs, each once, descending, in one message and every split')


class Napi:
    def __init__(self, name):
        self.name = name
        self.id = 0


class Dev:
    """A device's NAPI list as the kernel keeps it for NAPIs without a config (netif_napi_dev_list_add: at the
    head), and the IDs napi_enable gives (the next one each time)."""
    def __init__(self, next_id=512):
        self.list = []
        self.next_id = next_id

    def add(self, n):
        self.list.insert(0, n)

    def enable(self, n):
        n.id = self.next_id
        self.next_id += 1

    def disable(self, n):
        n.id = 0

    def order(self):
        return [n.id for n in self.list]


d = Dev()
tx = [Napi(f'tx{i}') for i in range(8)]
rx = [Napi(f'rx{i}') for i in range(8)]
for n in tx + rx:
    d.add(n)
for n in rx + tx:
    d.enable(n)
check("the driver's order: TX added first, RX enabled first", d.order())

for n in (tx[3], rx[5], tx[0]):
    d.disable(n)
    d.enable(n)
check('TX 3, RX 5 and TX 0 restarted (each a new ID where it stands)', d.order())

d.disable(tx[6])
check('TX 6 disabled (no ID: not dumped)', d.order())
d.enable(tx[6])

for n in rx + tx:
    d.disable(n)
for n in rx + tx:
    d.enable(n)
check('down and up again (all new IDs)', d.order())
check('the device down (nothing dumped)', d.order(), up=0)
check('one NAPI', [600])
check('no valid ID', [0, 7, 511])

rng = random.Random(0x0023)
for k in range(200):
    ids = rng.sample(range(512, 900), rng.randint(1, 24)) + [0] * rng.randint(0, 3)
    rng.shuffle(ids)
    before = fails
    check(f'random list order {k}', ids, quiet=True)
    if fails > before:
        break
else:
    print('ok 200 random list orders, every split of each')

print(f'{"PASS" if not fails else "FAIL"} test-napi-dump: {checks - fails} of {checks} dumps ok')
sys.exit(1 if fails else 0)
