// SPDX-License-Identifier: GPL-2.0
// test-avb-policy.py supplies the production open, replay, admission and link-up code.
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <arpa/inet.h>
#include <linux/ethtool.h>
#include <linux/if_ether.h>
#include <sys/types.h>

typedef uint32_t u32;
typedef uint16_t u16;
typedef uint8_t u8;
typedef int8_t s8;
#define VLAN_VID_MASK 0x0fff
#define VLAN_PRIO_MASK 0xe000
#define VLAN_PRIO_SHIFT 13
struct am65_cpsw_steer_rule {
	bool used;
	int proto, vid, pcp, flow, ale_idx;
	u8 addr[ETH_ALEN];
};
struct am65_cpsw_common {
	struct am65_cpsw_steer_rule steer[24];
	int ale, rx_ch_num_flows;
	struct am65_cpsw_port *avb_host_owner;
	bool avb_dma_ready, avb_wire_ready;
	int port_num;
	struct am65_cpsw_port *ports;
};
struct am65_cpsw_port {
	struct net_device *ndev;
	struct am65_cpsw_common *common;
	struct {
		int mac_sl, phylink;
	} slave;
	struct {
		struct {
			unsigned cbs_tcs;
		} mqprio;
	} qos;
	unsigned avb_rules, avb_open_id, port_id;
	bool avb_gated, avb_fault, phylink_started, avb_resume, avb_readmit;
};
struct net_device {
	struct am65_cpsw_port *port;
};
struct device {
	struct net_device *ndev;
};
struct device_attribute;

static bool host_forwarding, carrier, forwarding, gmii, awake, speed_applied, cbs_ok = true;
/* Try one packet in each direction with physical link already up. Direct
 * egress is deliberately allowed to bypass the software TX queue and ALE
 * lookup in this model. GMII itself must stay disabled.
 */
static void expect_frame_delivery(bool allowed)
{
	assert(gmii == allowed);
	assert((gmii && forwarding && host_forwarding) == allowed);
}

#ifdef TEST_PHY_AN
#include <linux/mii.h>

struct phy_device {
	unsigned int bmcr, restarts;
};
static struct phy_device phy;

static int phy_read(struct phy_device *p, int reg)
{
	assert(reg == MII_BMCR);
	return p->bmcr;
}

static int phy_modify(struct phy_device *p, int reg, int mask, int set)
{
	assert(reg == MII_BMCR);
	p->bmcr = (p->bmcr & ~mask) | set;
	if (p->bmcr & BMCR_ANRESTART) {
		p->restarts++;
		p->bmcr &= ~BMCR_ANRESTART;
	}
	return 0;
}
#include "phy.inc"
#endif

static int exhausted_proto = -1;
static unsigned starts;
/* Count re-admission requests (81-avb-resume.rules) and keep the last one. */
static unsigned uevents;
static char uevent_env[32];
#define KOBJ_CHANGE 2
#define kobject_uevent_env(kobj, action, env) \
	((void)(action), ++uevents, snprintf(uevent_env, sizeof(uevent_env), "%s", (env)[0]))
#define ARRAY_SIZE(x) (sizeof(x) / sizeof((x)[0]))
#define WRITE_ONCE(v,x) ((v) = (x))
#define BIT(n) (1U << (n))
#define ALE_VLAN 1
#define HOST_PORT_NUM 0
#define ALE_PORT_STATE_DISABLE 0
#define ALE_PORT_STATE_FORWARD 1
#define CPSW_SL_CTL_GMII_EN 1
#define am65_cpsw_steer_policer(c, loc) (31 - (loc))
#define am65_cpsw_steer_max(c) 24
#define is_zero_ether_addr(a) (!memcmp(a, (u8[6]){ 0 }, 6))
#define is_broadcast_ether_addr(a) (!memcmp(a, "\xff\xff\xff\xff\xff\xff", 6))
#define ether_addr_copy(d,s) memcpy(d,s,6)
#define ether_addr_equal(a,b) (!memcmp(a,b,6))
#define eth_zero_addr(a) memset(a,0,6)
#define ethtool_get_flow_spec_ring(c) (u32)(c)
#define ethtool_get_flow_spec_ring_vf(c) ((c) >> 32)
#define am65_ndev_to_common(n) ((n)->port->common)
#define am65_cpsw_steer_release(n,r) ((void)(r))
#define netdev_warn(...) ((void)0)
#define __ffs(n) __builtin_ctz(n)
#define sysfs_emit sprintf
#define cpsw_ale_ethertype_at(a,idx,p) ((p) != exhausted_proto && (idx) == 8 + (p))
static int rx_error;
#define am65_cpsw_rx_start(c) (rx_error)
#define phylink_stop(p) (gmii=false, forwarding=false, am65_cpsw_wire_ready(port,false))
#define is_multicast_ether_addr(a) false
#define cpsw_ale_add_ethertype(ale, p) \
	((p) == exhausted_proto ? -ENOSPC : 8 + (p))
