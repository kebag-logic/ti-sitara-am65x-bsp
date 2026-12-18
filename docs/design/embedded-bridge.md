# Embedded AVB bridge: design groundwork

This page lays out an AVB bridge between RGMII1 and RGMII2 of a two-port board that keeps the Milan end station, so devices can be daisy-chained.

It is groundwork. Nothing on this page has run on a board, and no release image contains any of it.

![Two external ports switched in hardware, the end station behind the host port](../diagrams/embedded-bridge.svg)

*Figure 1. The bridge: hardware forwarding below, three daemons above.*

## Scope

| Question | Answer |
|---|---|
| What is built | a three-port bridge: two external ports, one internal port to the end station |
| Who forwards | the CPSW3G switch, in hardware; no stream frame crosses the CPU |
| What is new in user space | a two-port gPTP instance and an MSRP and MVRP bridge daemon |
| What stays | the end station: `milan-ctrld`, `milan-mediad` and their qualified behaviour |
| Milan redundancy | excluded on these two ports, see [Milan redundancy](#milan-redundancy) |

## Boards

| Board | Verdict | Why |
|---|---|---|
| PocketBeagle 2 with the Ethernet Cap | end of a chain only | its headers carry 2 of the 12 RGMII1 signals; see the [cap's tree](../../res/tdm8-pb2/k3-am62-pocketbeagle2-ethcap.dts#L231) |
| SK-AM62B-P1 | bridge, no hardware change | two DP83867 PHYs on RGMII1 and RGMII2, see the [porting guide](../integrator/porting-sk-am62b.md) |
| MYIR MYD-YM62X | bridge after a port | two RJ45 on RGMII1 and RGMII2; other PHYs, other loaders, not on the shared image |

A chain member needs two ports. The first bench chain is therefore one SK between two PocketBeagle 2 boards.

## Architecture

Three designs were compared. The estimate chose the first.

| | A: CPSW switch mode | B: software or XDP bridge | C: hybrid |
|---|---|---|---|
| Stream forwarding | ALE, per-port FIFOs and CBS | every frame crosses the CPU | ALE |
| Control forwarding | ALE, at the frame's priority | software | software relay through the host |
| CPU cost of through traffic | none, if host flooding is contained | more than one core at 30 streams | control frames only |
| Verdict | chosen | fails the 70 % CPU rule | A's fallback for one traffic class |

Option C is option A plus one decision. If forwarded untagged control frames cannot be placed in hardware, they are relayed in software.

The BSP already relays ATDECC between `eth0` and `usb0`, see the [control relay](../control-relay.md).

### The daemons

| Function | Today, one port | Bridged |
|---|---|---|
| gPTP | `flexptpd`, one port, steers the PHC, publishes one status block | one PTP instance with two ports; the same PHC and the same status block |
| SRP | lwSRP inside `milan-ctrld`, one participant | unchanged in `milan-ctrld`; a new bridge daemon with three MRP ports |
| ATDECC, MAAP | `AF_PACKET` on `eth0` | the same sockets on the bridge netdev |
| Streams | AF_XDP on `eth0`, transmit queue 3, receive flow 2 | AF_XDP on a port netdev, after two driver changes |

### Port names

With both ports enabled, the driver registers port 1 first. RGMII1 then takes the name `eth0`, which RGMII2 holds in today's images.

Scripts and daemons of the bridge therefore name a port by its role, never as `eth0`.

| Role | CPSW port | Connector |
|---|---|---|
| external port 1 | 1 | RGMII1 |
| external port 2 | 2 | RGMII2 |
| internal port | 0, the host port | none; the end station |

## Data path

Switch mode is the upstream `am65-cpsw` switchdev support. A Linux bridge over the two port netdevs offloads its tables to the ALE.

| Function | Mechanism | State in this tree |
|---|---|---|
| Switch mode | devlink parameter `switch_mode`, runtime | `CONFIG_TI_K3_AM65_CPSW_SWITCHDEV` is not set in the release kernel |
| Unicast forwarding | bridge FDB entries, learned or static, offloaded to the ALE | not used |
| Stream forwarding | offloaded DA/VID port mask, including an empty mask (planned item 5) | not used |
| VLAN membership | bridge VLAN filtering, offloaded | `CONFIG_BRIDGE_VLAN_FILTERING` is set |
| Port state | bridge STP state, offloaded | not used |
| Timestamps | one CPTS for both ports; its events carry the port number | used on one port |

The ALE holds 512 entries on this CPSW. Every stream, VLAN and learned address takes one.

### Frames that are never forwarded

| Frame | Destination address | Handling |
|---|---|---|
| gPTP | Nearest Bridge group | terminated on each port by the gPTP instance |
| MSRP | Nearest Bridge group | terminated on each port by the bridge daemon |
| MVRP | MVRP group | terminated on each port; needs a host-only ALE entry |

MSRP's address is the nearest-bridge group address, which no bridge forwards (IEEE 802.1Q-2018 35.2.2.1, Table 8-1).

MVRP's address comes from IEEE 802.1Q-2018 Table 10-1. It lies outside the reserved block, so the bridge must claim it explicitly.

### Frames that are forwarded

| Frame | Rule |
|---|---|
| Class A streams | forwarded only to ports with a reservation; filtered everywhere else |
| ATDECC, MAAP | forwarded as multicast or by learned address, and delivered to the host |
| Other traffic | forwarded by the FDB, best effort |

### What switch mode costs

| Cost | Source | Design answer |
|---|---|---|
| Unknown multicast always floods to the host port | the driver's switchdev notes: host multicast flooding is always on | static entries for every known group; measure the rest in spike S1 |
| Unknown unicast floods to the host | the driver sets host unicast flooding on entering switch mode | contain it on the stream VLAN |
| The port rx-mode update rewrites multicast entries | driver behaviour on every join or leave | one owner for ALE entries, tested under load |
| Switch mode is set at run time | devlink only | a probe-time selection, so boot stays inside its budget |

### Single-port assumptions in the kernel patches

The ethcap series was written for one enabled port. Four assumptions break with two.

| Assumption | Where | Effect with two ports |
|---|---|---|
| One enabled port owns the host port's admission | patch `0037` | no port owns the gate; the gate needs a redesign |
| A zero-copy receive flow belongs to one netdev | patch `0007` | a listener loses stream frames that arrive on the other port |
| Every host transmit is directed to one port | the driver's transmit paths | a talker stream reaches one port only |
| Untagged non-IP frames take port priority 2 | patch `0031` | forwarded untagged frames land in gPTP's FIFO |

The patch table is in the [image build guide](../integrator/image-build.md).

## Queues and shaping

The owner's order holds on each external port, strict and highest first.

| Rank | Traffic | Shaper |
|---:|---|---|
| 1 | class A: AAF and CRF | CBS, the only shaper |
| 2 | gPTP | none |
| 3 | MRP: MSRP, MVRP | none |
| 4 | ATDECC and MAAP | none |
| 5 | best effort | none |

No arbitration point uses round robin. PAUSE and EEE stay off on both ports.

The single-port layout and its hardware references are in [Traffic priority](../traffic-priority.md).

### Local and forwarded frames share one map

A bridge port's transmit FIFO is chosen from the frame's switch priority. Local and forwarded frames index the same map.

IEEE 802.1BA-2011 6.2 requires it: frames a bridge sends itself follow the same transmission selection as relayed frames.

Today's map on port 2 is `0x00007654`: priority p goes to FIFO p + 4 for p up to 3, and to FIFO 0 above.

| Frame on a bridge port | Switch priority | FIFO with today's map | Owner's order |
|---|---:|---:|---|
| local class A | 3 | 7 | kept |
| forwarded class A, PCP 3 | 3 | 7 | kept, one CBS for both |
| local gPTP | 2 | 6 | kept |
| forwarded untagged ATDECC or MAAP | 2 | 6 | broken: shares gPTP's FIFO, above MRP |
| local MRP | 1 | 5 | kept |
| forwarded tagged best effort, PCP 1 | 1 | 5 | broken: shares MRP's FIFO |
| local ATDECC, MAAP, best effort | 0 | 4 | kept by the host's `prio` qdisc |
| forwarded untagged IP, or PCP 0 | 0 | 4 | broken: no qdisc orders it behind ATDECC |
| forwarded PCP 4 to 7 | 4 to 7 | 0 | kept, below everything |

The rows marked broken follow from the map and from the port priority in [Traffic priority](../traffic-priority.md). None was measured.

Spike S2 derives a map for local plus forwarded traffic and tests it. This page proposes none before that.

### Credit-based shaper

| Item | Single port today | Bridge |
|---|---|---|
| Shaped FIFO | 7 on port 2 | 7 on each external port |
| Idle slope | the local talker's streams, set by `milan-mediad` | per port: local streams plus forwarded reservations |
| Owner of the slope | `milan-mediad` | one owner, the bridge daemon |
| Class B | disabled | disabled, see [Open owner rulings](#open-owner-rulings) |

The idle slope per port and class is the standard's operIdleSlope(N), reported by MSRP (IEEE 802.1Q-2018 34.3, 35.2.4).

The standard fixes the order of updates. A new reservation raises the slope before its entry forwards.

A removed reservation filters its entry before the slope falls (IEEE 802.1Q-2018 35.2.4.4.2, NOTE).

### Link policy

| Rule | Mechanism today | Both ports |
|---|---|---|
| EEE off | `eee-broken-*` on the PHY node, checked in the built tree | the same properties on both PHY nodes |
| PAUSE off | `avb-link.sh` and the `avb-pause` hook | both port netdevs |
| Training at probe | `kebag-logic,boot-training` | both PHY nodes |

See [Link policy](../link-policy.md).

## gPTP: a two-port time-aware relay

The bridge is one PTP Instance with two PTP Ports. IEEE 802.1AS-2020 calls it a PTP Relay Instance.

| Need | Clause | `flexptpd` today |
|---|---|---|
| More than one PTP Port | IEEE 802.1AS-2020 5.4.3 a) | one port, one global state |
| Peer delay and asCapable per port | IEEE 802.1AS-2020 11.2.2, 11.2.19, 11.2.20 | present for one port |
| A port state per port from the BMCA | IEEE 802.1AS-2020 10.3.6.1 | the BMCA of a one-port end station |
| Sync out on the master port | IEEE 802.1AS-2020 10.2.12 | reverse sync only, from a timer |
| Correction by residence time and rate ratio | IEEE 802.1AS-2020 11.1.3 | absent |

The work comes in two steps.

| Step | Timing model | Limit |
|---|---|---|
| 2a | Sync from the disciplined clock, **not conformant, experiment only** | each box runs a servo on the previous box's servo |
| 2b | upstream origin and time-base relay at equal and unequal intervals | 10 ms project residence limit, required rate-ratio error within ±0.1 ppm (IEEE 802.1AS-2020 B.2.2, B.2.4) |

IEEE 802.1AS-2020 7.3.3 names the cost of cascaded servos: slow, and prone to gain peaking. Long chains therefore need step 2b.

The end station must not notice: one PHC, one status block, the same names.

The [gPTP relay plan](embedded-bridge-gptp.md) names each one-port assumption in `flexptpd`, proposes the interface a second port needs, and orders the work.

## MSRP and MVRP: a bridge on lwSRP

The bridge daemon is new code beside `milan-ctrld`. It uses lwSRP at the revision the image already pins.

It has three MRP ports: two external, and the internal port toward the end station.

### What lwSRP already has

| Piece | Where in lwSRP | Use in the bridge |
|---|---|---|
| A participant per port, any number of ports | `mrp_app_create`, `src/core/mrp_mad.c` | three ports |
| Registrar and Applicant state per port and attribute | `mrp_attr_visit`, `mrp_set_observer` | per-port state, read back in tests |
| Propagation hooks with 32-bit port masks | `map_join`, `map_leave` in `mrp_app_ops` | not used as they are, see below |
| Talker flood and Listener toward the Talker | `msrp_map_join` in `src/modules/msrp.c` | the policy to match |
| All four MSRP attribute codecs | `src/modules/msrp.c` | Talker Advertise, Talker Failed, Listener, Domain |
| Port role events | `mrp_port_role_change` | Flush and Re-declare, once spanning tree exists |
| Milan's immediate Leave | `LWSRP_MILAN` | the end station's build flag, kept |

### What lwSRP lacks

Its own status page says it is no complete bridge and no reservation engine.

| Gap | Standard | Consequence |
|---|---|---|
| A propagated value cannot differ per port: the hook returns a port mask only | IEEE 802.1Q-2018 35.2.2.8.6 | accumulated latency cannot grow per hop |
| No change of Talker Advertise into Talker Failed on a port | IEEE 802.1Q-2018 35.2.4.3, 35.2.2.8.7 | no failure reporting |
| A Listener registered before its Talker is never propagated | IEEE 802.1Q-2018 35.2.4.4 | a reservation depends on arrival order |
| No merge of Listener declarations from several ports | IEEE 802.1Q-2018 35.2.4.4.3, Table 35-14 | wrong declaration toward the Talker |
| No bandwidth check, no stream importance | IEEE 802.1Q-2018 35.2.4.1, 35.2.4.2 | no admission |
| No Dynamic Reservation Entries, no idle slope | IEEE 802.1Q-2018 35.2.4.4.2 | nothing reaches the hardware |
| MVRP and MMRP propagation hooks unset | IEEE 802.1Q-2018 10.3 | no VLAN propagation |
| No gating on port state | IEEE 802.1Q-2018 35.1.3.1 | needs spanning tree first |

### Design: the daemon owns MSRP attribute propagation

lwSRP keeps the per-port MRP machines and the codecs. The daemon turns its propagation hooks off and propagates itself.

That is where IEEE 802.1Q-2018 35.2.4 puts the function: the MSRP propagation adjusts each attribute before declaring it on a port.

| Attribute | Rule | Clause |
|---|---|---|
| Talker Advertise | declared on every other port, accumulated latency increased by the egress port's worst case | IEEE 802.1Q-2018 35.2.4.3, 35.2.2.8.6 |
| Talker Advertise, port cannot carry it | declared as Talker Failed with the bridge's identifier and a failure code | IEEE 802.1Q-2018 35.2.4.3, 35.2.2.8.7, Table 35-6 |
| Talker Failed | declared as Talker Failed on every other port, failure information kept | IEEE 802.1Q-2018 35.2.4.3, Table 35-10 |
| Listener | adjusted by the Talker's state, merged over ports, declared on the Talker's port only | IEEE 802.1Q-2018 35.2.4.4.1, 35.2.4.4.3, Tables 35-11 and 35-14 |
| Domain | declared on every port from the bridge's own configuration, never propagated | IEEE 802.1Q-2018 35.2.4, 35.2.2.9 |

Propagation runs when a registration appears with new set, when one leaves, and when the end station declares (IEEE 802.1Q-2018 35.2.4 c) to e)).

