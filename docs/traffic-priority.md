# Traffic priority: strict at every arbitration point

The traffic order is the owner's (12-06), strict and highest first: class A audio and clock reference, gPTP, MRP, ATDECC and MAAP, interactive traffic, then bulk.

No arbitration point the board configures uses round robin. Transmit is strict priority, with an 802.1Qav credit-based shaper on class A only.

The points the hardware fixes as round robin, or cannot tell apart, are listed under "Residuals", with the TRM's words.

AAF and CRF share one class A transmit FIFO and one CBS shaper, the only shaper. The reservation combines their bandwidth. Class B is disabled.

## Priority encodings

Three blocks rank priorities, and they count in opposite directions. The table gives each block's field and its highest value.

| Block | Field | Highest | TRM SPRUIV7D |
|---|---|---:|---|
| CPSW switch: header priority, host-port threads, egress FIFOs | packet priority, thread, FIFO | 7 | 12.3.1.4.6.2: "0 to 7, with 7 being the highest priority" |
| PKTDMA TX scheduler | `TCHAN_TST_SCHED.PRIORITY`, 2 bits | 0 | Table 14-17634: "0 = High ... 3 = Low", strict between bins |
| DMA bus interface into CBASS | `TCHAN_TPRI_CTRL.PRIORITY`, `RCHAN_RPRI_CTRL.PRIORITY`, 3 bits | 0 | 3.6: "0x0 is the highest"; 11.1.1.4.1.1 |

## Queue layout

The ethcap device tree sets the strict DMA layout at probe (ethcap 0024 to 0034), on top of the eight-flow layout.

| Traffic | skb priority | TX DMA channel | PKTDMA bin | Bus level | TX FIFO | RX flow | Host queue | NAPI priority: RX / TX |
|---|---:|---:|---:|---:|---:|---|---:|---|
| class A, AAF **and** CRF | 3, PCP 3 | 3 | 0 | 0 | 7, one CBS | 2, zero-copy | 7 | 68 CPU 2 / 71 CPU 1 |
| gPTP | 7 | 2 | 1 | 2 | 6 | 5 | 6 | 66 / 64 |
| MRP: MSRP, MVRP, MMRP | 4 | 1 | 2 | 3 | 5 | 6 | 6 | 58 / 57 |
| ATDECC + MAAP, relayed and unicast AECP | 6 | 0, band 0 | 3 | 4 | 4 | 4 | 6 | 39 / 38 |
| interactive: local SSH, ICMP, NTP | 1 | 0, band 1 | 3 | 4 | 4 | 7, IP at PCP 1 only | 0 | 2 / 38 |
| bulk: iperf, NCM-forwarded non-ATDECC | 0 | 0, band 2 | 3 | 4 | 4 | 1, and unmatched traffic | 0 | SCHED_OTHER nice 19 / 38 |
| the RX DMA channel | — | — | — | 1 | — | all flows | — | — |
| reserved | — | — | — | — | — | 3, nothing steered | — | SCHED_OTHER nice 19 / — |
| RX spare | — | — | — | — | — | 0 | — | SCHED_OTHER nice 19 / — |

The host queue is the one received frames take toward the CPU, for untagged control frames and untagged IP. Tagged frames take their PCP's.

CPU service priorities:

- The table gives every SCHED_FIFO NAPI priority. Class A runs RX on CPU 2 and TX on CPU 1; everything else is on CPU 0.
- Class A's TX thread (`AVB_NAPI_A_TX_PRIO`, 71) is above milan-talker (70) on CPU 1.
  - A talker catching up after a late wake cannot hold off the thread that takes its PDUs.
  - Class A's RX thread stays below milan-listener (69).
  - Every priority is 0 to 99 in plain digits. `+70` or `070` in `AVB_MEDIAD_PRIO` starts no AVB stack, and `milan-mediad` refuses it too.
  - `avb-irq.sh check` fails when the running talker is not on the side of the TX thread that `avb.env` puts it.