#define cpsw_ale_find_addr(...) (-1)
#define cpsw_ale_add_mcast(...) ((void)flags)
#define cpsw_ale_add_ucast(...) ((void)flags)
/* Sample every classifier write, including the first failed allocation. */
#define cpsw_ale_policer_set_thread(...) ((void)pidx, assert(!gmii && !host_forwarding && !forwarding))
#define netif_addr_lock_bh(n) ((void)0)
#define netif_addr_unlock_bh(n) ((void)0)
#define cpsw_ale_control_set(ale, id, field, state) \
	((void)(ale), *(id == HOST_PORT_NUM ? &host_forwarding : &forwarding) = (state))
#define cpsw_sl_ctl_clr(sl, b) (gmii = false)
#define cpsw_sl_ctl_set(sl, b) (assert(speed_applied), gmii = (b))
#define netif_tx_stop_all_queues(n) (awake = false)
#define netif_tx_wake_all_queues(n) (awake = true)
#define netif_carrier_off(n) (carrier = false)
#define to_net_dev(d) ((d)->ndev)
#define am65_ndev_to_port(n) ((n)->port)
#define ns_capable(...) true
#define hweight32(n) __builtin_popcount(n)
#define rtnl_trylock() true
#define rtnl_unlock() ((void)0)
#define restart_syscall() (-EAGAIN)
#define netif_running(n) true
#define netif_device_present(n) true
#define netdev_err(...) ((void)0)
#define am65_cpsw_qos_link_up(n, speed) (speed_applied = (speed) == 1000)
#define am65_cpsw_qos_cbs_ready(p) (speed_applied && cbs_ok)
static void resolve(struct net_device *, int);
static struct net_device net;
static void phylink_start(int ignored)
{
#ifdef TEST_PHY_AN
	/* PHY_UP with the same EEE, role and final speed advertisements. */
	assert(!genphy_check_and_restart_aneg(&phy, false));
	assert(phy.restarts == 1);
#endif
	++starts;
	carrier = true;
	resolve(&net, 1000);
}
#include "policy.inc"

