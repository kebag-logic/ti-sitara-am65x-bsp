# milan-linux: the PocketBeagle 2 USB-to-Milan bridge daemons

Path A of the PB2 TSN work (issue #1): Milan on the PocketBeagle 2 Ethernet Cap
without PipeWire, running **the same control-plane implementation as the RISC-V
end station**.

| Program | What it is | Reference |
|---|---|---|
| `milan-ctrld` | the Milan control plane: milan-fpga's Mark II control-plane firmware ([milan-fpga#665](https://github.com/kebag-logic/milan-fpga/issues/665)), unchanged, on a soft fabric: ADP, ACMP, MAAP and AECP with its saved state | #8, #13, #29 |
| `milan-mediad` | the media plane: the AAF talkers and the CRF talker fed by the UAC2 gadget, on the media clock; the AAF listeners that feed the gadget back through one playout; the CRF input; and the servos that steer the USB host | #10, #11, #12 |
| `milan-napi` | which kernel thread serves each queue of an interface (the netdev netlink family), for `avb-irq.sh` | |
| `milan-dp` | prints the datapath block `milan-ctrld` publishes and the media block `milan-mediad` publishes | #8 |
| `milan-bridge.sh` | starts and stops them; `S95avb` runs it for `AVB_STACK=native` | #8 |
| `milan-gptp-watch` | judges gPTP from the wire, whichever daemon runs it: the PHC's offset from the grandmaster, from the board's hardware receive time of each Sync and the time its Follow_Up carries | #4 |

## How the RISC-V firmware runs on Linux

On the RISC-V end station, the control-plane firmware reaches the FPGA fabric only through `sw/firmware/ctrl/mbx/mbx_hal.h`: `read32`, `write32` and `wait` on the packet mailbox.

The fabric supplies the RX rings and the ingress filter, the TX merge, the timer bank, the link level and the gPTP plane.

On the PB2, those three calls land on milan-fpga's own C model of the fabric side of the mailbox (`sw/firmware/ctrl/host/mbx_model.c`).

The mailbox suite grades that model against the RTL.

`src/softfab.c` then feeds the model from Linux:

| Fabric duty | On Linux |
|---|---|
| ingress filter, RX rings | `AF_PACKET` on `eth0`. A BPF prefilter passes AVTP control subtypes, MSRP and MVRP; the model's own full-tuple filter does the rest |
| TX merge | each frame the model sends goes out on the socket inside the write that committed it |
| timer bank, TICK | the model's millisecond clock, advanced to `CLOCK_MONOTONIC` on every wake |
| link level | rtnetlink (`IFF_UP` and `IFF_RUNNING`) |
| gPTP plane | `flexptpd`'s status block `/dev/shm/flexptpd.<interface>` (`-g`), read every 100 ms under its seqlock (`src/gptp_shm.c`): the grandmaster and asCapable |
| interrupt and sleep | `epoll`, with a timeout at the model's next deadline |
| datapath CSR window | `/dev/shm/milan-datapath` (`src/datapath.h`): the MAAP range, each STREAM_OUTPUT's stream and presentation time offset, each STREAM_INPUT's settled stream, and every stream port's dynamic map |
| the face block (contract 2.3): AECP's observations and settings | the model's far side (`src/aecp_far.c`): GET_STREAM_INFO, GET_AVB_INFO, GET_AS_PATH and GET_COUNTERS from the datapath block, flexptpd's block and milan-mediad's media block; SET_STREAM_FORMAT's verdict; map edits taken once milan-mediad routes that direction by the maps; every commit acknowledged ([AECP-STATUS.md](AECP-STATUS.md)) |

Firmware sources come from the milan-fpga revision in `milan-fpga.pin`. Compilation uses its gate flags: C11 and `-Wall -Wextra -Werror -pedantic`.

Every unit includes the board shape (`config/srp_entity_gen.h`) and `CTRL_HOST_PLATFORM`, matching the split platform's image build.

Boot follows the split platform in `sw/firmware/ctrl/plat/ctrl_plat.c`:

1. Verify the generated AEM image's CRC.
2. Compose ADP, ACMP, MAAP, and AECP with its face.
3. Apply saved state through AECP's owner.
4. Open the mailbox while holding ADP.
5. Attach SRP, release AECP, then release ADP (Milan v1.2 5.6.1).

SRP is milan-fpga's F4 adapter (`sw/firmware/ctrl/srp/srp_mbx.c`) over lwSRP (MSRP and MVRP, `-DLWSRP_MILAN=1`), as the split platform attaches it; `-n` leaves it out (see "No SRP" below).

`config/endstation_pb2_bridge.yaml` uses milan-fpga's descriptor-only host profile, `board.target: host` ([milan-fpga#983](https://github.com/kebag-logic/milan-fpga/issues/983)).

AAF STREAM_INPUT/OUTPUT 0..3 carry 8, 8, 8 and 8 channels. CRF occupies index 4 in each direction.

ADP advertises five sources and five sinks under the model ID configured in `config/entity.conf`.

The configured model ID reflects the descriptor shape and name strings. First boot migrates supported predecessor journals according to `src/model_update.h`.

Every stream port's map is dynamic, the outputs' too (Milan v1.2 5.3.3.9): no AUDIO_MAP descriptor.

`tools/fetch-milan-fpga.sh` and the Buildroot package apply the board's changes to the pinned tree, `patches/milan-fpga/*.patch` in order:

| Patch | What it changes |
| --- | --- |
| `0001-ctrl-host-shape-1-5-5` | the host platform takes the shape (1, 5, 5) |
| `0002-host-mbx-model-rate` | a host sets its own AECP ingress bucket per channel (`milan-ctrld -R`), and learns when a held record is due |
| `0003-aecp-maps-while-running` | `aecp_config.maps_while_running`: an output map edit is taken while its stream runs, and GET_MILAN_INFO sets TALKER_DYNAMIC_MAPPINGS_WHILE_RUNNING (Milan v1.2 5.3.9.1, Table 5.20) |
| `0004-srp-stream-info-words` | GET_STREAM_INFO reports what SRP registers and declares: an input's accumulated latency, and a Talker Failed's failure code and bridge ID on either side (5.4.2.10) |
| `0005-acmp-save-before-response` | tsn-c-stack's ACMP (`third_party/tsn-c-stack`): a BIND_RX's or UNBIND_RX's changed binding reaches `acmp_env.persist` before its response is offered (Milan v1.2 5.5.3.5.3; tsn-c-stack ACMP-14, dropped once the pin moves past it) |
| `0006-srp-unbound-talkers-registered` | the receive filter registers the Talker declarations of StreamIDs no sink binds too, from blocks of their own (64 on a host platform, none on the FPGA), as a full participant does (802.1Q-2018 10.7.8). A later binding then finds its StreamID's registration and declares Listener Ready at once (Milan v1.2 5.3.8.5), not at the bridge's next LeaveAll, 10 s and more later. No LeaveAll is asked: it comes only from the leavealltimer (10.7.9, Table 4.3) |
| `0007-srp-output-listener-notices` | a STREAM_OUTPUT's GET_STREAM_INFO is notified when the Listener SRP registers for its stream changes: Ready, Asking Failed or gone (REGISTERING, REGISTERING_FAILED; Milan v1.2 5.4.5.2, Table 5.22) |
| `0008-srp-tx-state-asking-failed` | a talker's GET_TX_STATE_RESPONSE sets REGISTERING_FAILED while SRP registers a Listener Asking Failed for its stream, as its GET_STREAM_INFO does (Milan v1.2 5.5.4.3, Table 5.47) |
| `0009-srp-redeclare-within-two-leaveall-periods` | a Talker whose destination changed (MAAP lost its range) is declared again 29.5 s after its Leave's request, so 29.23 to 29.77 s after the Leave on the wire, within the two longest LeaveAll periods (30 s) the owner's ruling on #951 bounds that gap by, where #951's count put it at 30.27 s at (1, 5, 5); IEEE 802.1Q-2018 35.2.2.8 asks at least 20 s |
| `0013-acmp-expiry-after-the-commands` | the ACMP adapter serves a timer expiry at the pass's poll, after the commands the pass took: a BIND_RX that arrives with the old binding's probe timer replaces the binding first, so no probe of that binding follows the BIND_RX on the wire (Milan v1.2 Table 5.33). `tests/acmp-bind-probe.py` checks it |
| `0014-aecp-identify-notification` | a press that starts identification sends IDENTIFY_NOTIFICATION (IEEE 1722.1-2021 7.4.39, Milan v1.2 5.4.5.4) after its SET_CONTROL fan-out and each second while it lasts, as la_avdecc takes one: to 91:e0:f0:01:00:01, controller_entity_id 90:e0:f0:ff:fe:01:00:01 (IDENTIFY.md). `tests/test_identify.c`, `test_identify_timeout.c` and `identify_integration.py` check it |
| `0015-builder-vendor-prefix` | the builder's hash-derived `entity_model_id` takes its vendor prefix as a parameter, a 24-bit OUI or a 36-bit OUI-36 (`entity.vendor_oui`, up to 6 or 9 digits); undeclared it is the OUI it was, and the board's pinned model ID does not move. milan-fpga's `test_builder.py` gate 8b checks it |
| `0016-loop-mrp-first` | a host build that defines `CTRL_LOOP_MRP_FIRST`, as milan-ctrld's does, takes the board's traffic order in the control loop (`ctrl_loop.h`, MRP FIRST): each pass serves SRP's MSRP and MVRP records first, in the drain slice the tiers give it, then AECP's and the other ATDECC channels'; an owed MRPDU build is given whole after any pass; MRP's polls run first. An FPGA image cannot define it. `tests/test_loop_order.c` and `tests/run-netns-aecp-mrp-storm.sh` check it (docs/traffic-priority.md) |
| `0018-adp-reenable-after-link-up` | adds `adp_enable_after_link_up` to tsn-c-stack's ADP. milan-ctrld no longer calls it: a start is a startup. The previous image's milan-ctrld, which `make check` builds on the same tree, does |
| `0020-builder-cluster-names` | the builder takes whole AUDIO_CLUSTER object_names from `audio_interface.cluster_names` (`input`, `output`: one name per interface channel, 1 to 64 octets) instead of the role-derived "USB Out 0", and the CRF streams' names from `clocking.crf_sink_name` and `clocking.crf_output.name`. Without the keys the names are as before. The PocketBeagle 2 bridge config names clusters and streams "AVB In 01".."AVB Out 32", as its USB channels are named (docs/usb-names.md) |
| `0022-maap-reprobe-held-range-after-link-return` | tsn-c-stack's MAAP: the range held when the link goes down is probed again when it returns, with the whole walk (four PROBEs 500 to 600 ms apart, then ANNOUNCE), instead of a new draw: a range supplied with PortOperational! replaces generate_address (IEEE 1722-2016 Table B.7 note a). Every Talker then keeps its destination, its MSRP FirstValue, and is declared again as soon as the range is valid, not after patch `0009`'s 29.5 s hold-off. A loss during those PROBEs keeps the range. A conflict draws a new one, whose Talkers wait out the hold-off as before; Begin! forgets the held range. `tests/run-netns-maap-reprobe.sh` and tsn-c-stack's `tests/test_maap.cpp` check it |
| `0023-maap-accept-zero-source` | tsn-c-stack's MAAP: a PROBE, DEFEND or ANNOUNCE from the all-zero source address is a peer's like any other; it was dropped as malformed, so a range such a peer held was claimed over it. Its address is compared as any other is (IEEE 1722-2016 B.3.6.4). As the lowest one it wins when both probe the same range; a bridge that holds its range answers such a PROBE with a DEFEND and keeps it. A group source address is still refused. tsn-c-stack's `tests/test_maap.cpp` checks it |
| `0024-aecp-tests-four-stream-ports` | tests only: ADD_AUDIO_MAPPINGS and GET_AUDIO_MAP on an entity with four stream ports each way. An output stream's channel that one port feeds is refused to every other port, and one refused mapping refuses the whole command; an input's channel may feed clusters of every port. The first SET_STREAM_FORMAT of a default format is saved and notified, a repeat is not. It also completes an initializer in `test_aecp.cpp` that patch `0003` left short |

`tools/gen-config.sh` generates every file milan-ctrld reads about the entity from it, through milan-fpga's own generators: `entity.conf` (the ADP fields, `adp_entity.py`), `aecp_entity_gen.h` (the AEM image, `aecp_entity.py`), `srp_entity_gen.h` (the shape header, `srp_entity.py`) and `nvm_shape_gen.h` (the store's shape).