- Best effort is SCHED_OTHER at nice 19 (`AVB_NAPI_BE_PRIO=0`, `AVB_NAPI_BE_NICE=19` in `avb.env`): RX flows 1, 3 and 0, bulk, reserved and spare.
- TX channel 0 also carries ATDECC and MAAP, so its thread stays SCHED_FIFO 38.
- So best effort shares CPU 0 with logins and the bulk cgroup instead of holding it.
- The usb0 relay threads stay at SCHED_FIFO 20 (`AVB_RELAY_PRIO`).
- Every SCHED_FIFO NAPI thread on CPU 0 has a priority of its own. The media application uses 70/69; USB controller interrupts use 62.

How `avb-irq.sh napi` (S95avb) places the NAPI threads:

- It knows each thread by its queue, through `milan-napi`: netdev netlink gives the queue's NAPI ID, then that NAPI's thread pid.
- It never uses a thread's name. A name carries the NAPI ID the thread had when made. Before the TX NAPI ID patch, every TX channel's thread was `napi/eth0-0`.
- It checks the layout first: the queue counts, each role's queue, and the owner's order (`AVB_NAPI_RX_QUEUES`, `AVB_NAPI_TX_QUEUES` and the role variables).
- `avb.env` gives the strict layout: eight RX flows, four TX channels, and class A, gPTP, MRP and ATDECC on TX channels 3, 2, 1 and 0.
- The order holds over RX and TX together, with the usb0 relay (`AVB_RELAY_PRIO`) between ATDECC and interactive.
- When the layout fails or a thread cannot be named, it changes no thread.
- Each thread is read back once placed.
- When the kernel refuses a thread its place, or the thread reads back elsewhere, napi puts back every thread it changed and reads each one back.
- Either way it logs `FAIL CLOSED` to stderr and syslog (daemon.err), and S95avb starts no AVB stack.
- At boot S05avb-link requests the TX queues, RX steering and PHY attach through S95avb before the stack starts.
- When the shaper's check of the strict TX DMA layout fails, no NAPI thread is placed.
- `avb-irq.sh pin` places the usb0 relay all or nothing: receive steering to CPU 0, threaded NAPI, and its poll and backlog threads at SCHED_FIFO 20.
- When one of those steps is refused, `pin` puts back what it changed, and S95avb starts no AVB stack either.

What no AVB stack leads to:

- On an A/B card (`rauc.slot=` on the kernel command line), S99bootgood never marks the slot good.
- S04watchdog then reboots it `BOOT_DEADLINE_S` after S04watchdog started: by default `BOOTGOOD_WAIT_S` 90 + 60 = 150 s.
- After three such boots U-Boot boots the other slot, which may be an older release.
- When the other slot has no attempts left, or the card is not A/B, the board stays up without the AVB stack, reachable over USB and SSH.
- A wrong layout value in `/etc/avb/avb.env` does the same, so a trial edit there can cost the slot.
- `avb-irq.sh napi-verify` checks the layout first and names an error in it, without changing any thread.
- `validation/pb2-tsn/test-boot-chain.sh` runs this chain on a host: S95avb, S99bootgood, S04watchdog and U-Boot's slot chooser.

## The arbitration chain

### Transmit, stage by stage

| Stage | Mode | How | Reference |
|---|---|---|---|
| 1. A53 software | strict | threads at distinct SCHED_FIFO tiers; `mqprio`, four classes, `hw 1 mode channel`; `avb-prio.sh` sets skb priority by EtherType | `avb-shaper.sh`, `avb-irq.sh` |
| 1a. Shared queue 0 | strict, three bands, byte bound | `prio` qdisc: ATDECC/MAAP, interactive, bulk; BQL `limit_max` 3028 on `tx-0` | `BE_PRIOMAP`, `AVB_BE_BQL_BYTES` |
| 2. PKTDMA scheduler | strict | one TX channel per `TCHAN_TST_SCHED` bin: class A bin 0, gPTP 1, MRP 2, shared 3 | Table 14-17634; ethcap 0025, 0026 |
| 3. PKTDMA bus interface into CBASS | strict | every DMA channel on a level of its own: class A TX 0, RX 1, gPTP TX 2, MRP TX 3, shared TX 4 | 3.6, 11.1.1.4.1.1; ethcap 0029, 0030 |
| 4. Channel buffers onto PSI-L | round robin | no register | 11.1.1.4.1.6; see Residuals |
| 5. CPSW host port ingress | fixed priority | `P0_PRI_CTL.RX_PTYPE` 0 from probe, the highest thread first: 3, class A's | 12.3.1.4.6.3 |
| 6. Channel to port FIFO, FIFO to wire | strict, CBS on FIFO 7 | P2 `TX_PRI_MAP` `0x00007654`: channel c to FIFO c + 4; CIR on FIFO 7 only | 12.3.1.4.6.2, 12.3.1.4.6.6.2 |