### The internal port

The end station keeps its own MSRP participant. It must reach the bridge daemon and nothing else.

Frames it sent on the bridge netdev would leave on both external ports. The internal port is therefore a private link.

| Candidate | For | Against |
|---|---|---|
| A veth pair outside the bridge, MRP frames only | no change to the end station's protocol code; the offline test uses exactly this | `milan-ctrld` must bind its MRP socket apart from its ATDECC socket |
| A second soft-fabric socket | no extra netdev | new transport code on both sides |

The veth pair is the proposal. The choice is settled in phase 4.

## FDB and VLAN handling

| Item | Rule | Source |
|---|---|---|
| Stream entries | one DA/VID entry with an outbound port map, initially filtering | IEEE 802.1Q-2018 35.2.4.4.2, Table 35-12 |
| Forwarding condition | ingress Talker registered, Advertise declared on the Listener-facing port, and Ready or Ready Failed registered there | IEEE 802.1Q-2018 Table 35-12 |
| Unreserved stream addresses | filtered: MSRP guards reserved bandwidth by filtering stream destination addresses | IEEE 802.1Q-2018 35.2.2.8.3, NOTE |
| Stream VLAN | the Talker's VID, with eligibility and tagging checked per egress | IEEE 802.1Q-2018 35.2.2.8.3, 35.2.4.5 |
| VLAN registration | MVRP per port; the end station joins the stream VLAN as it does today | IEEE 802.1Q-2018 11.2 |
| Learning | on, for unicast control traffic; class A never depends on it | design choice |
| Entry owner | the bridge daemon alone writes stream entries and the per-port idle slope | design choice |