`make check` regenerates them and refuses a stale one.

The entity ID is the EUI-64 of `eth0`'s MAC, the builder's `mac-derived` rule: milan-ctrld puts it, and the MAC, in the image's three mac-derived fields after it verifies the generated image.

The integrator's ports (`src/milan_ctrld.c`):

| Port | Today |
|---|---|
| `acmp_env.locked` | AECP's lock (the bridge, `ctrl_app_aecp.c`) |
| `acmp_env.source` | stream ID = the MAC, then the source index; destination = MAAP base + index; VLAN `AVB_VLAN_ID` |
| `acmp_env.srp` | the settled stream, published in the datapath block; SRP's composition wraps it and declares the listener |
| SRP's licence | each source's, published in the datapath block (`licensed`): a talker sends only while it is licensed |
| `acmp_env.persist` | the binding's record posted to the binding log's writer thread (`src/binding_log.h`), which writes it with one fdatasync per burst behind the response, within its window (`env_persist`; Milan v1.2 5.5.3.5.3; the window below) |
| `acmp_env.changed` | logged; the bridge notifies AECP's controllers |
| `maap_allocation` | published in the datapath block |

## The stream layout

`milan-mediad -c 32 -t 8,8,8,8 -l 8,8,8,8` partitions the 32 gadget channels in stream order.

AAF output k carries playback channel run k. AAF input k fills capture channel run k.

The CRF output and input follow them (STREAM_OUTPUT and STREAM_INPUT *n*, after the *n* AAF streams).

Without `-t` and `-l`, one stream each way carries all `-c` channels.

On the SK-AM62B-P1, `-j PCM` adds the headphone jack: the clusters of the last input's STREAM_PORT_INPUT (`-p`) past its run play into the codec's PCM, through a rate converter on the media clock ([bring-up checklist, the jack output](../docs/integrator/bring-up-sk-am62b.md#the-jack-output)).

`milan-bridge.sh` takes the layout from `avb.env`.

## Dynamic maps

Every stream port's map is dynamic, on the inputs and on the outputs (Milan v1.2 5.3.3.9).

The model's default map is the runs above.

A controller changes a map with ADD_AUDIO_MAPPINGS and REMOVE_AUDIO_MAPPINGS.

AECP's core checks each mapping against the model (`aecp_maps.c`):

* the stream channel is in the stream's current format;
* the cluster is in the port, and the cluster channel in the cluster;
* an output stream channel has one source across all output ports, and an
  input cluster channel one stream channel;
* an edit is taken whole or not at all.

milan-ctrld publishes each port's map in the datapath block (`input_maps`, `output_maps`) at boot, after the saved state is applied, and after each edit.

Cluster offset *c* of the port of stream *p* is the USB channel at offset *c* in stream *p*'s run.

* **The talker** (`talker.c routes_of`) sends USB playback channel offset(*p*) + *c* in channel *j* of output *s*, for each row {*s*, *j*, *c*, 0} of output port *p*.

  A channel no row names carries silence.

  It reads the maps every 10 ms and sends by a new map from the next slot.

  Its streams keep their sequence numbers, timestamps and mr: an edit is taken while they run, and GET_MILAN_INFO says so (TALKER_DYNAMIC_MAPPINGS_WHILE_RUNNING, Milan v1.2 5.3.9.1).
* **The listener** (`listener.c routes`) plays channel *j* of input *s* into USB capture channel offset(*p*) + *c*, for each row {*s*, *j*, *c*, 0} of input port *p*.

  A stream channel can play into several capture channels, and a capture channel no row names stays silent (5.3.10.1).

Map edits wait for media support. milan-ctrld returns NOT_SUPPORTED while `maps_supported` (inputs) or `talker_maps_supported` (outputs) is zero.

An accepted AECP map must match the wire and host routing.

The saved maps are restored at boot whatever milan-mediad says: they are what a controller set, and milan-mediad routes by them once it starts.

## The talker: USB to Milan (#10, #11)

`milan-mediad` sends every output on the **media clock**, not the USB host's, from one thread.

The media clock is the board's timeline of 48 kHz frames (`src/media_clock.h`): the slot of frames *f* to *f* + 5 is at gPTP time *t* = time_of(*f*).

Each slot reads six frames per gadget channel. Each streaming output gets one AAF PDU containing its channel run, timestamped t + PTO.

At every 96th frame it also sends the CRF PDU, one timestamp, *t* + PTO (Milan v1.2 7.3.2).

The timeline follows CLOCK_DOMAIN 0's CLOCK_SOURCE (Milan v1.2 5.3.11.1,
7.2.2), as milan-ctrld publishes it in the datapath block:
* **0, INTERNAL:** frame f lies at f × 1e9 / 48 000 ns on the absolute grid.

  Entities deriving their media clock this way share its sample phase.

  The timestamps step by exactly 125 000 ns and 2 000 000 ns.
* **1, the CRF input, or 2 + *k*, AAF input *k*:** the clock that input's talker stamps.

The receive path publishes the input run, latest timestamp, and sample count since the run began.

Once the run reaches 200 ms, milan-mediad updates its timeline every 100 ms using the mean period.

The timestamps advance by six and 96 input samples. The level servo brings the USB host's capture rate onto that timeline.

Playout uses the same frames, preventing jumps for streams on that clock.
* **The input's clock lost:** the timeline holds over at the last period,
  unlocked.
* **Restarts:** another CLOCK_SOURCE, or a new run of the input, is a media clock restart.

Each stream toggles mr from that slot onward, incrementing MEDIA_RESET. A toggled mr stays for at least eight PDUs (IEEE 1722-2016 4.4.4.3): a restart that comes sooner toggles it at the output's ninth PDU.

The new anchor preserves timing within half a frame, or three frames when returning to INTERNAL. Streams and playout continue running.
* **Reported:** in the media block's `clock` (`clock_source`, `clock_locked`, `clock_rate_ppb`, `clock_restarts`).

  CLOCK_DOMAIN 0's LOCKED and UNLOCKED count it on an input; on INTERNAL the domain is always locked.

  The slot's PDUs leave in one send: an AF_XDP socket on the class A TX queue with `-x` (zero-copy on the Ethernet Cap kernel), else one `sendmmsg`.

  The socket kicks the kernel whenever its TX ring holds descriptors the kernel has not taken, not only when a send added some.

  Otherwise a ring left full while the port was down would never be woken again, and the streams would stay silent after an `ip link set eth0 down/up` (`tests/test_xsk.c`).

  What that ring holds was queued before the outputs stopped, and would go out seconds late, ahead of the new PDUs. The Ethernet Cap kernel's CPSW driver drops it as the port opens again, before anything can send it (the BSP's `res/tdm8-pb2/ethcap-patches/0039`); the kernel's copy mode sends it.

  The talker keeps its socket while its outputs stop and start again, and logs the step that failed if AF_XDP cannot be opened, before it sends on the packet socket (`tests/run-netns-talker-ring.sh`).

  The host keeps that buffer at a steady level because of the **servo** (`src/servo.c`).

  A PI controller on the buffer level writes the gadget's asynchronous feedback, `Capture Pitch 1000000`, and the host's rate follows it, whatever the offset between the host's USB clock and gPTP.

  No frame is resampled, dropped or repeated: the stream is bit-exact.

  The talker only posts the value; a thread of its own (`milan-pitch`, an ordinary one on the housekeeping CPUs) writes the control, and the playout's pitch likewise (`src/audio_alsa.c`).

  On `PREEMPT_RT` a control write waits, unboosted, for every process reading the card's controls (an `amixer` run), and a real-time thread must not (`tests/test_audio_alsa.c`).

