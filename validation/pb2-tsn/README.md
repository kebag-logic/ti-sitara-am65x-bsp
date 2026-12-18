# PB2 TSN validation kit

The checks every change of the PocketBeagle 2 Ethernet Cap TSN work closes on (issue #1).

Each script prints the measured values. Exit status is 0 for pass, 1 for failure and 2 for usage errors. Each check needs one command.

| Script | Runs on | Checks it serves |
|---|---|---|
| `check-rt.sh` | PB2 (BusyBox `sh`) | F1.2 |
| `check-gptp.sh` | PB2 (BusyBox `sh`) | F2.2, F2.3, F2.5, F2.6 |
| `check-shaper.sh` | PB2 (BusyBox `sh`) | F3.1, F3.4 (drops) |
| `check-usbnet.sh` | PB2 (BusyBox `sh`) | F5.6 |
| `check-prio.sh` | PB2 (BusyBox `sh`) | the traffic order (`docs/traffic-priority.md`) |
| `aaf-analyze.py` | tap host, I210 peer, or the PB2's own capture copied off | A3.1, A3.2, A3.6, F3.4, F4.3, B1.3 |
| `ramp-gen.py` | host that plays into the gadget | F5.2, A3.4, A4.2, A5.2, B2.1 |
| `ramp-check.py` | anywhere | F5.2, A3.4, A4.2, A5.2, B2.1 |
| `latency-peer.py` | I210 peer | A3.5, A3.6, B2.4, B3.1 |
| `selftest.sh` | any host with `python3` | V1.1, V1.2, V1.3 |
| `test-cushion.sh` | any host with `cc` | the talker's cushion and drop level (`AVB_TALKER_LEVEL`, `AVB_TALKER_LEVEL_MAX`, as the bridge passes them) against a modelled host that stops for 2 ms: no silent PDU, no drop, no overrun of the gadget's capture buffer, relocked within 30 s; a 3 ms stop is past the 3 ms cushion (milan-linux `test_cushion`) |
| `test-shaper-phy.sh` | any host (run by `selftest.sh`) | `avb-shaper.sh start`: the PHY advertises 100BASE-TX and 1000BASE-T full duplex only, also after its own eth0 down/up; flow control off (pause autonegotiation, RX and TX off, no PAUSE advertised) whatever `AVB_LINK_ADVERTISE` says, and a refused `ethtool -A` fails the start |
| `test-link-check.sh` | any host (run by `selftest.sh`) | `avb-link.sh check` and `status`, the link policy's boot check ([docs/link-policy.md](../../docs/link-policy.md)): PASS only with pause autonegotiation, RX and TX off, no PAUSE or ASYM_PAUSE advertised (ethtool and the PHY's register 4), no EEE advertised (MMD 7.60) or negotiated, `--show-eee` not enabled and no PAUSE frame counted; a register that cannot be read FAILs; a FAIL goes to syslog and the kernel log; with ethtool, `milan-phyreg` and logger faked |
| `test-gptp-start.sh` | any host (run by `selftest.sh`) | `avb-gptp.sh start`: at boot (no status block yet) back as soon as `flexptpd` has made its block, not a second later; with an earlier block (a restart) the second waited as before; a `flexptpd` exiting at once fails the start |
| `test-bridge-start.sh` | any host with `python3` (run by `selftest.sh`) | `milan-bridge.sh start`: `milan-ctrld` at SCHED_FIFO and `milan-mediad` started as soon as its datapath block is there, not a second later; a daemon exiting at once fails the start as before, and a `milan-mediad` started for a `milan-ctrld` that then exits is stopped |
| `test-usb-gadgets-early.sh` | any host (run by `selftest.sh`) | `S06usb_gadgets` and `S99usb_gadgets early`: the AVB gadget made once before udev and marked, the boot's `S99usb_gadgets start` then leaving it; a failed early gadget or a TDM8 label left to `S99usb_gadgets start` as before; `stop` unchanged |
| `test-irq-usbnet.sh` | any host (run by `selftest.sh`) | `avb-irq.sh usbnet` and `pin`: `usb0`'s receive steered to `AVB_USB_NET_CPU` alone, on a sysfs tree of its own (F5.6); the control relay's threads (`napi/usb0-*`, `backlog_napi/<cpu>`) at `AVB_RELAY_PRIO` |
| `test-irq-usbprio.sh` | any host (run by `selftest.sh`) | `avb-irq.sh usbprio` and `pin`: the USB device controller's interrupt threads at `AVB_USB_IRQ_PRIO` and one below, the host controller's left alone, on a procfs tree of its own |
| `test-cgroups.sh` | any host (run by `selftest.sh`) | `avb-cgroup.sh` setup, exec, daemons and check: every login (sshd's listener and all under it, the serial console's getty and its shells) in the `sessions` cgroup on CPU 0, the other daemons in `system`, the Milan daemons left in the root cgroup; S95avb, `avb-gptp.sh`, the control relay and `milan-bridge.sh` leave a login's cgroup before they start one; `bulk` on every CPU the root has, and a login's worker in `bulk` on those CPUs accepted; on procfs and cgroup2 trees of their own. On the board, `avb-cgroup.sh check` asks the same of the running system |
| `test-irq-mmcprio.sh` | any host (run by `selftest.sh`) | `avb-irq.sh mmcprio` and `pin`: the SD card's interrupt on `AVB_MMC_IRQ_CPU` and its threads at `AVB_MMC_IRQ_PRIO` and one below, under `milan-ctrld`; the card-detect GPIO's left alone, on a procfs tree of its own |
| `test-irq-napi.sh` | any host (run by `selftest.sh`) | `avb-irq.sh napi`, `napi-verify`, `check` and `readback` on procfs and sysfs trees of their own, every thread known by its queue through a faked `milan-napi`, also with every TX thread named `napi/eth0-0` (3.96.11): class A's TX channel on `AVB_RT_CPU` and RX flow on `AVB_RX_CPU`, class A at `AVB_NAPI_PRIO` (its TX channel alone at `AVB_NAPI_A_TX_PRIO` when set: above milan-talker passes `check`, at it fails), gPTP at `AVB_NAPI_NETCTL_PRIO`, MRP at `AVB_NAPI_MRP_PRIO`, ATDECC at `AVB_NAPI_AVDECC_PRIO`, interactive at 2, the best effort at SCHED_OTHER nice 19 (`AVB_NAPI_BE_PRIO=0`); `napi` fails closed (no thread changed, `FAIL CLOSED` on stderr and daemon.err, S95avb stops) when a queue names no NAPI, a NAPI has no thread, a thread serves two queues or none, one NAPI ID names two queues, or `milan-napi` fails; the layout is checked first (queue counts `AVB_NAPI_RX_QUEUES`/`AVB_NAPI_TX_QUEUES`, a selector out of range, two roles on one queue, a required role without one, priorities out of the owner's order), and STRICT-PRIO's four TX channels are placed by `avb.env` alone; a failed `napi` turns threaded NAPI off again when it turned it on, and a thread that refuses its place puts every thread back; `napi-verify` fails each thread off its policy, priority, nice, CPU or cgroup, a relay thread off `AVB_RELAY_PRIO`, and either relay thread missing; the layout also refuses a selector that is no number and an order broken across RX and TX or around the relay; each thread put back is read back, and one that did not go back is named; `readback` prints an `unresolved:` line and fails for a queue without its NAPI or thread, a missing, empty or stale row, and a missing relay thread; S95avb stops when `pin` fails |
| `test-management.py` | any host (run by `selftest.sh`) | `avb-management.sh setup`, `check` and `exec` through the real `avb-irq.sh` and `avb-cgroup.sh`: on 3.96.11's tree setup fails closed and touches no thread, weight or group; on the TX NAPI ID patch's tree it demotes exactly RX 0 1 3 and TX 0 2 3 by queue, sets `sessions` to cpu.weight 100 and makes `bulk` at 10 |
| `test-milan-napi.sh` | any host with `cc` and `unshare -rnm` (run by `selftest.sh`) | `milan-napi` against the running kernel on a veth in a namespace of its own: a line for every queue (`napi 0 pid 0` for one that names no NAPI), and the NAPI_GET by ID that gives each `napi/<if>-<id>` thread's pid; `avb-irq.sh napi` on a real veth whose queues name no NAPI leaves threaded NAPI off (and makes no thread) when it was off, and leaves it on with its threads as they were when it was on (GRO on both); `avb-irq.sh usbnet` on a real veth standing in for `usb0` puts everything back when refused |
| `test-trace-skip-analyze.py` | any host (run by `selftest.sh`) | `trace-skip-analyze.py` on synthetic traces: the hold before a skip named (softirq, hard IRQ, a thread, the talker's own inline softirq), anchored on another thread with `--pid`, gzip saves, `--timerlat`, and the errors for a trace without a marker or a talker |
| `test-trace-skip.sh` | any host with `cc` (run by `selftest.sh`) | `trace-skip.sh setup`, `skips` and `teardown` with the real trigger on a fake tracefs and a fake media block: the buffers and events set, the trace frozen and saved at a skip, nothing saved on timeout, everything put back as found |
| `test-boot-chain.sh` | any host (run by `selftest.sh`) | what a fail-closed S95avb leads to on an A/B card, boot after boot, with the tree's S95avb, S99bootgood, S04watchdog and U-Boot's slot chooser (`res/ab/pb2-boot.cmd.in`): not marked good, rebooted at the deadline, the other slot after three boots, up without a stack when the other slot has no attempts left, `pin` failing alike; a healthy boot marked good; no deadline without `rauc.slot=`; the failed boot's evidence saved to `/data/log/failed-boot` before each deadline reboot, the newest 3 kept, under 2 MiB, nothing written with too little free space or no `/data`, the reboot not held by a hung copy, a good boot naming the entries and leaving them (`BUSYBOX=` runs it under BusyBox ash) |
| `test-napi-dump.py` | any host with `cc` and a patched kernel tree (run by `tools/local-ci.sh`) | the kernel's own `netdev_nl_napi_dump_one()` with ethcap 0023: every NAPI ID once, in descending order, with no warning, for the driver's order, queue restarts, a down/up and random list orders, in one message and split at every point |
| `test-ethcap-signal.py` | any host with `patch` (run by `selftest.sh`) | `res/tdm8-pb2/apply-ethcap-kernel.sh` stopped by SIGTERM or SIGINT at each of its writes into a stand-in kernel tree, the write done or cut short, in its final check and before its first write: every file as it was (one the series makes gone, none that was there removed), said so, and a run after it applies the series; with the copies it kept aside removed first, the files it cannot put back named and left, never removed |
| `test-relay-late.sh` | any host (run by `selftest.sh`) | `usb0`'s control relay placed late, at `S99usb_gadgets` (board/common), after `S95avb` started gPTP and the bridge, with the tree's `S95avb`, `S99bootgood`, `S99usb_gadgets` and `avb-irq.sh pin`: refused there, gPTP and the bridge stopped (`S95avb nostack`), recorded `refused` in `/run/avb/relay` and the slot not marked good; placed there, recorded `placed` and marked good only then; the gadget never up, not marked good with `AVB_CONTROL_RELAY=yes` |
| `test-prio-netns.sh` | any host with `unshare -rnm`, `tc` and `python3` (run by `selftest.sh`) | the traffic order: `avb-shaper.sh`'s layout and `avb-prio.sh` on a veth, both class B settings, on kernels with and without ethcap 0013; each frame kind's TX queue, port FIFO and RX flow, and a DSCP-marked IP flood kept on the best effort's RX flow (`docs/traffic-priority.md` §4) |

Python scripts use only the standard library, invoked as `python3 -I script.py`. Each adds its own directory to `sys.path` for shared modules.

`avtplib.py` handles pcap/pcapng, Ethernet/VLAN, AVTP AAF and WAV. `ramplib.py` implements the counting ramp.

---

## The bench

Roles, not machines. Evidence names these roles, never addresses or host names.

| Role | What it does |
|---|---|
| gPTP grandmaster | the time base every other role follows |
| AVB switch | an 802.1AS bridge with MSRP/MVRP; the PB2's link goes through it |
| Milan reference device | a Milan v1.2 talker and listener of known behaviour |
| I210 peer | a gPTP-synced host whose Intel I210 timestamps **every** received frame in hardware; the latency instrument |
| tap host | a passive tap on the PB2's link and the host that records it |
| controller | an ATDECC controller (binds streams, reads counters) |
| USB host | plays into / records from the PB2's UAC2 gadget with `aplay`/`arecord` |

The PB2 cannot be its own latency instrument: am65-cpsw timestamps only PTP
frames in hardware (it refuses `HWTSTAMP_FILTER_ALL`), so AVTP frame times are
taken on the I210 peer.

## Recording evidence

For every check, post on the change report:

1. the check ID (`F2.3`, `A3.5`, ...);
2. the exact command;
3. its output, or the log it wrote, ending in the `RESULT:` line;
4. for a capture, its `sha256sum`, and where the file is kept.

Thresholds the tickets mark *(proposed)* are the scripts' defaults; a change the
owner makes is passed as an option, and the option goes into the evidence.

Copy this directory to the board for the three shell scripts (they need nothing
outside BusyBox, `cyclictest`, `linuxptp`, `tc` and `ethtool`, all in the image).

---

## check-rt.sh ;  scheduling latency (F1.2)

```sh
# start the USB audio load from the USB host first (aplay of an 8 ch ramp into the gadget)
./check-rt.sh --duration 1h --load --iperf-peer <peer> --max-us 100
./check-rt.sh --parse /tmp/check-rt-<date>.txt            # judge a saved run again
```

`cyclictest -m -S -p 95 -i 200 -h 400 -q`, one thread per CPU; `--load` adds
`stress-ng --cpu 3 --io 1 --vm 1 --vm-bytes 64M`, `--iperf-peer` an
`iperf3 --bidir` client. **Pass:** every CPU's maximum <= `--max-us` (100 us
proposed). The raw output is kept (`--out`, default `/tmp/check-rt-<date>.txt`)
and its histogram is the evidence.