Under traffic, ALE entries were lost once and misdirected once in this BSP's history (ethcap patches `0012` and `0022`).

Entry ownership is therefore a tested item, not an assumption.

## What the end station must not change

The end station is qualified as it is. The bridge is new code beside it.

| Kept | Why |
|---|---|
| `milan-ctrld`'s SRP adapter and its one MRP participant | qualified end-station behaviour |
| Entity ID and the MAC it derives from | the entity must stay the same device |
| The gPTP status block and its name | `milan-ctrld` and `milan-mediad` read it |
| One PHC, steered by one servo | the media clock follows it |
| Class A on transmit queue 3 and receive flow 2 | the zero-copy paths and their CPU placement |
| The strict order and the single CBS class | owner invariants |
| Boot under 15 s, entity visible under 20 s | owner rules |
| Every existing offline test | the regression gate for phase 4 |

The owner invariants are listed in [Owner invariants](../integrator/invariants.md).

### Milan redundancy

Bridging the two ports excludes Milan redundancy on those two ports.

Milan v1.2 8.3.1 forbids a redundant device to forward traffic between its two ports. Milan v1.2 8.3.4 excludes gPTP bridging.

Sections 8.3.5.1 and 8.3.5.2 exclude MSRP and MVRP forwarding across redundant interfaces.