| Setting | Default | What it is |
|---|---|---|
| `-L` (`AVB_TALKER_LEVEL`) | 48 frames | the level the servo holds, and the bridge's own latency from a USB packet to its PDU. The board's profile holds 144 (3 ms): with the 2 ms PTO, about 5 ms from the USB host to presentation, the owner's bound. It rides a host that stops sending for 2 ms, not 3 (`tests/test_cushion.c`). 24 (500 us) ran dry behind the bench host's USB delivery gaps |
| `-M` (`AVB_TALKER_LEVEL_MAX`) | 192 frames | the level past which frames are dropped (an overrun); `milan-bridge.sh` passes `-L` + 144 unless the profile sets it. A level that leaves under 2 ms of the gadget's capture buffer free is lowered at start (`src/cushion.h`) |
| `-o` (`AVB_PTO_NS`) | 2 000 000 | the outputs' default presentation time offset (Milan v1.2 5.3.7.6). A controller's SET_STREAM_INFO sets one output's; milan-ctrld saves it and publishes it in the datapath block, and the output's next stream uses it |
| `-P` (`AVB_MEDIAD_PRIO`), `-a` (`AVB_RT_CPU`) | 70, CPU 3 | the talker thread: SCHED_FIFO, on the core the `ethcap` label isolates. The priority is 1 to 99 in plain digits, 0 for none; `+70`, `070` or `70x` is refused, as `avb-irq.sh` refuses it (`tests/fifo-prio.txt`) |
| `-w NS` | 125 000 | each slot's PDUs are sent this long before the slot's time: one class A interval. The talker wakes then, never sooner, so a wake up to 125 us late still sends them on time (the board's real-time wakes run up to about 60 us late). Their presentation time counts from the time they are sent for, the slot's time less the lead, plus the fixed delay (`-F`) and the PTO. A PDU that leaves more than 50 us after its slot's time counts in `talker_late` |
| `-F NS` | 125 000 | the fixed delay every PDU's presentation time adds to its PTO (Milan v1.2 5.3.7.6, 0 to 125 us): the time a PDU is sent for is when it is due at the talker's ingress, and it leaves later, by the wake's latency, the slot's build, and the shaper, which spreads a slot's PDUs over most of the class interval at the reserved rate. A Listener takes a PDU up to the PTO plus 126 us before its presentation (IEEE 1722-2016 4.4.4.5, Milan v1.2 4.3.5.2), so one sent no sooner than its time keeps inside that at any fixed delay up to 125 us, and the most a PDU may leave after its time is the PTO plus the fixed delay: 250 us at a PTO of 125 us |
| `-G NS` | the link's pace | slots are scheduled 125 us - NS apart. At the pacing check, before the kernel's path, each gap is at least that less 20 us, and ten slots span at least nine such spacings less 1 us; the window can delay later slots and slow recovery. So a late wake sends no burst: each stream leaves as its own credit-based shaper would send it (`src/talker.h`). The default NS is a 1522-octet frame's time at the link's rate (`-B`, or the interface's), 12.176 us at 1 Gb/s; 0 turns it off. An AVB bridge polices each class A stream at one PDU per 125 us interval, and the class's own shaper shapes the class, not a stream. The wait sleeps, and spins only its last 20 us, so a NAPI thread sharing the talker's CPU below its priority still runs between a catch-up's slots when the slots leave it time (`src/pace.h`) |

* **gPTP time** is the PHC, which flexptpd steers onto the grandmaster.
  Nothing steers the system clocks (there is no `phc2sys`), so
  `src/gptp_time.c` maps `CLOCK_MONOTONIC_RAW` (a vDSO read) onto the PHC
  with a model:
  - it is measured once a second with `PTP_SYS_OFFSET_EXTENDED` on
    `CLOCK_MONOTONIC_RAW`;
  - it is a least-squares line over the last 16 measurements, anchored at the
    newest;
  - a measurement that misses it by more than 20 us is a clock step, and the
    window starts over. A step that flexptpd counted is a jump, however small,
    which the talker reads together with the time;
  - The model has two copies under a seqcount latch. An ordinary-priority measuring thread updates them in turn. Real-time readers use the copy not being written.

    So a reader never waits for the writer.

    With a plain seqlock, a writer preempted mid-update left the SCHED_FIFO readers spinning on their cores; on the playout's core that kept the USB controller's interrupt thread off it, and isochronous microframes were missed both ways, a few frames lost every minute or two.

`tests/test_gptp.c` holds the model within 250 ns of a PHC running 36.9 ppm fast under +/-200 ns read noise.

It also verifies that stopping the writer mid-publication cannot block a reader.

The miss of each measurement is reported as `gptp_residual_ns`.
* **The talker's states.** PRIMING sends silence until the buffer holds its level.

  RUNNING sends 6 frames per PDU, or silence on an underrun, and drops frames past `-M` (an overrun).

  The level is judged as the slot saw it: frames that arrived because a wake was late are not an excess.

  IDLE begins when no new frame has arrived for 10 ms, not when the buffer is empty, since a host that stops can leave a few frames.

  It drops them, sends silence, and puts the pitch back at nominal.
* **Sleeping, and gPTP jumps.** Each slot's wait, to `-w` before its time, is measured in gPTP time and slept on `CLOCK_MONOTONIC`, which no clock step moves.

  When flexptpd steps the PHC (its first lock, a grandmaster change), the slots start over on the new time as soon as the time model has measured it, whatever the step's size or direction.
  Each output, the CRF output too, toggles mr once and counts one MEDIA_RESET; its sequence numbers run on, and its PDUs carry tu for 2 s.
  The trigger is flexptpd's own step count, so a clock that slews, however fast, restarts nothing, and the smallest step still does.

  Steps less than 100 ms apart may be measured together. They are then one restart, as no PDU had a time between them.

  milan-mediad logs each step to syslog, `gPTP time stepped by` and the ns.

  Without that count, only a time base that went back by more than 1 ms or ahead by more than 50 ms restarts the streams.
* **Frames go out tagged** by the talker itself (VID from the datapath block,
  PCP = `SO_PRIORITY` = 3), on `eth0`, so `mqprio` puts them in class A
  (`avb-shaper.sh`).
* **Class A's credit-based shaper follows SRP.** `milan-ctrld -Q MAJ:MIN` names the `cbs` qdisc on class A's queue (`100:4` on the board, TX queue 3).

Each SRP bandwidth publication updates the qdisc idle slope (`src/cbs_qdisc.c`).

This follows IEEE 802.1Q-2018 34.3 and Milan v1.2 4.3.3.2; send slope and credits follow 802.1Q-2018 Annex L.

  On the board the qdisc is offloaded to the CPSW's per-priority shaper.

Increases apply before the corresponding licence opens. Decreases wait one second (`SHAPER_DECREASE_HOLD_MS`), letting withdrawn streams' final frames leave under the old slope.
* **An output streams while MAAP holds its destination and, with SRP, while SRP holds its licence**: a Listener registered and the reservation made.

  Each output starts and stops on its own; the USB side runs while any does.
* **Reports** go to `/dev/shm/milan-media`, printed by `milan-dp`:
  `talker_frames_tx`, `_underruns`, `_overruns`, `_late`, `_level_min/max/avg`,
  `_pitch`, `_locked`, and `gptp_corr_ns`/`gptp_residual_ns`; and
  with diagnostics on, the late slots: `_late` counts slots sent more than
  50 us after their time, `_late_max_ns` is the worst delay of the last
  interval, `_late_worst_ns` the worst since the talker started,
  `_late_worst_wake_ns` how late that slot's wake was, and `_late_last_ns`
  the `CLOCK_MONOTONIC` time the last late slot was sent (0: none);
  `_skipped` counts slots never sent because the talker woke too late for
  them to be played (their sequence numbers are skipped too, with no mr
  and no tu: time did not move, the talker did; a step of gPTP time
  rebases with mr and tu instead, see *Sleeping, and gPTP jumps*); a slot
  owed after a late wake is still sent if it can arrive 125 us before its
  presentation time, so a wake later than that by less than the PTO costs
  no audio; and
  `milan_stream_output0`, STREAM_OUTPUT 0's Milan counters (Milan v1.2 Table
  5.4), which GET_COUNTERS serves ([AECP-STATUS.md](AECP-STATUS.md)).

**Latency excludes PTO.** USB-packet-to-slot delay is `talker_level_avg` / 48 000, approximately 500 us.

Add up to one 125 us slot and the `-w` lead.

From slot to wire is `hw_rx_ts - (avtp_timestamp - PTO)` on a peer that stamps every frame (`validation/pb2-tsn/latency-peer.py --lead-ns 125000`): with the lead it is negative, the wake's lateness less 125 us.

The bridge latency is the sum of the two.

## The listener: Milan to USB (#12)

One thread serves every AAF input.

With `-x`, the listener drains the AVTP flow's AF_XDP RX socket every 125 us.

XDP passes every other queue's frames to the stack unread: the NIC keeps ATDECC, gPTP, SRP and IP off the AVTP flow.

On that queue it steers the AAF PDUs into the socket and passes everything else to the stack.

Each time it returns buffers to the fill ring it wakes the kernel if the driver asks for it (zero-copy, need-wakeup).

A zero-copy flow that ran dry receives nothing and raises no interrupt that would refill it, so without the wakeup it would stay dry (`tests/test_xsk.c`).

Without `-x`, one packet socket takes the AAF PDUs of the inputs' destinations (a BPF filter rebuilt at each binding).

Each PDU goes to the input whose stream it belongs to.

An input writes each PDU's frames into **the playout** (`src/playout.c`), one ring of the gadget's channels: into its own run of channels, at the media clock frame its presentation time names.

The first timed PDU places the stream. Later PDUs continue from the preceding end.

A displacement exceeding one frame causes fresh placement, counted as STREAM_INTERRUPTED.

PDUs lost on the way leave their frames silent and the stream on the clock.

One playout thread writes the ring to the gadget's playback PCM, and its servo steers the gadget's IN rate.

The rest of this section describes that servo, which the single-stream listener used to run.

The playout plays what the inputs `milan-ctrld` settled on (ACMP, BIND_RX) wrote into the gadget's playback PCM, so the host records them with `arecord`.

The playout presents a frame with presentation time *T* at *T*: the
playout thread takes it from the ring at *T* (plus at most the guard,
`-J`, one frame by default), and from then on the frame is in the USB
gadget's hands.

The gadget holds it for a fixed time before the host sees it: the IN
requests already filled (`-R`, `TDM8_REQ_NUMBER` × 125 us, normally
500 us) and the frames queued beyond them (`-Q`, `AVB_PLAYOUT_QUEUE_NS`,
normally 500 us). So a frame with presentation time *T* reaches the
host's USB IN packet at *T* + `-R` + `-Q`, normally *T* + 1 ms.

### The fixed USB latency (for integrators)

* The presentation time is met at the playout, not at the USB host.
  IEEE 1722-2016 4.3.3 puts the media interface's conversion outside the
  listener's buffer; the USB leg is that conversion.
* Every frame reaches the host the same time after its presentation
  time: `-R` + `-Q`, 1000 us with the defaults. `milan-dp` shows it as
  `playout_usb_latency_ns`.
* It is the same at every start, relock and media clock restart. The
  host model measured it constant within half a USB microframe
  (±62.5 us), the phase of the 125 us IN packets.
* The USB port is therefore not sample-aligned with other listeners of
  the same stream: it is 1 ms later. A host that needs alignment
  subtracts `playout_usb_latency_ns`.
* This is why the presentation time offset can go down to the protocol's
  floor of 0 (Milan v1.2 5.3.7.6, 5.4.2.9): the 1 ms of the gadget is
  no longer taken from it.
* The talker side and the CRF input are unchanged.

For a PDU queued at gPTP time t, its first frame leaves near t + (queued frames) / 48 000 + `-R`.

The difference from *T* + `-R` + `-Q` is the presentation error:

* The first PDU of a stream is placed: silence is queued until the error is
  nought.
* After that, the servo holds it at nought through `Playback Pitch 1000000`. A
  stream running late makes the gadget send faster.
* An error past 1 ms is jumped instead (`listener_jumps`): silence inserted,
  or frames dropped, which interrupts the playback (STREAM_INTERRUPTED, once
  for a run of jumps).
* A toggle of the PDUs' mr bit (a media clock restart, IEEE 1722-2016 4.4.4.3) places the stream again.

  While tu is set (4.4.4.7), or tv clear, PDUs are played as they come, with no jump and no servo step.

  A PDU stamped more than 4 x PTO ahead is too far in the future to process, and is dropped.

The media block holds each event's raw count: `listener_frames_rx` (PDUs), `_seq_mismatch`, `_late_timestamp`, `_early_timestamp`, `_unsupported_format`, `_media_locked`, `_media_unlocked`, `_jumps`, `_stream_interrupted`, `_timestamp_uncertain` and `_media_restarts`.

`milan_stream_input0` holds the Milan counters GET_COUNTERS serves (v1.2 5.3.8.10, Table 5.6).

FRAMES_RX counts PDUs, following IEEE 1722.1-2021 Table 7-157 and the owner's ruling.

Most other counters count 125 us class A observation intervals containing their event, approximately one per affected PDU. `src/media.h` defines each counter.

All are zeroed each time the input goes from not bound to bound, or is re-patched to another talker while bound (`milan-dp`'s `binds`: each binding milan-ctrld publishes, however fast they come).

A PDU stamped too far ahead is not played, so a run of them interrupts the playback as a gap does.

Its counters are valid only once its receive socket is set up; a setup that fails is logged with its step, and the input reports none valid.

It also reports `_align_min/max/avg_ns`, the presentation error, and `_margin_min_ns`, how early the PDUs arrive.

## The CRF input (STREAM_INPUT 4)

The CRF receive path (`src/crf_rx.c`) receives the stream bound by `milan-ctrld` to the CRF input after the AAF inputs.

It counts sequence, mr, tu, format validity (Milan v1.2 Table 7.1), and late or early timestamps, like the AAF listener.

MEDIA_LOCKED follows 25 consecutive timestamps on the format's 2 ms grid.

Leaving that grid, toggling mr, or stopping the stream unlocks the media clock. A stopped stream counts STREAM_INTERRUPTED.

Its clock is the board's media clock while CLOCK_SOURCE is 1 (the talker's section, above).

`milan-dp` prints `crf_*` and `milan_stream_input<n>`.

`-r` names the roles (`talker,listener,crf,crfout`, all four by default); without `crf`, the CRF input has no counter valid, and without `crfout` no CRF is sent.

**SRP is enabled by default**, using `AVB_SRP_DOMAIN=msrp`. Each source declares its current STREAM_OUTPUT format. Each settled sink declares Listener and registers its VLAN through MVRP.

Milan v1.2 Table 4.4 sizes AAF PCM32 at 48 kHz: 24N + 24 + 1 octets for N channels. CRF uses 28 + 1.

Both use one frame per class A interval, PCP 3, rank 1.

An AVB switch forwards a stream only for a registered talker and listener, so the board needs SRP behind one.

`-n` (`AVB_SRP_DOMAIN=none`) supports a direct peer without SRP. A settled listener treats its talker as registered; every source with a destination streams.

The main loop calls `acmp_tk_registered()`. Ports never call back into a core (milan-fpga #678).

## Saved state (#13)

`milan-ctrld -N "$AVB_JOURNAL"` runs the unchanged Mark II store (`sw/firmware/ctrl_nvm`). AECP's `aecp_nvm` owns its state port; `acmp_nvm` owns bindings.

Split-platform boot composes the store, runs its boot, tick and step, then opens it.

So a binding, a name, a format or a map is restored before any channel opens, and the listener fast-connects at boot without a controller.

`-N none` keeps the journal in memory for the life of the process.

`-C FILE` (milan-bridge.sh: `/var/lib/milan/cluster-names-<model>`) leaves every AUDIO_CLUSTER's name (80 on the PocketBeagle 2's model: 8 and the stream-port loopback's two for each stream port), saved names restored, one a line, after the boot and after each saved name. `tdm8-uac2.sh` names the USB channels from it at the next boot (docs/usb-names.md). `tests/test_cluster_names.c` and `tests/run-netns-cluster-names.sh` check it.

* **Model upgrades:** keep separate model journals for A/B rollback. Init
  canonicalizes the model ID in `-N`; a retained `AVB_JOURNAL` that names an
  older `journal-<hex>.bin` keeps its directory but selects the current model.
  A custom non-model filename remains an explicit override.

  If the current journal is absent, `src/model_update.c` validates the newest
  complete predecessor container for the same entity, using its frozen source
  schema. Supported predecessor model IDs are registered in `src/model_update.c`
  and share a record layout; a different source shape
  needs its own schema. Another model's journal with no schema here (the
  earlier 32-channel models, before the stream-port loopback's clusters) is not carried: the new
  model starts on its defaults, names that file in one warning and never
  changes it, so a fallback image finds it; a 24-channel journal beside it is
  older and is not carried either. Such a file counts by its name, whatever
  it holds, one that cannot be read included, unless it is a whole journal
  with every byte erased: that holds no settings. It is never written. Where
  one of the two models before this one has no journal (a board first started
  on this model), an erased one is created for it: `journal-<that model>.bin`,
  or on a provisioned board `journal-soc-<id>-<that model>.bin` for the
  previous model and the fixed name for the one before. A fallback to either
  image then starts there on its defaults, where the older one would otherwise
  find this model's journal in its scan and refuse to start. An existing current journal is never replaced,
  even if it is empty or invalid.

  Each surviving record is validated by the new model's AECP/ACMP restore
  owner. Names are mapped by descriptor type/index/name field, not by their
  ordinal in the old model. Map capacity changes preserve a set when every
  used row fits. Removed descriptors and invalid values are left erased in
  the new container, with one log line per rejected record. Every saved name
  is carried verbatim. At boot an entity_name equal to a former factory default
  yields to the model's own, which is saved again (`model_update_former_name`).
  The newer valid binding-log slot overrides the container's older binding,
  including an acknowledged UNBIND. CLKSRC uses the current clock-domain
  validator; supported format/rate lists and mapping bounds are validated too.

  The source container must pass identity, framing, length and both CRC checks
  before any record is offered. An erased record counts as present only for
  its entire exact predecessor span (KLJ2 section 6.1, also used by KLJ3);
  new or dropped records remain wholly erased. No guessing of erased lengths.

  Before publishing the new journal, the original and binding log are renamed
  to `.migrated` using `renameat2(RENAME_EXCHANGE)` with separately synced
  copies at the original names. Both names exist throughout, so even an
  unmodified fallback binary boots on its own journal after an interrupted
  migration. Fallback writes cannot change the archives. The new journal is
  published without replacement after data and directory syncs. A failed
  migration never stops milan-ctrld: it logs the failure and starts on its own
  journal, with the model's defaults; the predecessor stays as it was. A
  leftover `.import` file is rebuilt by the next import.
  Keep the service stopped during offline journal recovery.

  `make check-journal` tests migration, erased spans, removal, latest bindings,
  rollback archives, interrupted publication and BSP path selection.
  `tests/journal_boot.py` additionally runs real old/new daemons in a private
  network namespace; `tests/journal_wire.py` captures AECP settings and ACMP
  bindings for upgrade/restart/fallback comparisons, also usable on the bench.

* **The media** (`src/nvm_file.c`) is a file of the KLJ3 journal's size, 640 KiB: two slots of five 64 KiB erase blocks (`nvm_shape.h` `NVM_JOURNAL_SIZE`), with flash semantics kept.

  An erase sets a block to 0xFF, and a program only clears bits.

  Every operation ends in a RAM image of the journal: `busy()` is 0 once `program()` or `erase()` returns, and the store's blank check and verify read that image. The operation and the bytes it left are queued for a writer thread, which puts them in the file in issue order, all of them up to the next erase in one `pwrite`, syncs (`fdatasync`) everything before each erase, and syncs whenever it has caught up. The store erases only the slot that is not authoritative, so the slot sealed last is on the card before any byte of the other slot changes, and a power cut at any point leaves one accepted slot.

  The store's write order is the flash's, and neither the control loop nor the store's flash timeouts (`MILAN_NVM_PROGRAM_TIMEOUT_MS`, 50 ms; `MILAN_NVM_ERASE_TIMEOUT_MS`) ever wait on the card, the file system or the scheduler. They did in 3.96.10: a page program ended once its `pwrite` returned, and on the board under load a `pwrite` on the persistent partition can take longer than 50 ms (ext4's journal, other writers' syncs, and the writer thread waiting for CPU 0). Every attempt of a save could then time out, and the store abandoned the save after three; the change stayed unsaved however long the power stayed on (saving the name of AUDIO_CLUSTER 0 on 3.96.10). Before that, in 3.96.9, the sync was inside the page program (`tests/test_nvm_file.c`, `tests/test_nvm_file_order.c`, `tests/run-netns-nvm-slow.sh`, `tests/run-netns-nvm-board.sh`).

  The queue holds `NVM_FILE_QUEUE` operations, about seventeen saves; a medium that writes nothing for that long makes the next operation fail, as a flash fault fails an attempt.

  A `pwrite` or `fdatasync` that fails is done again, backing off from 10 ms to 1 s, and nothing after it is written meanwhile; after a failed `fdatasync` the writer first writes again everything since its last good sync (the kernel may have dropped those pages as clean). Only a good sync lets an erase run, so an I/O error never leaves the media without the slot sealed last. Each failure is logged when it happens (`saved state media: pwrite failed (...)`, at most once every 10 s), and again when the call works: the writer posts it, and milan-ctrld's main loop logs it (`nvm_file_report`), so the main thread never waits on a log lock a preempted best-effort writer holds. `kill -USR1` logs the writer's account (`saved state media: writer running | ...`) with the store's. Its operations are those the queue took (a refused one is counted only as refused), so with the writer idle the three counts are equal, and `synced` below `operations` is what the card has not taken yet. The line ends with the card's state: `card: ok`, or `card: fdatasync failing for N ms` while every try fails. That, not the store's `commits n ok`, says what is on the card: the store counts a save once it is in RAM, so on a card that fails every sync it counts commits the card does not hold, until the queue fills.

  A process killed with SIGKILL keeps a save once the writer's `pwrite` has returned, one write after the verify; 3.96.10 kept it at the verify. A power cut needs the sync, as before.
* **Earlier journals:** a KLJ2-sized file (128 KiB, from the earlier image) moves to `<path>.klj2`.

  It is read-only legacy input. The store records `legacy 0x1` and applies none of it, so bindings start blank once.
* **The shape** (`config/nvm_shape_gen.h`) comes from milan-fpga's own derivation (`tools/gen-nvm-shape.py`, through `sw/firmware/ctrl_nvm/test/nvm_bench.py`), for the board's config.

  The container's identity words are run-time variables: the entity ID comes from `eth0`'s MAC.

  milan-ctrld refuses a shape derived for another model ID.
* **The model** is proven as on the RISC-V end station: by the generated AEM
  image's CRC at boot, before the board's identity goes into its copy.
* At boot and SIGUSR1, `milan-ctrld` logs the store verdict: authoritative slot/sequence, restored or blank bindings, terminal, phase and commits.

  It also reports unread slots, read faults and legacy headers.

  The line ends with its time since boot and whether the wall clock was synchronised, or "state unknown" when the kernel could not be asked. The board has no RTC: syslog stamps a boot's lines in 1970 until NTP sets the clock.

## AECP (#29)

milan-ctrld serves the firmware's AECP from a host AEM store: the generated image (`config/aecp_entity_gen.h`) with the board's identity, in the static storage the split platform sizes from it.

What a controller reads that the fabric answers on the RISC-V end station, the face's windows, is answered from the system (`src/aecp_far.h`).

[AECP-STATUS.md](AECP-STATUS.md) lists what is served, what is refused, what the media plane does not follow, and why no Milan conformance is claimed for the board.

AECP commands pass the emulated mailbox's ingress bucket first.

The FPGA's is 16 commands at once, then one per 5 ms (200/s), and it drops what a controller enumerating at la_avdecc's pace sends beyond that.

On the host the bucket is `-R B,MS`: B commands at once, then one more every MS ms.

The default, 255,1, answers such a storm with no retry (`tests/run-netns-aecp-storm.sh`).

## Build and test on the host

```sh
tools/fetch-milan-fpga.sh --with-submodules   # the pinned tree into .milan-fpga (sha256-checked)
make                                          # build/milan-ctrld, build/milan-dp
make check                                    # config/ current, unit tests, network-namespace tests
```

The pin names the published head of milan-fpga PR #986.

`tools/fetch-milan-fpga.sh` verifies its archive hash; no local checkout is required.

The pin must move to the upstream merge commit after #986 lands.

`make check` starts with unit tests:

- `test_gptp` and `test_clock`.
- `test_talker_step`: the talker on a simulated PHC, stepped by 0.01 to 60 ms each way. Every output toggles mr once and loses no sequence number; a slew toggles nothing.
- `test_media`: byte-exact AAF/CRF PDUs, observation-interval counters, and closed-loop servo at 0, +/-100 and +300 ppm.
- `test_xsk`: AF_XDP TX kicks, including a full ring.

Network tests then use a veth pair inside `unshare -rn`, needing neither root nor a physical interface.

`tests/run-netns-talker.sh` streams a simulated USB host running 80 ppm fast and records the far end.

`tests/run-netns-talker-ring.sh` stops the AF_XDP talker's five outputs twice: its port down for a second, then its MAAP range taken. Each time the talker must keep its AF_XDP socket, and each output's new run must start at sequence number 0, skip none, and see no send error.

The validation kit then grades the recording: `aaf-analyze.py` (no sequence gap, the 125 000 ns step, the AAF fields, VLAN 2 PCP 3) and `ramp-check.py` (the counting ramp bit for bit).

The test also checks that the pitch cancels the host's offset and that the level holds.

The servo's lock time and the slot-to-wire figures are board checks: without SCHED_FIFO the host stalls for milliseconds.

`tests/run-netns-listener.sh` runs two complete bridges, A on `veth0` and B on
`veth1`, in no-SRP mode:

1. A streams a simulated USB host that runs 80 ppm fast.
2. A controller binds B's STREAM_INPUT 0 to A's STREAM_OUTPUT 0 with a Milan
   BIND_RX (`tests/bind.py`).
3. B probes A and settles, then plays the stream to its own simulated host,
   50 ppm slow, which records it.

Over the measured window, B's counters must show 8000 PDUs/s and no sequence error, late PDU, interruption, reset or underrun, and the presentation error must stay within 125 us.

The playback pitch must cancel the host's offset.

The recording, inside that window, must be the ramp bit for bit.

Without SCHED_FIFO, on a shared host, either bridge can be held off its CPU for tens of milliseconds.

So the test runs a 50 ms PTO and drop level, and a 100 ms interruption threshold (`-T`).

The board runs 2 ms, 2 ms and 10 ms, on its own isolated core.

`tests/run-netns-nvm.sh` simulates abrupt shutdown with SIGKILL and checks saved state:

* **Restore a binding.** A bind is written, B is killed and restarted, and B settles on the
  talker again with no controller, once it sees the talker's next
  ENTITY_AVAILABLE and probes it: within two re-advertise periods (10 s; TMR_ADVERTISE 5 s
  and TMR_DELAY 0 to 4 s, Milan v1.2 Table 5.50).
* **Keep a stream unbound.** An unbind survives a restart.
* **Interrupt updates.** The script makes 20 cuts at random bind/unbind points. Every boot must accept a slot, restore bindings without read faults, and still accept another binding.
* Settings tests change STREAM_OUTPUT 1's PTO and remove one output mapping and one input mapping (`tests/nvm_settings.py`).

  After a power cut, B must retain all three changes (Milan v1.2 5.3.7.6, 5.3.9.1, 5.3.10.1).
* Answered, then saved within the window: B restarts preloaded with `tests/slowsync.c`, a medium that takes 5 ms more for each synced write.

  `tests/durable.py` sends an UNBIND_RX or a BIND_RX and kills B 150 ms after its response is on the wire, past the binding log's window, six times in turn.

  Restarted, B holds what it answered each time (Milan v1.2 5.5.3.5.3), and each response came within 200 ms of its command (Table 5.26).

  The first boot takes the unbinding from the binding log over the store's binding of before.

ACMP hands each binding change to `env_persist` before it answers. `env_persist` posts it to the binding log's writer thread (`src/binding_log.h`) and the response leaves at once.

The writer writes the record behind the response into the preallocated `<journal>.bindings` file, alternating 64-octet slots per sink, with one fdatasync per burst: its burst sync returns once the records are on storage.

At boot the newer valid record of each sink is applied over the store's restore.

The store's whole container, an erase and 29 page programs, is saved after its 1 s debounce, as for every other saved value, and is on the card one write and one sync after its verify.

**At the exit.** On SIGTERM milan-ctrld departs (ENTITY_DEPARTING, 200 ms of service), then saves at once a change still inside the store's debounce, or finishes a save under way, taking the store's steps back to back (`settle_store`: one forced attempt, the store's own rules kept, a few milliseconds since every flash operation ends in RAM). It then gives the journal's writer at most 1.5 s (`NVM_DRAIN_MS`) to put the last save on the card, joins its other workers and exits. The workers are told to stop as the loop ends, so they wind down during the departure, and every wait after the departure (the binding log's and MAAP's writers, the drain, the identify and USB link workers) ends no later than 2.3 s after the SIGTERM (`EXIT_DEADLINE_MS`): a worker not done by then, a best-effort thread CPU 0 under load did not run or a sync the card holds, is left running as the process exits, and the timing line names it (`| left running: USB link`). The departure summary follows, so the exit ends about 2.3 s after the SIGTERM at the latest, inside `milan-bridge.sh`'s grace (30 polls of 0.1 s, 3 s or more). A change it saved is on the card unless the drain ran out, and the exit says so. Its last lines are the departure summary: where the time went since the SIGTERM, phase by phase, the writer's account, and the store's:

```
exit timing: 412 ms from the SIGTERM | loop 0 identify 1 departing 200 save 2 logs 0 media 140 workers 69
saved state media: drained | 30 operations, 30 in the file, 30 synced | write errors 0 refused 0 | longest pwrite 1 ms fdatasync 9 ms | card: ok
saved state now (journal-<model>.bin): slot A seq 12 (...) | ... | phase 1 dirty 0 pending 0 | ...
departed
```

`saved state now` names the slot and sequence the next boot's `saved state at boot` line must name. A change is durable without the exit: a power cut keeps every change older than the store's window (the debounce, the save's steps, then the writer's write and sync), as `tests/run-netns-nvm-board.sh` checks with SIGKILL.

**The window.** A binding answered SUCCESS is on storage once the writer's burst sync returns:
* the writer takes a posted record at once; `BINDING_LOG_BEHIND_MS` (100 ms) is the bound on that, and `tests/run-netns-acmp-stall.sh` holds it to it;
* the record then waits only for a write the medium still holds (another sink's record, or an older record of its own sink, which the newer replaces: a sink has one record waiting at most), then joins the next burst;
* one synced write: host ext4 (`rw,relatime`; the persistent partition is `rw,noatime`) median 3.1 ms, worst 12 ms over 1000 writes (`test_binding_log <dir>`); 408 host saves had a median of 2 ms, 99th percentile 15 ms. A stalled medium adds its stall.

A power cut inside the window may lose that sink's last change: B boots with the binding it had before. It never corrupts the binding log or the journal: a torn record fails its CRC and the sink's other slot stands, and the store judges its slots as it always has.

A failed write is made again 1 s later (`BINDING_LOG_RETRY_MS`), unless a newer record of its sink replaced it, and the wait holds no other sink's record. On SIGTERM the writer writes every posted record before milan-ctrld exits.

Why behind the response: a medium can hold a synced write for long. In a host run a shared disk held one for 669 ms, where IEEE 1722.1-2021 Table 8.1 gives a controller 500 ms for DISCONNECT_RX (UNBIND_RX). The entity must keep answering while the disk is busy. This departs from the order Milan v1.2 5.5.3.5.3 and 5.5.3.5.5 give, as patch 0005 reads them (saved, then responded): the window is what it costs.

SIGKILL preserves data already handed to the kernel. The burst's fdatasync puts its binding records on storage when it returns; `nvm_file.c` uses `fdatasync` for journal writes.

`tests/run-netns-acmp-stall.sh` runs B on a medium that stalls each synced write 1 s (`tests/slowsync.c` with `SLOWSYNC_BEFORE=1`: the pause comes before the write, so a write it holds has not reached the file):
* every ACMP response leaves within 50 ms of its command: BIND_RX, a rebind, UNBIND_RX, bursts over four sinks, GET_RX_STATE, GET_TX_STATE (`tests/acmp-stall.py`), the commands paced to the entity's ACMP ingress budget (16, then one per 5 ms, past which the fabric drops by design);
* the stall held the saves: a save of 1 s or more;
* killed once the saves are done, B restores what it answered last;
* ten kills at random points from 0 to 1.47 s after an answer: every boot judges a store slot with no read fault, every binding log slot is whole, and sink 0 is bound as before the command or as answered; past the window's end (1.1 s), as answered.

`tests/run-netns-maap-stall.sh` boots B with no journal, once at the host's speed and once with each sync 500 ms slower: making the journal and the binding log costs two syncs before MAAP starts. Every gap between MAAP PROBEs must be 500 to 600 ms (IEEE 1722-2016 B.3.4, Table B.7), +/-20 ms for the host.

The soft fabric's clock (NOW_MS) moves only when it is pumped. milan-ctrld brings it to now before MAAP starts (`softfab_sync_clock`). Without that, MAAP armed its probe timer from a clock the boot's storage work had left behind, and the second PROBE came early, or at once after the first.

`tests/run-netns-maps.sh` (with `tests/maps.py`) runs two bridges as `run-netns-4x4.sh` does.

With every stream running, it edits A's output maps: two channels swapped, one channel taken from another port, one unmapped.

It also edits B's input maps: one stream channel fanned out to another port's cluster.

Then it grades B's recording:

* A's talkers did not start over, and B's inputs counted no sequence error,
  interruption or jump;
* every channel no edit touched is bit-exact from before the edits to the end;
* in the last second, every channel carries the source the composed maps name,
  in step with the others, and the unmapped one is silent.

Finally, one A output changes to 40 ms PTO while the others retain 50 ms.

Wire timestamps for that output must precede output 0 by exactly 10 ms in each shared slot.

`tests/run-netns-clock.sh` and `tests/clock.py` run both daemons against a talker whose media clock is 100 ppm slow.

Its AAF and CRF streams bind to AAF input 0 and the CRF input.

With CLOCK_SOURCE 0, the board's stamps step by exactly 125 000 and 2 000 000 ns, and its listener jumps on the slow stream.

With 1, the CRF input, and then 2, the AAF input:
* the stamps step by 125 012.5 and 2 000 200 ns, and mr toggles;
* the media block reports the source locked at -100 ppm, and CLOCK_DOMAIN 0
  counts its lock;
* the listener lands on its frames with no jump, and the USB host's pitch comes
  down toward the slow clock.

A second without CRF PDUs unlocks the domain and holds the rate over, with no stream restart, and the CRF's return locks it again with mr toggled.

Back on 0, the stamps step exactly as before.

`tests/test_clock.c` checks the timeline alone: INTERNAL's arithmetic, the rate and phase it follows, the epochs, the holdover and each anchor's bound.

`tests/run-netns-tu.sh` (with `tests/tu.py`) plays flexptpd: a talker's first start, a grandmaster handover, a step of the PHC, a grandmaster lost and found, one from none, and outputs stopped by a link loss, with the talker's thread stopped and running on.

Every AAF and CRF PDU carries tu for 0.25 s after a clean handover from one grandmaster to another (Milan v1.2 Annex B.1.1).

Any other change of the grandmaster holds tu 2 s, as a step does: to or from none, and any with no flexptpd block to tell.

The talker's thread holds tu for each change it reads, also with no output streaming while `-U` keeps it running, as on the board. A link loss that makes this system its own grandmaster, then finds the other again, then holds tu 2 s from the return.

A thread that stops with its outputs sees no change meanwhile: under the grandmaster they stopped with, they start again with no tu; under another, that change's hold. Outputs first started under a steady grandmaster carry none, as before.

The streams run on, and each output's TIMESTAMP_UNCERTAIN moves (IEEE 1722-2016 4.4.4.7, Milan v1.2 4.3.5.2).

`tests/run-netns-srp.sh` also grades GET_STREAM_INFO's SRP words (Milan v1.2 5.4.2.10).

A bound STREAM_INPUT reports the registered Talker Advertise's accumulated latency, then, with the Talker Failed, its failure code and bridge ID.

A second milan-ctrld uses `-L 10`, giving a 10 Mb/s link. STREAM_OUTPUT 0 exceeds its class A budget.

A probe declares Talker Failed; the output reports its code and bridge ID.

A map edit on a licensed, so streaming, output is taken.

`tests/run-netns-srp-unbound.sh` (with `tests/srp-unbound-talker.py`) binds a STREAM_INPUT to a stream whose Talker Advertise the peer declared once, before the bind, as a bridge does between its LeaveAlls.

Beside it the peer declares 80 other Talkers no sink binds, more than the pool keeps for them.

The peer declares again only at a LeaveAll (802.1Q-2018 10.7.9, rLA!).

The entity must declare Listener Ready within 2 s of the BIND_RX, from the registration it kept while unbound (10.7.8, Milan v1.2 5.3.8.5; patch `0006`).

It must send no LeaveAll in those 2 s: a LeaveAll comes only from the leavealltimer.

`tests/run-netns-srp-redeclare.sh` (with `tests/srp-redeclare.py`) probes STREAM_OUTPUT 0, then announces the entity's MAAP range from a MAC that wins IEEE 1722-2016 B.3.6.4 compare_MAC.

The entity gives the range up, withdraws the Talker and takes another range.

The same StreamID must reappear with its new destination 29-30 s after the wire Leave, despite the hold-off spread. PROBE_TX_COMMAND runs every nine seconds meanwhile.

This stays within two maximum LeaveAll periods, 30 s, under the owner's #951 ruling (patch `0009`). IEEE 802.1Q-2018 35.2.2.8 requires at least 20 s.

`tests/run-netns-maap-reprobe.sh` (with `tests/maap-reprobe.py`) probes every STREAM_OUTPUT, then takes the peer's end of the link down for a second.

MAAP must send four PROBEs for the range it held and ANNOUNCE it again, and every Talker must be declared again on its old destination within 5 s of the link's return (patch `0022`).

A second loss follows, and the peer DEFENDs the range against the first PROBE. MAAP must take a new range, and its Talkers wait out the hold-off: 20 to 31 s after the loss (patch `0009`).

`tests/run-netns-shaper.sh` (with `tests/shaper.py`) checks `milan-ctrld -Q`.

veth0 gets two TX queues, a software mqprio and a `cbs` qdisc on class A's queue, `100:2` (the board's is `100:4`: `avb-shaper.sh`).

As probes declare talkers, the qdisc follows SRP bandwidth: zero, then 16576 kb/s, then 71936 kb/s. Send slope and credits must match Annex L.

Then a Listener Ready licenses source 0 under that slope, which milan-ctrld raises before any licence opens.

Finally, the Listener leaves and probe responses expire after 15 s, withdrawing all talkers.

The qdisc slope must fall 0.8-2.5 s after the publication, never immediately.

Its plant runs milan-ctrld without `-Q`, which must fail it.

It needs the kernel's `sch_mqprio` and `sch_cbs`.

`tests/run-netns-aecp-storm.sh` (with `tests/aecp-storm.py`) loads the entity as three controllers enumerating it the way la_avdecc does: 10 commands in flight each, one sent per ms, a 250 ms timeout and one retry.

Every command must be answered on its first try (IEEE 1722.1-2021 9.2.1).

Its plant runs the same storm against `milan-ctrld -R 16,5`, the FPGA's AECP ingress bucket, which must lose commands.

`tests/run-netns-aecp-mrp-storm.sh` (with `tests/aecp-mrp-storm.py`) runs the same three controllers while a bridge port floods the entity with MRPDUs, 400 a second, alternately MSRP and MVRP. That is under the fabric's SRP ingress bucket (32 at once, one per 2 ms), so a lost record is the control plane's.

Every AECP command must be answered on its first try, with p99 under 50 ms. Each second's MSRP LeaveAll must be answered with the Domain within 241 ms (JoinTime plus T_ingress). Each Listener Ready must license its source within 20 ms. Each ACMP GET_TX_STATE and GET_RX_STATE must be answered SUCCESS within 200 ms (IEEE 1722.1-2021 Table 8-1). The fabric must drop no SRP record.

`test_loop_order` runs the loop itself (`ctrl_loop.c` with `CTRL_LOOP_MRP_FIRST`, milan-fpga patch 0016) on the mailbox model, with stub modules and an exact clock. A pass takes SRP's records before AECP's. A flood of SRP records still leaves AECP its share of each pass. An owed MRPDU build is given whole while AECP's records wait. MRP's polls run first. Its plant links a loop built without the define, THE TIERS' order, which must fail.

`tests/peer.py` is the control-plane test. The peer plays a fake flexptpd
(its status block), the controller, a listener, a talker and a MAAP peer,
and grades what `milan-ctrld` sends:

- ADP: the identity, `entity.conf`'s fields, flexptpd's grandmaster, the reply to
  DISCOVER, a grandmaster change, ENTITY_DEPARTING on SIGTERM;
- MAAP: the PROBEs, their spacing and the ANNOUNCE, a range in the pool sized
  to the talker sources, and the DEFEND against a conflicting PROBE;
- ACMP talker: PROBE_TX_RESPONSE with the stream, the MAAP address and VLAN 2,
  inside 200 ms, and TALKER_UNKNOWN_ID for a source that does not exist;
- ACMP listener: BIND_RX, its PROBE_TX_COMMAND, settlement in the datapath
  block, and UNBIND_RX.

`tests/run-netns-aecp.sh` is a controller on the other end of the pair.

Enumeration reads ENTITY, CONFIGURATION 0, and all counted descriptors, checking board-inventory fields.

It exercises GET_MILAN_INFO, ACQUIRE, LOCK, the implemented Milan v1.2 5.4 commands, unsolicited notification, and GET_COUNTERS against known media values.

Finally, BIND_RX binds STREAM_INPUT 0 and 1.

It also starts milan-ctrld over a KLJ2 journal file and checks the move to KLJ3.

The DUT's MAC is not the generated image's placeholder, so the board's identity in ENTITY, AVB_INTERFACE and ADP is checked as milan-ctrld writes it at run time.

Last, a flexptpd that stops updating its block, leaves it mid-write, or is replaced by a new block expires and restores asCapable, while CLOCK_DOMAIN's LOCKED and UNLOCKED stay put on INTERNAL.

`tests/run-netns-counters.sh` runs both daemons with simulated USB, talker, AAF listener and CRF input roles.

A peer binds both inputs and sends AAF/CRF streams.

Into those it puts a lost PDU, tu, an mr toggle, another format, a late backlog, early stamps and an interruption, one at a time.

It reads each counter's change back over GET_COUNTERS, and checks the zeroing at a new binding and the talker's STREAM_OUTPUT counters.

With both daemons held, the test queues two UNBIND_RX/BIND_RX pairs on input 0 and one on input 1.

Each binding must count; both inputs must immediately read zero. GET_COUNTERS immediately after BIND_RX must read zero in five repetitions.

`tests/run-netns-4x4.sh` runs two bridges using four AAF pairs and a CRF pair. B binds all five inputs to A's outputs.

B's 32-channel recording is checked bit for bit. Samples encode channel indices, exposing a wrong stream or channel offset.

`tests/run-netns-loop.sh` is the self-loop test (below) on the host: one bridge, its stream frames mirrored back to it.

`tests/run-netns-roundtrip.sh` sends A's 32-channel ramp through a peer, B, whose simulated host plays back what it records (`milan-mediad -K`), and checks A's recording bit for bit.

`make check-milan-roundtrip` runs it at Milan's 2 ms PTO.

There the playout's queue (`-Q`) stays under the PTO, since it asks for samples that far ahead of their presentation.

So the looping host needs its own record-to-playback delay, `-k MS`, as a real host's loopback has.

Without one, a stall of its recording side longer than that queue runs the loop dry, and the peer sends silence that no stream counter shows.

**The self-loop test (`-X`).** On the board, the CPSW port's MAC loopback (MACCONTROL bit 1) sends every frame back into the board and nothing onto the wire.

`milan-mediad -X` binds each input to its matching local output.

The talker substitutes a source MAC because the switch ALE drops looped frames carrying the device's own address.

With `milan-ctrld -n`, the host plays and records 32 channels through the whole media path with no peer: the CPU measurement and the USB loop of a single board.

**Through a switch:** forwarding requires SRP. An AVB bridge forwards a stream only after that port's Listener declares Ready and MVRP registers the VLAN.

A software peer on a PC has two traps.

First, a NIC with hardware VLAN filtering (igb) drops the streams' VLAN unless the interface has a VLAN device or is promiscuous.

Second, a talker without a shaper needs `-G` (above).

`tests/run-netns-rxfail.sh` restarts milan-mediad for each receive setup step. `tests/rxfail.c`, an LD_PRELOAD library, fails that step on one input.

The affected input must report invalid counters while the other counts. The failed step must be logged, with no resources left open.

`make check-compat` enumerates the entity with a controller on la_avdecc 4.3.x (`tests/milan-compat/`, which says how to build the library).

It passes only for a Milan-compatible entity with no compatibility event, warning or error.

`sudo make check-xdp` loads the steering program on an eight-queue veth pair in a private namespace (`tests/run-netns-xdp.sh`). Loading XDP needs root.

`test_xdp_steer` runs the program on 1,038 frames on every queue: only AAF on the AVB queue is redirected, and the socket map holds one socket.

`tests/xdp_hooks.py` sends each class onto chosen queues: ADP, AECP and ACMP reach milan-ctrld's socket and the control relay on every queue.

`tests/run-netns-inventory.sh` runs the USB host's board check (`validation/control-relay/host_check.py inventory`) against two milan-ctrld entities on one bridge.

It must pass with both answering, and fail with the right diagnosis for a saved name, lost unicast responses and a departed entity.

milan-fpga's own gate (`python3 sw/firmware/ctrl/test/test_ctrl_firmware.py`)
must pass at the pinned revision too. It needs a git checkout with the
`protocol-processor` and `gptp-processor` submodules.

## Build for the board

The Buildroot packages `milan-fpga-src` (the pinned archive, sha256 in its
`.hash`) and `milan-bridge` (this directory) are in
`bb_pocketbeagle2_avb_defconfig`. On the board:

```sh
/etc/init.d/S95avb status          # ... --- stack: native --- then milan-ctrld and milan-dp
/usr/sbin/milan-bridge.sh status   # logs the state to syslog, prints the datapath block
logread | grep milan-ctrld          # or /var/log/messages
```

## Moving the pin

1. Change `MILAN_FPGA_REV` and `MILAN_FPGA_SHA256` in `milan-fpga.pin`, the
   gitlinks' revisions and sha256 beside them, and the hash lines in
   `br2-external/package/milan-fpga-src/milan-fpga-src.hash`.
2. `tools/fetch-milan-fpga.sh --with-submodules`, then regenerate `config/`
   with `tools/gen-config.sh`.
3. `make check`, and milan-fpga's gate at the new revision.

The binding writer snapshots all ready sinks and syncs once per burst, without a collection delay. Five queued sinks therefore cost one sync stall. Posts during a sync join the next burst and can wait through two stalls. A failed sync retries in the same slot, preserving each sink's previous durable binding. Bursts are not atomic across sinks on power loss. `check-binding-burst` tests a stalled five-sink burst and sync-failure slot preservation.