`TCHAN_TST_SCHED` has four bins, strict between bins and round robin within one. Four channels, one per bin, leave no round robin there.

The bus interface arbitrates by priority level, round robin only within one level. Every channel leaves reset at level 0, so each now gets its own.

The security accelerator (`sa2ul`) would take a PKTDMA TX channel at the reset bin and level, class A's. The ethcap device tree disables it.

AF_XDP transmits on the class A channel, TX3: the talker uses `AVB_XSK=3,2`, transmit queue 3, receive flow 2.

Ordinary XDP (`XDP_TX`, `ndo_xdp_xmit`) transmits on the shared channel, TX0, from every CPU in strict mode (ethcap 0033).

The image transmits no ordinary XDP. Its one XDP program, `milan-mediad`'s (`milan-linux/src/xsk.c`), passes a frame to the stack or redirects it to the AF_XDP receive socket.

The private flag `tx-dma-bins-reset` puts every TX channel in bin 0 for the BOARD-CHECK B5 A/B only (ethcap 0034). `AVB_DMA_SCHED_BINS=no` sets it; `check-prio.sh` fails while it is on.

### Receive, stage by stage

| Stage | Mode | How | Reference |
|---|---|---|---|
| 1. Receive priority at port 2 | by kind | tagged: PCP; untagged IP: DSCP through an all-zero map, 0; other untagged: port priority 2 | 12.3.1.4.6.2 items 1-4; ethcap 0031 |
| 2. ALE classifier to RX flow | rule order | EtherType and PCP rules at 15 to 22; no rule by PCP 2 | 12.3.1.4.6.1.12; ethcap 0013; `avb-prio.sh` |
| 3. Host port egress queues | strict, fixed priority | P0 `TX_PRI_MAP` `0x00007600`: priority 3 to queue 7, 2 to 6, the rest 0 | 12.3.1.4.6.2, 12.3.1.4.6.5 |
| 4. RX DMA channel | bus level 1 | below class A's TX channel, above the other TX channels | 3.6; ethcap 0030 |
| 5. RX flows to CPU | strict | one NAPI thread per flow: distinct SCHED_FIFO priorities for the classes above best effort, SCHED_OTHER nice 19 for best effort; no RPS on `eth0` | `avb-irq.sh` |
| 6. USB NCM to `usb0` | one bulk request per direction | independent 50 Mbit/s budgets, IN selects ATDECC before IP/ARP from two FIFOs | NCM patch 0004 and `usb-net-priority.sh` |

### The shared channel's bound

Waiting at the `prio` qdisc and waiting in the ring are separate. The qdisc serves ATDECC/MAAP, then interactive, then bulk.

The bounds below hold for frames the `prio` qdisc admits. In this image no other frame reaches TX0.

A frame the qdisc hands on waits only behind what is already in the ring.

BQL stops `tx-0` only once the bytes queued exceed `limit_max` 3028. The ring can hold one frame past it.

The driver counts a frame's length before the hardware pads it. A short frame takes 84 octets on the wire.

Ahead of a frame leaving the qdisc, with no completion meanwhile, at 1 Gbit/s, untagged:
- full frames: three, 4542 bytes, 36.9 us;
- frames of 60 bytes and up: 46.1 us;
- any IP sender (42-byte frames): 72 short frames and one full, 60.7 us;
- a raw packet socket (root only, 14-byte frames): 216 short frames and one full, 157.5 us.