## Open owner rulings

| Ruling | Why it is needed | Needed for |
|---|---|---|
| SR class B on the bridge ports | IEEE 802.1BA-2011 6.7.1 requires A and B on this two-Ethernet-port bridge. The single-shaper experiment covers A | conformance, not the first chain |
| Place of forwarded untagged control frames in the strict order | they cannot be told from other untagged traffic by priority; see [Queues and shaping](#queues-and-shaping) | the bridge queue layout, after spike S2 |
| MAC and entity ID policy for the second port | one eFuse address exists per SoC | the two-port device tree |
| Behaviour of a chain while its middle box reboots or updates | a rebooting bridge cuts off everything behind it | product decision |

## Risks

| # | Risk | Retired by |
|---|---|---|
| R1 | the strict order may not be expressible on a bridge port | spike S2 |
| R2 | AF_XDP zero-copy has never run in switch mode | spike S3 |
| R3 | gPTP accuracy through the box, one PHC for servo and relay | spike S1, then step 2b |
| R4 | ALE integrity with three writers | item 1e |
| R5 | CPU budget: 3 to 5 points of headroom, host flooding | spike S1 |
| R6 | MSRP bridge correctness and interoperability | offline tests, then real peers |
| R7 | conformance needs class B | owner ruling |
| R8 | certification scope is not known | current bridge certification documents |
| R9 | one CBS for local and forwarded class A | tap measurement in S1 |
| R10 | boot time and chain behaviour | switch mode from probe, measured in S1 |

## Spikes

All three need an SK between two PocketBeagle 2 boards, and an inline tap.

| Spike | What it proves | Days |
|---|---|---:|
| S1: two ports up, hardware forwards, time crosses | bit-exact class A forwarding, residence latency, timestamps on both ports, CPU cost of flooding | 2 to 3 |
| S2: strict order on a bridge port | whether the owner's order holds in hardware, or the list of residuals | 2 to 3 |
| S3: the end station behind the switch | zero-copy audio with the switch on, at known patch size | 2 to 3 |

## Groundwork in this tree

| Piece | Where | Offline test |
|---|---|---|
| The SK's two-port tree and the build option | [`k3-am625-sk-bridge.dts`](../../res/tdm8-sk/k3-am625-sk-bridge.dts), [`embedded-bridge.sh`](../../scripts/lib/embedded-bridge.sh) | [`test_embedded_bridge.py`](../../tools/test_embedded_bridge.py) |
| The gPTP relay interface, as a stub on the flexPTP fork | [`0001-gptp-relay-interface-stub.patch`](../../br2-external/package/flexptp-gptp/embedded-bridge/0001-gptp-relay-interface-stub.patch), [plan](embedded-bridge-gptp.md) | [`test_embedded_bridge_gptp.py`](../../tools/test_embedded_bridge_gptp.py) |
| MSRP attribute propagation on lwSRP, and a daemon skeleton | [`msrp_map.h`](../../milan-linux/bridge/msrp_map.h), [`msrp_bridged.c`](../../milan-linux/bridge/msrp_bridged.c) | [`test_msrp_map.c`](../../milan-linux/tests/test_msrp_map.c), [`run-netns-bridge.sh`](../../milan-linux/tests/run-netns-bridge.sh) |

### The build option

`EMBEDDED_BRIDGE=1` adds three steps to `build-tdm8-uac2-pb2.sh`. Unset, empty or `0`, none of them runs; any other value stops the build.

| Step | With `EMBEDDED_BRIDGE=1` |
|---|---|
| `dts` | copies the two-port tree into the kernel source and registers it |
| `config` | merges [`kl-embedded-bridge.config`](../../res/kl-embedded-bridge.config) and requires `CONFIG_TI_K3_AM65_CPSW_SWITCHDEV=y` |
| `dtb` | builds the tree into the SK's folder and runs [its check](../../res/tdm8-sk/check-embedded-bridge-dtb.sh) on the blob |

The tree is the SK's end-station tree with RGMII1 enabled as well. No boot menu, slot or card takes it, so nothing boots it yet.

| Compared with the end-station tree | Two-port tree |
|---|---|
| CPSW3G port 1 and its DP83867 | enabled, under the same link policy as port 2's |
| Pins | RGMII1's and RGMII2's |
| `kebag-logic,switch-mode` | set on the switch node; no driver reads it yet, item 1e |
| eFuse MAC address | port 2 only, so the entity ID is unchanged; port 1 has none, item 1a |
| Everything else | identical, held by the test |

With the option OFF, the build produces the same files as main at the same commit, apart from the version identity.

Compare against the main commit used for the rebase, with the same build epoch and pinned dependencies. The release identity records the candidate's version and commit.

The [off-build check](../../tools/check_embedded_bridge_off.py) takes the base revision, pinned firmware directory and a fresh output directory.

| Compared at fixed provenance | Evidence without a full image build |
|---|---|
| Root filesystem | Both boards' overlays and post-build hooks, including installed module staging, file modes, symlink targets and bytes. Both profiles' compile and install commands. The production stamp is validated before its identity fields are normalized. |
| Kernel | Fetch command and tag, configuration fragments, applied DTS sources and registrations. Distinct fixture kernels and modules make the slot assembler's source selection observable. |
| Device trees | All PB2 and SK DTBs selected for the assembled slot, before and after an enabled build in the same checkout. The compiled-tree fixture checks the enabled blob separately. |

The enabled kernel uses a sibling source and build tree with the suffix `-embedded-bridge`. Both boards stage modules, DTBs, boot files and Buildroot output under `.embedded-bridge/`.

Bundle and card creation require the release configuration.

With the option on, the patched `am65-cpsw` driver compiles with its switch mode code, warnings as errors. It has not run.

### The MSRP skeleton

`make check-bridge` in `milan-linux` builds the module and the daemon and runs both tests. Neither `all` nor `install` takes them, so no image carries them.

The module propagates from the registrations lwSRP indicates. lwSRP's own propagation is turned off.

| Attribute | What the skeleton does | Clause |
|---|---|---|
| Domain | declares the bridge's own on every port; a registered one is never propagated | IEEE 802.1Q-2018 35.2.4, 35.2.2.9 |
| SRP domain boundary | a port that is not asCapable, or whose neighbour declares no class A Domain or another priority for it | IEEE 802.1Q-2018 35.2.1.4 h), IEEE 802.1BA-2011 6.4 |
| Talker Advertise | declared on every other port, the port's configured latency added | IEEE 802.1Q-2018 35.2.4.3, 35.2.2.8.6 |
| Talker Advertise, boundary port | declared as Talker Failed with the Bridge Identifier and code 8 | IEEE 802.1BA-2011 6.4, IEEE 802.1Q-2018 Table 35-6 |
| Talker Failed | declared as Talker Failed on every other port, its FailureInformation kept, latency added | IEEE 802.1Q-2018 Table 35-10 |
| Talker of another priority | not declared: a port forwards declarations for the SR classes it supports only | IEEE 802.1Q-2018 35.2.4 |
| Listener | adjusted by the Talker declared on its port, merged over the ports, declared on the Talker's port only | IEEE 802.1Q-2018 Tables 35-11 and 35-14 |
| Dynamic Reservation Entry | its state per port and stream, given to a hook; the daemon prints it | IEEE 802.1Q-2018 Table 35-12 |

