// SPDX-License-Identifier: GPL-2.0
/* Qualification only. The next boot can read the old counter even when
 * the counter itself loses its epoch across reset. */
#include <linux/io.h>
#include <linux/module.h>
#include <linux/of_address.h>
#include <linux/reboot.h>
#include <asm/arch_timer.h>

static void __iomem *record;
static unsigned long long token, prior_token, prior_ticks;
module_param(token, ullong, 0400);
module_param(prior_token, ullong, 0400);
module_param(prior_ticks, ullong, 0400);

static int stamp(struct notifier_block *nb, unsigned long mode, void *cmd)
{
	u64 ticks = arch_timer_read_cntvct_el0();

	writeq(token, record);
	writeq(ticks, record + 8);
	writeq(~token, record + 16);
	writeq(~ticks, record + 24);
	readq(record + 24);
	return NOTIFY_DONE;
}

/* PSCI registers at priority 129 on PB2. */
static struct notifier_block handler = { .notifier_call = stamp, .priority = 130 };

static int __init start(void)
{
	struct device_node *node;
	int ret;

	if (!token)
		return -EINVAL;
	node = of_find_compatible_node(NULL, NULL, "kebag-logic,reset-stamp");
	if (!node)
		return -ENODEV;
	record = of_iomap(node, 0);
	of_node_put(node);
	if (!record)
		return -ENOMEM;
	if (readq(record) == ~readq(record + 16) &&
	    readq(record + 8) == ~readq(record + 24)) {
		prior_token = readq(record);
		prior_ticks = readq(record + 8);
	}
	ret = register_restart_handler(&handler);
	if (ret)
		iounmap(record);
	return ret;
}

static void __exit stop(void)
{
	unregister_restart_handler(&handler);
	iounmap(record);
}
module_init(start);
module_exit(stop);
MODULE_LICENSE("GPL");