The derivation counts no higher class meanwhile.

The DMA completes a frame once it has read it, so FIFO 4 holds more bulk.

The port FIFO's 17 transmit blocks of 1 KB (TRM 12.3.1.4.6.5) add at most 183 us.

Add the 192-byte channel buffer (1.5 us) and the frame on the wire (12.3 us).

The conservative total is about 258 us at 1 Gbit/s with IP senders, 354 us with a raw sender.

`validation/pb2-tsn/test-q8-stress.py` searches mixed frame sizes for the ring's numbers above and models the rest: SSH stays under its bound beside saturated bulk; without the `prio` qdisc it waits about 13 ms.

Ordinary XDP on TX0 is outside these bounds. The driver counts its bytes for BQL (`netdev_tx_sent_queue`), but `XDP_TX` and `ndo_xdp_xmit` go on queueing after BQL has stopped the queue.

Such a sender is bounded only by TX0's 2048 descriptors: about 25 ms of full frames at 1 Gbit/s, 12.3 us each with preamble and gap.

A system that adds an `XDP_TX` program on `eth0`, or a redirect into it, therefore has no bound below 25 ms for ATDECC or SSH. BOARD-CHECK B8 checks that none is attached.

## Residuals

These points cannot be made strict with class A first, or are not shown. The owner rules on each.

| Point | What remains | TRM words or source | State |
|---|---|---|---|
| PKTDMA channel buffers to PSI-L | round robin between the TX channels | 11.1.1.4.1.6: "round robin arbitration between the different threads for the use of the Transmit PSI-L interface" | no register. This silicon residual is accepted by the owner. |
| Untagged gPTP, MRP and ATDECC toward the host | one host queue, arrival order, shared with every other untagged non-IP frame (ARP, LLDP, any EtherType) | 12.3.1.4.6.2 items 1-4: untagged non-IP frames take the port priority; the classifier outputs a flow, not a priority (12.3.1.4.6.1.12) | hardware limit; their RX flows and NAPI threads stay strict |
| Tagged PCP 3 frames that are not AVTP | host queue 7, class A's, in arrival order | P0 `TX_PRI_MAP` `0x00007600` maps by priority, not by EtherType | their RX flow is not class A's: no rule steers them to flow 2 |
| Tagged PCP 2 frames | host queue 6 with the untagged control frames; PCP 2 AVTP on ATDECC's flow | P0 `TX_PRI_MAP` `0x00007600`; no rule by PCP 2 | class B is disabled; port priority 7 with map `0x60007000` would avoid it |
| Other DMA initiators on the bus | other peripherals' DMA channels (BCDMA) leave reset at level 0, class A's | 3.6: round robin within one level | not configured here |
| USB NCM | the host selects the ordering within OUT NTBs | `f_ncm`, `u_ether` | one 16 KiB OUT reservation, one Ethernet frame per IN NTB |
| `TCHAN_TST_SCHED`, `TCHAN_TPRI_CTRL` readback | not read by the host | owned by the system firmware behind a firewall (Table 3-8, 11.1.4.1); Linux has no TX channel query | `ethtool -S` shows what was sent, not a readback; one supervised read in BOARD-CHECK |

The firmware's acknowledgement is not a readback either: it also accepts configuration fields a PKTDMA channel does not have.

## Best-effort workers

These daemon threads run SCHED_OTHER at nice 10, below every real-time traffic class: `milan-usb-link`, `milan-nvm-file`, `milan-rx-trace`, `milan-link`, `milan-crf-mcast` and `milan-rx-filter`.

None of them sends or receives a control frame. `milan-crf-mcast` and `milan-rx-filter` apply a binding's multicast membership and socket filter for the CRF and AAF inputs.

## Configuration

Kernel parameters, set by `CONFIG_CMDLINE` and the boot labels:

```text
ti_am65_cpsw_nuss.rx_flows=8 ti_am65_cpsw_nuss.zc_rx_flows=4 ti_am65_cpsw_nuss.q8_layout=1
```

The ethcap device tree sets the DMA layout at probe, so the boot needs no Ethernet down and up for it:

```text
&cpsw3g {
	ti,tx-dma-channels = <4>;
	ti,tx-dma-strict-priority;
	ti,host-port-fixed-priority;
	ti,dma-bus-priority-levels;
	ti,rx-dma-bus-priority = <1>;
};

&crypto {
	status = "disabled";
};
```

The driver sends each channel's bin and bus level to the system firmware when it requests the channel: at probe, after `ethtool -L`, on resume, and when a flag changes.

The firmware owns `TCHAN_TST_SCHED`, `TCHAN_TPRI_CTRL` and `RCHAN_RPRI_CTRL`; nothing writes them directly.

If the firmware refuses a channel's configuration, the request fails, `k3-udma-glue` logs the refusal and Ethernet does not come up. Nothing falls back to round robin.

`S99bootgood` then leaves the slot unmarked: with the ethcap device tree, a missing `eth0` is a failed boot.

At run time, `ethtool --show-priv-flags eth0` shows `p0-rx-ptype-rrobin`, `tx-dma-strict-bins`, `dma-bus-levels` and `tx-dma-bins-reset`. They change only while Ethernet is down.

The driver refuses `tx-dma-strict-bins` with more than four TX channels, with `p0-rx-ptype-rrobin` on, or under `mqprio`. `dma-bus-levels` needs `tx-dma-strict-bins`.

With an `mqprio` attached, the driver refuses fewer TX channels than its classes use (ethcap 0036). Class A cannot fall back to the shared class 0.

After a failed channel change and a failed restore, `ethtool -l` shows 0 channels (ethcap 0035). The shaper's next `ethtool -L` then rebuilds them.

`ethtool -S eth0` shows what the driver sent in configurations the firmware accepted: `tx_dma_sched_bins_sent` 1, then `tx0_dma_sched_bin_sent` to `tx3_dma_sched_bin_sent`: 3, 2, 1, 0.

Then `dma_bus_levels_sent` 1, `rx_dma_bus_level_sent` 1, and `tx0_dma_bus_level_sent` to `tx3_dma_bus_level_sent`: 4, 3, 2, 0.

`tx-dma-strict-bins` also selects the strict FIFO layout, the host map and the port priority.

Two switches each change one thing alone. `dma-bus-levels` off (`AVB_DMA_BUS_LEVELS=no`) is for fault isolation.

`tx-dma-bins-reset` on (`AVB_DMA_SCHED_BINS=no`) puts every TX channel in bin 0, for B5's arm B only. `check-prio.sh` fails while either is in effect.

Q8 with strict bins takes a four-class `mqprio`, one queue each. The eight-class layout remains for Q8 without strict bins.

The shaper checks this layout and changes nothing when it holds. Otherwise it sets the layout with Ethernet down.

A refusal or a wrong value leaves Ethernet down. The AVB stack then does not start.

PCP 3 remains the class A wire priority. The kernel maps its channel to FIFO 7 without changing that wire priority.

RX flow 2 carries AAF and CRF through a bounded handoff. Control frames pass to the network stack.

## Verification

Run `validation/pb2-tsn/check-prio.sh` on the board. It checks every knob above, the registers included, and judges FIFO and flow counters.