The first test runs the module against three modelled neighbours in one process. Each rule above has a check.

The second runs the daemon in a network namespace on three veth ports. Two are members of a Linux bridge, as the external ports are; the third is internal.

It also shows the forwarding the design relies on: the Linux bridge forwards no MSRPDU, and forwards another group address between its two ports only.

The host daemon currently exits on a permanent socket error and may retain registrations after carrier loss. Milestone 1f covers independent port recovery.

| Not in the skeleton | Item |
|---|---|
| Bandwidth check before hardware installation and Ready | 3a |
| Entries and idle slope written to the switch | 3a |
| asCapable from gPTP: the daemon takes every port as asCapable | 2a |
| Port states, MVRP | 3b, 6 |
| Stream importance, recalculation and hardware-specific admission limits | 3b |

The host model admits up to 64 Talkers of the supported class and retains up to 128 IDs, including waiting streams and recently withdrawn Talkers.

A waiting Advertise becomes Failed with code 10 until capacity returns. A received Failed keeps its upstream cause and Bridge Identifier.

At the hard record limit, the receive filter rejects unknown IDs before allocation. A later redeclaration can retry.

Competing ingresses for one StreamID fail closed until a single ingress remains. Destination ownership across StreamIDs and VLANs remains open in milestone 12.

The FirstValue reuse interval is two LeaveAllTimes from explicit withdrawal, including the Registrar's LeaveTime. Milestone 12 covers two reuse failures and the latency guarantee for active reservations.