int main(void)
{
	static const int proto[] = { 0x22f0, 0x88f7, 0x22ea, 0x88f5, 0x22f0, 0x0800, 0x86dd, 0x88f6 };
	static const int flow[] = { 2, 5, 6, 6, 4, 7, 7, 6 };
	static const int pcp[] = { 3, -1, -1, -1, -1, 1, 1, -1 };
	char policy[] = "1 0x7f8000 2 5 6 4 7";
	struct am65_cpsw_common common = { .rx_ch_num_flows = 8 };
	struct ethtool_rx_flow_spec fs = { .flow_type = ETHER_FLOW, .location = 16, .ring_cookie = 5 };
	char state[32];
	struct am65_cpsw_port port = { .common = &common,
				       .ndev = &net,
				       .avb_gated = true };
	struct device dev = { &net };
	net.port = &port;
	port.port_id = 2;
	common.avb_host_owner = &port;
	am65_cpsw_host_dma_ready(&common, true);
	port.qos.mqprio.cbs_tcs = BIT(3);
	open_tail(&net);
	assert(!uevents); /* the first open after probe is admitted by boot or ifup */
#ifdef TEST_PHY_AN
	/* Program the final advertisement on the attached, isolated PHY. */
	phy.bmcr = BMCR_ISOLATE;
	assert(!genphy_check_and_restart_aneg(&phy, true));
	assert(phy.restarts == 1 && phy.bmcr == BMCR_ANENABLE);
#endif
	expect_frame_delivery(false);
	assert(!starts && !carrier && !host_forwarding && !forwarding && !awake);
	for (int i = 15; i <= 22; i++)
		common.steer[i] = (struct am65_cpsw_steer_rule){
			.used = true, .proto = proto[i-15], .flow = flow[i-15], .pcp = pcp[i-15]
		};
	am65_cpsw_steer_sync(&port);
	assert(am65_cpsw_active_rules(&common) == 0x7f8000);
	expect_frame_delivery(false);
	assert(!starts && !carrier && !host_forwarding && !forwarding && !gmii && !awake);
	// Requests succeeded before open, but the post-open replay ran out of entries.
	exhausted_proto = 0x88f7;
	am65_cpsw_steer_sync(&port);
	assert(avb_policy_store(&dev, NULL, policy, sizeof(policy)) == -EINVAL &&
	       !starts);
	expect_frame_delivery(false);
	exhausted_proto = -1;
	am65_cpsw_steer_sync(&port);
	assert(avb_policy_store(&dev, NULL, policy, sizeof(policy)) == sizeof(policy));
	expect_frame_delivery(true);
	assert(starts == 1 && carrier && host_forwarding && forwarding && gmii && awake);
	assert(avb_policy_store(&dev, NULL, policy, sizeof(policy)) == sizeof(policy) && starts == 1);
	fs.m_u.ether_spec.h_proto = htons(0xffff);
	fs.h_u.ether_spec.h_proto = htons(0x88f7);
	assert(!am65_cpsw_steer_add(&net, &fs)); /* identical location, match and thread */
	fs.ring_cookie = 0;
	assert(am65_cpsw_steer_add(&net, &fs) == -EBUSY);
	assert(am65_cpsw_steer_del(&net, 16) == -EBUSY);
	assert(common.steer[16].flow == 5 && am65_cpsw_active_rules(&common) == 0x7f8000);
	am65_cpsw_steer_sync(&port);
	expect_frame_delivery(true);
	/* ip link set down; up: the reopen stays held and asks for admission. */
	close_port(&net);
	open_tail(&net);
	assert(uevents == 1 && !strcmp(uevent_env, "AVB_OPEN_ID=2"));
	expect_frame_delivery(false);
	assert(!port.avb_rules && !port.phylink_started);
	assert(avb_policy_store(&dev, NULL, policy, sizeof(policy)) == -ESTALE);
	policy[0] = '2';
	assert(avb_policy_store(&dev, NULL, "2 0x7f8000 2 0 6 4 7", sizeof(policy)) == -EINVAL);
	expect_frame_delivery(false);
	assert(avb_policy_store(&dev, NULL, policy, sizeof(policy)) == sizeof(policy));
	expect_frame_delivery(true);
	assert(starts == 2 && !port.avb_readmit);
	am65_cpsw_host_dma_ready(&common, false);
	resolve(&net, 1000);
	assert(!host_forwarding);
	am65_cpsw_host_dma_ready(&common, true);
	assert(host_forwarding);
	exhausted_proto = 0x88f7;
	am65_cpsw_steer_sync(&port);
	assert(port.avb_fault && !host_forwarding && !forwarding && !gmii && !awake);
	/* First failure can recover. A final queue creation failure latches
	 * fault even with all rule locations present and live daemons.
	 */
	close_port(&net);
	open_tail(&net);
	assert(uevents == 1); /* a faulted port is not offered again */
	policy[0] = '3';
	exhausted_proto = -1;
	assert(avb_policy_store(&dev, NULL, policy, sizeof(policy)) == sizeof(policy));
	am65_cpsw_host_dma_ready(&common, false);
	assert(!am65_cpsw_rx_recover(&common) && !port.avb_fault);
	rx_error = -ENOMEM;
	assert(am65_cpsw_rx_recover(&common) == -ENOMEM);
	avb_policy_show(&dev, NULL, state);
	assert(!strcmp(state, "fault 0x7f8000\n"));
	printf("terminal DMA: %s", state);
	expect_frame_delivery(false);
	// Even a successful placement cannot pass a bad negotiated-rate CBS readback.
	port.avb_fault = false;
	exhausted_proto = -1;
	cbs_ok = false;
	am65_cpsw_steer_sync(&port);
	resolve(&net, 1000);
	assert(port.avb_fault && !host_forwarding && !forwarding && !gmii && !awake);
	expect_frame_delivery(false);
	/* PM: the open during resume stays silent; resume raises one event. */
	close_port(&net);
	open_tail(&net);
	cbs_ok = true;
	policy[0] = '4';
	assert(avb_policy_store(&dev, NULL, policy, sizeof(policy)) == sizeof(policy));
	suspend_mark(&port);
	close_port(&net);
	open_tail(&net);
	assert(uevents == 1);
	common.port_num = 1;
	common.ports = &port;
	resume_tail(&common);
	assert(uevents == 2 && !strcmp(uevent_env, "AVB_OPEN_ID=5") && !port.avb_resume);
	policy[0] = '5';
	assert(avb_policy_store(&dev, NULL, policy, sizeof(policy)) == sizeof(policy));
	/* A second flap before userspace admitted the first asks again. */
	close_port(&net);
	open_tail(&net);
	close_port(&net);
	open_tail(&net);
	assert(uevents == 4 && !strcmp(uevent_env, "AVB_OPEN_ID=7") && port.avb_readmit);
#ifdef TEST_PHY_AN
	puts("PASS copper AN before filters, zero modeled ingress/direct egress until admission, no second BMCR restart");
#endif
	puts("PASS open held, ALE allocation refusal, instant 1G resolution, one admission, replay loss and CBS refusal");
	puts("PASS reopen after admitted close requests admission once per open; boot, fault and PM reopen do not");
}