For the threads alone, `avb-management.sh check` (`avb-irq.sh napi-verify`: every eth0 NAPI and relay thread's policy, priority, nice, CPU and cgroup; `avb-cgroup.sh check`) and `avb-irq.sh check`.

The implementation is in `br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/avb-shaper.sh` and `res/tdm8-pb2/ethcap-patches/`.

The [AM62x technical reference manual](https://www.ti.com/lit/ug/spruiv7d/spruiv7d.pdf) describes them:

- priority mapping, section 12.3.1.4.6.2;
- host port ingress, section 12.3.1.4.6.3;
- the egress FIFOs, section 12.3.1.4.6.5.

The driver restores the reserved TX map after port open and on carrier return.
Removing mqprio retains that map while Q8 is enabled.

Installing mqprio validates the four traffic classes before programming their queues.

For lifecycle qualification, run `validation/pb2-tsn/check-q8-lifecycle.sh` with an event-script directory and a new receipt directory.

Supply executable scripts named `ifdown-up`, `link-flap`, `mqprio`, `cbs`, and `firstboot-bounce`. Each receives the interface name and returns after the link and shaper are ready.

The runner checks boot and every completed event with raw register readback and `check-prio.sh`.
Run it from the board console or USB management link after reserving the board.

The ethcap device tree selects CPSW port 2 for `eth0`; port 1 is disabled.
The ethtool dump reads the queried interface's external port.

The register checker expects P2 addresses by default. Use `awk -v port=1` for other hardware wired to P1.

An older dump containing only P1 cannot establish the active map or CBS rate.
FIFO packet counters belong to the queried netdev's port.

## Reading and debugging the filters

Every classic BPF program the board attaches with `tc` comes from `validation/pb2-tsn/prio_bpf.py`. Each is labelled assembly there, in `SOURCES`, with a comment saying what it matches.

The socket filters `milan-linux` attaches in C, such as `usb_control.c`'s, are not `tc` programs and are not in `prio_bpf.py`.

`avb-prio.sh`, `control-relay.sh` and `usb-net-priority.sh` carry bytecode strings. The four `/etc/avb/*.bpf` files hold the others. A `# prio_bpf.py [--list] NAME` comment names each one's program.

`validation/pb2-tsn/test-prio-bpf.py`, run by `tools/local-ci.sh`, fails when a string or file differs from its program. It prints the program's name and a diff of the two listings.

Print a program's bytecode, or regenerate a file:

```sh
python3 validation/pb2-tsn/prio_bpf.py NAME
python3 validation/pb2-tsn/prio_bpf.py 'MIRROR_SHARED' \
    > br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/control-relay.bpf
```

A script's string is replaced by the printed line.

Read a program: one line per instruction, `L<n>`, with the source's labels, and EtherType, AVTP subtype and PCP names. `-> T / F` are the targets when the test is true and false:

```sh
python3 validation/pb2-tsn/prio_bpf.py --list 'MIRROR_AVDECC'
```

See what the board runs, on the board, one hook per command. Each `bpf` filter shows its `pref` and its `bytecode '...'` string. With `-s`, a filter with actions shows their counters:

```sh
tc -s filter show dev eth0 ingress
tc -s filter show dev eth0 egress
tc -s filter show dev usb0 ingress
tc -s filter show dev usb0 egress
tc -s filter show dev usb0 parent 51:
tc -s filter show dev cr-u ingress
tc -s filter show dev cr-u.0 ingress
```

`dev usb0 parent 51:` is the USB root `prio` qdisc: `USB_CONTROL`, `USB_DATA` and the drop. Its two band filters only pick a `flowid`, so they show no action counters.

The mark `0x40000000` means "do not mirror again". The relay's copies carry it, and so does the board's own ATDECC while `milan-ctrld`'s USB transport is up. A `MARKED_AVDECC` hit is either.

Match a string to the source: give `--list` the `bytecode` field as printed. It names the program when the string equals one; otherwise it prints `no program of prio_bpf.py` and still lists the instructions.

```sh
python3 validation/pb2-tsn/prio_bpf.py --list '4,32 0 0 4294963220,69 1 0 1073741824,6 0 0 1,6 0 0 0'
```

| Program | Device and hook | pref | Carried in |
|---|---|---|---|
| `UNTAGGED`, `TAGGED_NOT_SR`, `NETCTL`, `AVDECC`, `MRP` | `eth0` egress | 48001 to 48005 | `avb-prio.sh` |
| `MARKED_AVDECC` | `eth0` egress | 49150 | `control-relay.sh` |
| `UNMARKED` | `usb0` egress | 49151 | `control-relay.sh` |
| `MIRROR_AVDECC` | `eth0` ingress and egress, `usb0` ingress | 49152 | `control-relay-avdecc.bpf` |
| `MIRROR_SHARED` | `eth0` ingress and egress, `usb0` ingress | 49153 | `control-relay.bpf` |
| `USB_AVDECC`, then `NOT_PRIORITY_TAGGED` | `cr-u` ingress | 49151, 49152 | `control-relay.sh` |
| `RELAY_CONTROL` | `cr-u.0` ingress | 49151 | `control-relay.sh` |
| `USB_CONTROL`, `USB_DATA` | `usb0` root `prio` qdisc | 1, 2 | `usb-net-control.bpf`, `usb-net-data.bpf` |
| `MATCH_ALL` | `usb0` egress; root `prio` qdisc | 10; 3 | `usb-net-priority.sh` |

## Fresh-card clock and recovery checks

The optional BusyBox NTP client disciplines CLOCK_REALTIME only; flexptpd continues to discipline the PHC only.

Put `NTP_SERVERS="192.0.2.1"` (replace with an owner server) in `/data/etc/avb/local.env`, then run `/etc/init.d/S49ntp restart`.

No peers means a clean disabled service.

Numeric servers on an attached subnet require neither a default route nor DNS.

For other servers, the owner must provision the route and resolver in the persistent network configuration.

No public server, gateway or resolver is assumed.

NTP runs in SCHED_IDLE at nice 19; it never uses ntpd's `-N` or a PTP device.
 The controller stores its MAAP allocation beside its persistent model journal, with suffix `.maap` (normally `journal-<model>.bin.maap`).

A two-slot CRC log retains the previous durable range if the new write tears.

The worker syncs each allocation without blocking the control loop; syslog reports `MAAP persistence: durable` after the sync.

A power cut before that receipt may retain the preceding allocation.

The record includes model, MAC and count; an incompatible record is ignored.

Every boot probes the saved range before publishing it, with the original MAAP conflict handling.

This implements the optional reuse in IEEE 1722-2016 B.3.2, Table B.7 note a.

Milan v1.2 4.3.5.1 requires MAAP but does not add a persistence requirement.

`check-prio.sh` accepts mqprio `mode:channel` as hardware-mode evidence on the shipped kernel, whose sch_mqprio rejects extended options with hw=0.

It still requires the exact queue map, CBS offload, CPSW registers and FIFO traffic.

An empty effective mask on INTA/MSI-INTA child IRQs is reported as unavailable, never replaced with the requested mask.

These children refuse set_affinity; their handlers are unthreaded and wake the separately pinned NAPI threads.

Unknown chips, missing masks and incorrect NAPI placement still fail.

`check-q8-lifecycle.sh` waits after each event for carrier, valid MAAP, a positive SRP idle slope, the matching offloaded CBS slope, and the active-port CIR/map readback.

`wait-q8-ready.sh` records elapsed monotonic time and the predicate on each poll; its 30-second recovery deadline fails closed.

This allows MAAP/MRP reacquisition after a flap without treating a four-second sleep as readiness.

The deadline is a qualification bound, not a relaxation of protocol timers.

The event scripts must restore qdiscs and traffic; the checker cannot create a reservation.

Board receipts must still confirm recovery timing and FIFO traffic.

### First open on the PB2 strict Ethernet Cap

The driver attaches the PHY and publishes queue NAPI IDs while the MAC and external ALE forwarding are disabled.

S05 programs the final advertisement.

S07 requires the CPTS worker at its configured priority, the USB relay placement and cgroup setup.

Before gPTP or the bridge starts, S95 places the NAPI threads and checks the PHY, qdiscs, classifiers, BQL and active ALE rules.

S95 then writes the open ID, expected bitmap and five policy flow IDs to eth0's `avb_policy` sysfs attribute.

Its status is `held`, `armed` or `fault`, followed by the active bitmap.

Arming starts phylink even with the cable unplugged.

At link resolution the driver reads back class-A CBS at the negotiated speed before enabling the MAC.

Closing the interface revokes admission.

The strict DT requires `AVB_PRIO=yes`.

Failure to place the CPTS worker or verify port policy inhibits early AVB.

The driver verifies each rule’s precedence, EtherType, PCP, allocation and destination under the address lock.

An admitted replay verifies the installed EtherType entry without a policer write.

A terminal local RX DMA recovery failure latches a port fault.

After suspend, the resume event carries the new open ID so the userspace placement check can only admit the queues it inspected. 