The tick reclaims inactive participant records. Boundary evaluation includes every legal Domain of the configured class.

Writing it showed four more points about lwSRP at the pinned revision:

| Finding | Consequence |
|---|---|
| `msrp_app_create` always installs its own propagation | the bridge-only adapter patch exposes a constructor for external MAP and a Listener request carrying the New parameter |
| One stored value per port, attribute type and stream, shared by Registrar and Applicant | right on a point-to-point link; a shared segment needs two |
| `mrp_tick` advances one timer list for the whole process | one tick per centisecond per process, whatever the number of applications |
| A declaration is refused while the port holds an unsent PDU | the module retries at the next tick |

lwSRP's `switch.h` drives an external switch chip's port enables through a register queue. It has no forwarding entries and no shaper, so the CPSW work does not use it.

## Remaining work

Days are engineer-days from the estimate of 2026-12-13. Milestone 1 is two boxes daisy-chained, audio bit-exact both ways.

| Item | Work | Days | Needs |
|---|---|---:|---|
| S1 to S3 | the three spikes | 6 to 9 | SK, two PocketBeagle 2, inline tap |
| 1a | two-port device trees, link policy on both PHYs, a stable second MAC | 1 to 2 | SK |
| 1b | admission gate for two ports, fail closed on either | 3 to 5 | SK |
| 1c | bridge strict layout: priority maps for local plus forwarded traffic, CBS on both ports | 4 to 7 | S2; SK and tap |
| 1d | AF_XDP in switch mode: receive from both ports, transmit to the ports an entry names | 3 to 5 | S3; SK |
| 1e | ALE ownership, no flooding to the host on the stream VLAN, switch mode from probe | 3 to 6 | SK |
| 1f | boot scripts and checks for two ports | 6 to 9 | SK |
| 2a | gPTP on two ports, **not conformant, experiment only** | 16 to 25 | S1; host tests, then SK and a downstream board |
| 3a | admission and hardware commit before Ready, idle slope, latency per hop | 15 to 24 | host tests, then SK |
| 4 | end-station integration: sockets on the bridge netdev, internal MRP port, AECP reporting | 8 to 14 | SK |
| 5 | chain qualification: bit-exact both ways, gPTP at the last box, soak | 8 to 12 | SK, two PocketBeagle 2, inline tap |
| | **Milestone 1** | **70 to 115** | |
| 2b | gPTP relay timing per IEEE 802.1AS | 12 to 20 | SK, tap |
| 3b | SRP recalculation, stream importance, domain boundary, MVRP | 19 to 31 | host tests; third-party bridge and end stations |
| 6 | conformance hardening: class B, spanning tree, 100 Mb/s, the bridge proforma | 30 to 55 | owner rulings; certification documents |
| | **Conformant, campaign excluded** | **130 to 220** | |
| MYIR | port of the two-port work to the MYIR board | not estimated | MYIR board |