## milan-gptp-watch ;  the offset from the wire, whatever the gPTP daemon

`milan-gptp-watch` (installed with the bridge, built from `milan-linux/src/gptp_watch.c`) asks no daemon.

The check compares each received Sync’s hardware timestamp with its matching Follow_Up timestamp from the grandmaster. This judges all gPTP stacks using the same measurements:

```sh
milan-gptp-watch -i eth0 -d 600 -w 30 -l 203 -g <gm clock identity>   # F2.3 over 10 min
```

`-l` is the link delay to the switch (203 ns on the bench, as flexptpd and ptp4l both measure it; the watcher cannot see another process's Pdelay_Req transmit time).

**Pass** requires at least 90% of expected Syncs, all hardware timestamped.

At least 99.9% must have |offset| <= `-t` (100 ns). The grandmaster must remain unchanged and match `-g`.

On the bench over 10 min, with flexptpd: mean -2 ns, p99 26 ns, max 30 ns, 4801 of 4801 Syncs.

## check-gptp.sh ;  gPTP state and offsets (F2.2, F2.3, F2.5, F2.6)

```sh
./check-gptp.sh --expect-gm <gm clock identity>                  # F2.2: state only
./check-gptp.sh --expect-gm <gm> --window 1800                   # F2.3: offsets from the wire for 30 min
./check-gptp.sh --role master                                    # F2.6: the PB2 as grandmaster
```

The gPTP daemon is flexptpd (#19).

The state comes from its status block in `/dev/shm/flexptpd.<interface>` (`--name`), read with `milan-dp -g`: **pass** when `port_state` is SLAVE (MASTER with `--role master`), `as_capable` 1, `gm_present` 1 and the grandmaster is `--expect-gm` (ourselves as master).

With `--window`, `milan-gptp-watch` judges wire offsets against `--offset-ns` (100). Status is sampled every `--interval` seconds.

**Pass** requires a passing watch, unchanged port state, continuous asCapable, and link delay within +/-`--delay-spread-ns` (50) of its centre.

`--status-file` and `--watch-file` judge saved outputs instead.

## check-shaper.sh ;  the CPSW egress shaper (F3.1, F3.4)

```sh
# start one generator per traffic class under test, then
./check-shaper.sh --dev eth0 --expect-tcs 4 --expect-moving "0 1 2 3" --interval 10
```

With `avb-prio.sh` running, an untagged frame's class follows its EtherType,
not its `SO_PRIORITY`: `check-prio.sh` checks the classes in that order.

**Pass** requires an offloaded root `mqprio`, the expected traffic-class count, `mode:channel` and `shaper:bw_rlimit`.

`p0-rx-ptype-rrobin` must be off. Otherwise all host packets enter FIFO 0, bypassing class A/B shaping.

Under strict priority (ethcap 0025) the kernel refuses the `bw_rlimit`
shaper: class A's `cbs` is the only one. Judge that layout with
`check-prio.sh`.

Over `--interval`, every expected `tx_priN` counter must advance. mqprio maps traffic class N to port priority N.

`--no-drops` also fails on any `tx_priN_drop` increment.

## check-prio.sh ;  the traffic order at every scheduling point

```sh
# streams running and an ATDECC controller on the link, then
./check-prio.sh --dev eth0 --expect-class-a --expect-avdecc --interval 10
```

The order (`docs/traffic-priority.md`) is strict at every arbitration point,
highest first: class A, gPTP, MRP, ATDECC and MAAP, interactive, bulk. The
kernel must carry ethcap 0024-0034 and boot the ethcap device tree, which sets
the strict TX DMA layout and the DMA bus priority levels at probe.

**Pass** requires all of the following:

* **Kernel.** `rx_flows=8 zc_rx_flows=4 dscp_map=N q8_layout=Y`, four TX
  channels, the private flags `p0-rx-ptype-rrobin` off and
  `tx-dma-strict-bins` on, and `ethtool -S` showing the bins sent in channel
  configurations the firmware accepted (what the driver sent, not a register
  readback): `tx_dma_sched_bins_sent` 1, `tx0_dma_sched_bin_sent` to
  `tx3_dma_sched_bin_sent` 3, 2, 1, 0 (TX channel 3, class A, alone in PKTDMA
  scheduling bin 0; channel 2 in bin 1; 1 in 2; 0 in 3). The private flag
  `dma-bus-levels` on, every DMA channel on a bus priority level of its own,
  shown the same way: `dma_bus_levels_sent` 1, `rx_dma_bus_level_sent` 1,
  `tx0_dma_bus_level_sent` to `tx3_dma_bus_level_sent` 4, 3, 2, 0. No RPS on the port's
  RX queues, and `sa2ul` not loaded (no other PKTDMA channel in a bin).
* **Registers** (`check-q8-regs.awk`, `ethtool -d raw`): every port in fixed
  priority, P0 control and receive map as left, P2 `TX_PRI_MAP` `0x00007654`
  (channel c on FIFO c + 4), P0 `TX_PRI_MAP` `0x00007600` (toward the host,
  class A first, then priority 2, the untagged control frames), P2 with
  `DSCP_IPV4_EN` and `DSCP_IPV6_EN` on, an all-zero DSCP map (untagged IP at
  priority 0) and port priority 2 in `PORT_VLAN` (untagged non-IP frames at
  2; ethcap 0031), the P2 CIR and EIR of FIFOs 0 to 6 zero, FIFO 7's EIR
  zero and its CIR the one the driver writes for class A's `cbs` idle slope
  (rounded up, in units of CPPI_ICLK / 32768 bit/s; CPPI_ICLK read from
  debugfs `clk:13:0`, else 250 MHz), and no host channel rate (P0 CIR) set.
* **Root `mqprio`.** It is offloaded, with `avb-shaper.sh layout`'s class
  count (4), map and queues.
* **`cbs`.** One sits on class A's queue (`100:4`), offloaded; no other
  shaper (`tbf`, `htb`, `taprio`, ...) anywhere.
* **The shared queue.** A `prio` qdisc `10:` on `100:1` with three bands and
  `avb-shaper.sh`'s priomap (ATDECC/MAAP, then interactive, then bulk), and
  the queue's BQL `limit_max` at `AVB_BE_BQL_BYTES` (3028).
* **`avb-prio.sh`'s filters.** All seven egress filters (prefs 48001 to 48007)
  are present with their skb priority; their match counts are printed.
* **Steering rules** (ethcap patch 0013): AVTP at PCP 3 to RX flow 2,
  before ATDECC's, and no rule by PCP 2 (it would take untagged ATDECC at
  the port's priority 2); gPTP to flow 5; MSRP, MVRP and MMRP to
  flow 6; every other AVTP frame (ADP, AECP, ACMP, MAAP) to flow 4; IP at
  PCP 1 to flow 7. The driver's RFC 8325 DSCP map must be off
  (`ti_am65_cpsw_nuss.dscp_map` N). Any other rule must have an exact
  EtherType none of those classes or IP has (ARP, LLDP): a rule by
  destination or source MAC, by another VID, or on one of those EtherTypes
  with other keys can take some class's frames (a stream on any MAAP
  address, one talker) and is WRONG wherever it sits.
* **Over `--interval`:**
  * `tx_pri6` (gPTP) moves. So does `tx_pri4` (the shared channel) with
    `--expect-avdecc`, and `tx_pri7` (class A) with `--expect-class-a`.
  * `tx_pri0` to `tx_pri3` stay still (no channel), and no `tx_priN_drop`
    moves.
  * RX flow 5 takes interrupts, and flow 4 does with `--expect-avdecc`.
* **NAPI threads.** Each RX flow's and TX channel's thread is at its tier's
  priority and CPU (`avb.env`'s `AVB_NAPI_*`):
  * class A: TX at SCHED_FIFO 71 on CPU 1, RX at 68 on CPU 2;
  * on CPU 0, SCHED_FIFO: gPTP 66 (RX) and 64 (TX), MRP 58 and 57, ATDECC 39,
    the shared TX channel 38, interactive 2;
  * on CPU 0, time-shared at nice 19: bulk and the unused RX flows.

  No two SCHED_FIFO NAPI threads on one CPU share a priority.

`--files DIR` judges saved outputs. The TX channels' threads are listed by
`avb-irq.sh status`.

The measurement plan under load is in `docs/traffic-priority.md` §4. It
covers line-rate `iperf3` both ways, with TIMESTAMP_UNCERTAIN, AECP p99 and
class A at 8000 PDUs/s judged.

## check-usbnet.sh ;  the gadget's network receive off the audio CPUs (F5.6)

```sh
./check-usbnet.sh --dev usb0 --cpu 0 --interval 10 --ping <the USB host's address>
```

**Pass** requires every USB RX queue’s `rps_cpus` to select only `--cpu`.

The interface’s NAPI poll (`u_ether`, `ncm-patches/0003`) must run in a thread of its own, `napi/usb0-<id>`, allowed on `--cpu` alone. Without that thread, the unwrap and the transmit wake-ups run in the USB controller’s interrupt thread, ahead of the audio’s isochronous requests.

At least `--min-packets` frames must arrive during `--interval`. They must wake the poll’s thread, and no other CPU’s `backlog_napi` thread. `--ping` or host SSH logins can generate traffic.

On `PREEMPT_RT` that thread runs the frames' network stack under its CPU's softirq lock, which the USB controller's interrupt threads take beside the playout (`avb.env` `AVB_USB_NET_CPU`).

`--files DIR` judges saved readings.

## aaf-analyze.py ;  the AAF streams of a capture (A3.1, A3.2, F3.4, F4.3)

```sh
python3 -I aaf-analyze.py cap.pcap --stream <id> \
    --expect-rate 8000 --expect-frames 28800000 --expect-step-ns 125000 --step-tol-ns 1 \
    --expect-format INT_32BIT --expect-channels 8 --expect-nsr 48000 --expect-spf 6 \
    --expect-bit-depth 32 --expect-vid 2 --expect-pcp 3 --wav payload.wav
```

Reads pcap or pcapng (ns or us timestamps, VLAN tags kept).

Per stream ID, the report includes:

- Frame counts and rates on capture and AVTP clocks.
- Sequence gaps, duplicates and `tv=0` frames.
- AVTP timestamp-step minimum, maximum, mean, standard deviation, and failures of `--expect-step-ns` +/- `--step-tol-ns`.
- Arrival intervals and absolute-deviation p99/p99.9.
- AAF format, nsr, channels_per_frame, bit_depth, stream_data_length, and the implied samples per frame.

**Pass:** no sequence gap or duplicate, `tv=1` on every frame, and every `--expect-*` met.

The capture-clock rate tolerance is `--rate-tol-ppm` (100) since a tap's clock is not gPTP; `--expect-frames` (exact count, +/-1) is the 1-hour form of A3.1.

`--wav` writes the payload of one stream as a little-endian PCM WAV (nothing is filled in for lost frames, so `ramp-check.py` sees them).

## ramp-gen.py / ramp-check.py ;  bit-exact audio (F5.2, A3.4, A4.2, A5.2)

```sh
python3 -I ramp-gen.py ramp.wav --channels 8 --rate 48000 --seconds 600
aplay -D hw:UAC2Gadget,0 ramp.wav                                     # USB host, into the PB2
python3 -I aaf-analyze.py cap.pcap --stream <id> --wav payload.wav    # off the wire
python3 -I ramp-check.py payload.wav --min-seconds 590
```

Sample *(n, c)* is `((n mod N) * C + c) << shift`, so every channel carries its own index and every frame its counter.

`ramp-check.py` skips leading silence or garbage until it finds the ramp, then requires every frame to carry the next counter on every channel.

It reports dropped and repeated frames, bit errors per channel, silent frames inside the ramp, and the first discontinuity (the file frame index and the ramp counter).

Trailing silence is the player stopping and is not counted.

**Pass:** no drop, no repeat, no bit error, no silence inside the ramp (`--allow-silence` relaxes the last), and at least `--min-seconds` checked.

For a path that is 24-bit inside, generate and check with `--shift 8`.

## latency-peer.py ;  talker latency (A3.5, A3.6)

```sh
# on the I210 peer, gPTP-synced, hardware timestamps on the PHC time scale:
tcpdump -i <nic> -j adapter_unsynced --time-stamp-precision=nano -w cap.pcap
python3 -I latency-peer.py cap.pcap --pto-ns 2000000 --lead-ns 125000 --max-us 2000 [--transit-ns N] [--csv per-frame.csv]
```

Per AAF frame with `tv=1`: `latency = (rx_ts mod 2^32) - (avtp_timestamp - PTO)`, wrap handled, minus `--transit-ns`.

AVTP time is sample ingress time plus PTO. The result therefore includes bridge latency and wire/switch transit.

Measure transit back-to-back and supply `--transit-ns`, or report it alongside latency.

**Pass:** max <= `--max-us` (2000, the epic's target) and no latency below `--lead-ns`'s negative.

The PB2's talker sends each frame 125 us before its slot (`milan-mediad -w`), so its latencies reach down to -125 us.

Below that, the peer is not on the talker's gPTP time (or the PTO or the lead is wrong): no frame leaves earlier.

Percentiles are resolved to 100 ns; a microsecond capture is good to 1 us.

---

## trace-skip ;  what holds CPU 1 around a talker skip (trace kernel only)

On the developer [trace kernel](../../docs/developer/trace-kernel.md): `trace-skip-capture.sh` freezes the kernel's
trace when a talker skips a slot and `trace-skip-analyze.py` names the longest work on the talker's CPU before it.
Runbook: [trace-skip.md](trace-skip.md).

## Self-test (V1.1, V1.2, V1.3)

```sh
validation/pb2-tsn/selftest.sh                 # about 15 s and ~1 GB of temporary space for V1.3
validation/pb2-tsn/selftest.sh --skip-v13
BUSYBOX=/path/to/busybox validation/pb2-tsn/selftest.sh   # the board scripts under BusyBox ash/awk
```

- **V1.1** every script gives the expected verdict on the committed samples,
  including at least one failing sample per script, and `ramp-gen.py` reproduces
  `samples/ramp-pass.wav` byte for byte. Where unprivileged user namespaces
  are available (`unshare -rnm`), `test-prio-netns.sh` checks the traffic order
  frame by frame (under BusyBox too).
- **V1.2:** `latency-peer.py` checks injected delays from 150 us to 3.1 ms, including one negative delay and a 32-bit AVTP wrap.

  Nanosecond captures must be exact; microsecond captures allow 1 us error. Negative delay passes within `--lead-ns` and fails beyond it.
- **V1.3:** a ten-minute, eight-channel ramp contains one dropped frame, one repeated frame, and one flipped bit at channel 5, bit 17.

  `ramp-check.py` must identify only those defects, with their file-frame indices and ramp counters.

## Samples

`samples/make-samples.py` regenerates every fixture (fixed seeds, so the output is identical each time).

They are synthetic: the text fixtures follow the output formats of `cyclictest`, `tc` and `ethtool`, and the captures are built frame by frame.

The gPTP fixtures are real outputs from the bench, not generated.

When the bench produces real outputs, add them next to these and extend the self-test to cover them.

| Fixture | Judged by | Verdict |
|---|---|---|
| `cyclictest-pass.txt` / `-fail.txt` / `-truncated.txt` | `check-rt.sh` | pass / one CPU at 137 us / no summary |
| `gptp-status-slave.txt` / `-listening.txt` / `-master.txt` | `check-gptp.sh --status-file` | pass (and fail against a wrong GM) / fail / pass as master |
| `gptp-watch-pass.txt` / `-fail.txt` | `check-gptp.sh --watch-file` | pass (flexptpd, 10 min, p99 26 ns) / fail (another stack, 87.5 % within 100 ns) |
| `shaper-pass/`, `shaper-fail-{rrobin,nooffload,notmoving}/` | `check-shaper.sh --files` | pass / fail each |
| `usbnet-pass/`, `usbnet-fail-{unsteered,woken,rps,notraffic,nopoll,napicpu,napiidle}/` | `check-usbnet.sh --files` | pass / fail each |
| `prio-q8-pass/`, `prio-q8-fail-{layout,nocbs,drops,steer,napi,affinity,dscp,registers,bins,p0map,shared,tbf,tie,sa2ul,unused-fifo}/` | `check-prio.sh --files` | pass / fail each (strict priority, ethcap 0025) |
| `prio-q8-fail-{eir7,eir7-missing,cir7-one,cir7-other}/` | `check-prio.sh --files` | fail each: FIFO 7's EIR nonzero or missing, its CIR not the cbs idle slope's |
| `prio-q8-fail-rule-{classa-maap-dst,classa-dst2,classa-pool-dst,talker-src,gm-src-drop,classa-vid,aecp-unicast,interactive-vid}/`, `prio-q8-pass-extra-{rule,arp-dst}/` | `check-prio.sh --files` | fail each: a rule at 14 that can meet some owner class's frames; pass: ARP rules |
| `prio-pass/`, `prio-fail-{layout,nocbs,drops,steer,napi}/` | `check-prio.sh --files` | pass / fail each (destination rules, a kernel without ethcap 0013) |
| `prio-pass-ethertype/`, `prio-fail-{dscp,etype-order,etype-steer}/` | `check-prio.sh --files` | pass / fail each (EtherType rules, ethcap 0013) |
| `aaf-pass.pcap` | `aaf-analyze.py` (+ `ramp-check.py` on its payload) | pass |
| `aaf-fail.pcap` | `aaf-analyze.py` (+ `ramp-check.py` on its payload) | a lost frame, two `tv=0`, two bad steps |
| `ramp-pass.wav` / `ramp-fail.wav` | `ramp-check.py` | pass / one dropped frame at counter 1000 |
| `latency-pass.pcap` / `latency-fail.pcap` | `latency-peer.py` | pass / one 2.5 ms frame |

The final ethcap 0013 fallback sends every PCP to best effort unless an
EtherType rule matches. `python3 test-cpsw-prio-default.py <patched-linux>`
compiles the actual driver function against recording register stubs (64
cases); the old map is a failing plant. `test-prio-netns.sh` models 1152 IP
frames across both IP versions, all DSCPs, untagged and all eight PCPs. Its
RX result is a model, not a hardware measurement; the board plan in
`docs/traffic-priority.md` remains required.

The early-boot fixtures include `test-avb-early.sh` for policy and service failures,
`test-avb-restart-min.sh` for the `S95avb restart` call order and its failures, and
`test-avb-ifup.sh /path/to/pb2-patched-host-busybox` for both traffic directions, custom ifup and management IPv4.
Run `python3 test-avb-policy.py PATCHED_KERNEL OUTPUT_DIRECTORY` for the CPSW admission and ALE allocation model.
The egress fixture `samples/prio-q8-pass/filters-tc.txt` is the output of `tc filter show dev eth0 egress`
after running the shipped classifier on a private veth. The ADP wire suite runs with `make check-adp-ready`.
Run `test-avb-egress.sh` on a Linux host with unprivileged user/network namespaces and tc.
It sends two gPTP frames and checks both queue counters, the marked USB relay policy and refusal of conflicting filters.
The PB2 kernel build runs the driver model after applying the Ethernet Cap patch series.