The estimate's confidence is about 60 % for milestone 1 and about 40 % for the conformant total.

### Planned milestone acceptance items

Numbers below match the review. Each row names the parent work item and the observations required to close it.

| Item | Planned behavior | Acceptance tests and references |
|---|---|---|
| Link recovery (1f) | On administrative down or carrier loss, put only that port at the boundary, flush its registrations and discard queued frames and prepared transmissions. On return, reopen the socket and redeclare from current state. | In the three-port namespace, flap the local port down/up, then its peer down/up with the local port administratively up. Observe prompt withdrawals and filtering, uninterrupted reservations and MSRP exchanges on the unaffected ports, fresh Domain and stream declarations on return, and recovery with a blocked transmission. |
| 3 (2b) | Preserve the upstream timing contract for both interval cases. Stage 2a is **not conformant, experiment only**. | Equal and unequal intervals, upstream timeout, promotion to GM. See [timing milestones](embedded-bridge-gptp.md#planned-timing-milestones) for the Sync and Follow_Up criteria. |
| 5 (1e, 3a) | Install a filtering DA/VID entry with an empty outbound mask. Cover multicast and locally administered individual DAs. Use an explicit offloaded drop rule where an empty mask would re-enable flooding. Require hardware readback and packet captures for both address types. Keep the previous and current key and notify on key changes even when the filtering state stays the same. | Capture on both external ports and the host before Ready, during the reservation and after the last Leave. Exercise Listener-first Asking Failed followed by Talker arrival, key change, and last-membership removal. IEEE 802.1Q-2018 8.8.7, 35.2.2.8.3, 35.2.4.4.2 and Table 35-12. |
| 6 (3a) | Compute admission before installation. Reserve slope before enabling forwarding. Commit propagation only when the hardware and Applicant accept the change. Filter before reducing slope. Reflect local failures in Talker and Listener declarations. | Inject failed shaper and ALE updates and a refused declaration. Observe filtering and the upstream Listener until successful retry. Verify install and removal order. IEEE 802.1Q-2018 35.2.4.3, 35.2.4.4.2 and Tables 35-10 through 35-13. |
| 7 (3a, 3b) | Handle `bandwidthAvailabilityChanged` on rate and class-budget changes and recalculate on return to a core port. Use per-egress TSpec rate with media overhead and the extra octet. Apply configured per-class budgets, with 75% the recommended aggregate default. | Renegotiate gigabit to 100 Mb/s and back with unchanged registrations. Reduce and restore budgets. Check withdrawal and restoration by rank, then older forwarding age, then lower numeric StreamID. Exercise fan-in limits when configured. IEEE 802.1Q-2018 34.3.1–34.4, 35.2.1.4 and 35.2.4–35.2.4.3. |
| 7, latency | Include queueing, blocking, internal and wire delays in the egress bound. Report code 7 if an existing guarantee must grow. Fail an unrepresentable bound. | Load every competing queue, change link rate and test the largest representable value and its successor. IEEE 802.1Q-2018 35.2.2.8.6 and Table 35-6. |
| 8 (1b, 1c, 3b) | Start each wire port with unconfirmed capability. Require a current Domain, asCapable and full duplex at 100 Mb/s or faster. PFC on the SR priority forces that class to the boundary. A port configured for MAC PDUs over 2000 octets is ineligible for AVB. Revoke stale status. Program per-ingress, per-class regeneration at a boundary, normally A/3 and B/2 to priority 0. | Cross the boundary in both directions under load. Measure actual egress priority for tagged traffic, including stale, half-duplex and slow-link cases. Toggle PFC on the SR priority and on a different priority. Test configured maximum MAC PDU sizes of 2000 and 2001 octets. IEEE 802.1Q-2018 6.9.4 and Table 6-5. IEEE 802.1BA-2011 6.2–6.4 and Table 6-1. |
| 8, class B | The two-Ethernet-port profile requires A and B. Budget two CBS classes and a distinct control-traffic mapping. The single-shaper experiment is outside that profile. | Reserve A and B together, then verify both slopes and control priority on each wire. IEEE 802.1BA-2011 6.7.1 and IEEE 802.1Q-2018 34.5. |
| 9 (3b, 6) | Use the Talker's VID for spanning-tree and VLAN eligibility. Configure each port's Domain default in 1–4094, validating both CLI and constructor. Suppress declarations on blocked or registration-forbidden egress. Distinguish untagged egress failure. | Test tagged non-default VID, untagged default PVID, blocked/unblocked and restored ports. Change MVRP membership and verify flush/redeclare. Persist device and port MSRP enable and reevaluate on toggles. Exercise rapid spanning tree. IEEE 802.1Q-2018 35.1.3.1, 35.2.1.4 d/e/i, 35.2.2.8.3, 35.2.4.5 and Table 35-6 including the note on code 17. IEEE 802.1BA-2011 6.8. |
| 10 (2b) | Own timestamp transactions per port and parent, with expiry and a continuous residence clock. | Delayed, lost and out-of-order completions and Follow_Ups on both ports, parent change and PHC step. See [timing milestones](embedded-bridge-gptp.md#planned-timing-milestones). |
| 11 (2b, 4) | Treat the internal port as an integrated endpoint. Publish the selected timing path to the endpoint and per-wire-port capability to the bridge. | Exercise both master directions, local GM, passive and disabled ports, path and interval changes. See [endpoint qualification](embedded-bridge-gptp.md#planned-timing-milestones). |

### Milestone 12. MSRP MAP stream state, round 2

The host skeleton is not admission-safe. Keep it disabled in release builds until the following host tests pass and this milestone closes.

| Host scenario | Reproduction and observed result | Required behavior |
|---|---|---|
| Leave while the Registrar is already Leaving | Send LeaveAll, wait 30 cs in LV, send an explicit Talker Leave, then change MaxFrameSize 1970 cs later. The bridge advertises the changed value. Repeat at 1999 and 2000 cs from the explicit Leave. | Time reuse from the explicit Leave. Return Failed code 16 before 2000 cs and Advertise at 2000 cs. IEEE 802.1Q-2018 35.2.2.8. |
| Early reuse with continuing declarations | After a Talker Leave, declare a changed MaxFrameSize at 1980 or 1999 cs. Refresh with JoinIn every 40 cs for 60 s. Both egresses still report code 16. | Preserve the deadline while the changed value stays registered. Fail before 2000 cs, then advertise the registered value without requiring another withdrawal. See the same FirstValue interval above. |
| One destination on two VLANs | Register distinct Talkers on separate ingress ports with one destination address and VIDs 2 and 3. The downstream peer receives two Advertises. | Preserve the first Talker and return code 5 on the later claim. Ownership is per destination address under IEEE 802.1Q-2018 35.2.2.8.3. Forwarding entries use DA/VID under 8.8.7. |
| Capacity returns on separate ingresses | Fill 64 slots. Give B an earlier record through its Ready Listener. Queue A then B for one destination. Free one slot and observe B forwarding. Free another and B goes to code 5 and filtering. | Keep B forwarding until it releases the destination. A gets code 5. |
| Claim order on one ingress | With 64 occupied slots, register a Ready Listener for Y. Register X then Y on the same ingress and DA/VID. Both get code 10. Release two slots one at a time. Y first forwards, then X displaces it on both egresses and its Listener becomes Asking Failed. | Preserve the admitted Y on both egresses, its Ready Listener and its forwarding entry. Return code 5 for X. |
| Active egress latency guarantee | Establish Ready at 250010 ns, then raise incoming latency from 10 to 5000 ns. The bridge advertises 255000 ns and continues forwarding. Lower the input to 5 ns and separately inject an upstream Failed. | An increase above the guarantee requires local Failed code 7, Asking Failed and filtering. A decrease within the bound permits forwarding. Preserve an upstream Failed's bridge identifier and cause. IEEE 802.1Q-2018 35.2.2.8.6. |

The MAP host binary skips these six cases by default. Run it with `--milestone-12` to exercise their assertions. Enable them in the default suite when closing this milestone.

## References

Clause numbers were read in the standards' text. Hardware statements about the CPSW come from [Traffic priority](../traffic-priority.md) and the driver.

| Source | Clauses used |
|---|---|
| IEEE 802.1Q-2018 | Table 8-1, 10.3, Table 10-1, 11.2, 34.3, 35.1.3.1, 35.2.2.1, 35.2.2.8.3, 35.2.2.8.6, 35.2.2.8.7, 35.2.2.9, 35.2.4 to 35.2.4.4.3, Tables 35-6, 35-10 to 35-14 |
| IEEE 802.1AS-2020 | 5.4.3, 7.3.3, 7.5, 10.2.12, 10.3.6.1, 11.1.3, 11.2.2, 11.2.19, 11.2.20, B.2.2, B.2.4 |
| IEEE 802.1BA-2011 | 6.2, 6.7.1 |
| Milan v1.2 | 8.3.1, 8.3.4 |
| Linux 7.1 | `Documentation/networking/device_drivers/ethernet/ti/am65_nuss_cpsw_switchdev.rst` |
| lwSRP at the pinned revision | `doc/manager.md`, `src/modules/msrp.c`, `src/include/shish_lan/mrp.h` |
