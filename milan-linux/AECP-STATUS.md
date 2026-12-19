# AECP on the board: status

Status: milan-ctrld serves milan-fpga's AECP from a host AEM store generated from the board's own end-station config, the 4x4 + CRF model, with SRP attached.

milan-mediad keeps the Milan counters of all ten streams and routes both directions by the dynamic maps.

Run `make check` from `milan-linux` to exercise the native daemons on a veth pair.

The la_avdecc run below was made at the earlier one-input model.

**No Milan certification is claimed for the board**: its media plane supports CLOCK_SOURCE 1 (CRF input) and 2+k (AAF input k).

Implementation support does not establish qualification.

See the historical results below for the scope of earlier checks.

## The entity

The [PB2 profile](config/endstation_pb2_bridge.yaml) and [SK profile](config/sk-am62b/endstation_sk_am62b_bridge.yaml) define the two inventories.
`tools/gen-config.sh` generates the descriptors. `make check` rejects stale output.

| Descriptor | What it is |
| --- | --- |
| STREAM_INPUT 0..3 | AAF, 48 kHz, 32-bit, eight channels each by default. Each accepts one to eight channels subject to the map (Milan v1.2 6.4) |
| STREAM_INPUT 4 | CRF, `0x041060010000BB80` (Milan v1.2 7.2.2, 7.3.2) |
| STREAM_OUTPUT 0..3 | AAF, 48 kHz, 32-bit, eight channels each |
| STREAM_OUTPUT 4 | CRF, the media clock output (Milan v1.2 7.2.3) |
| STREAM_PORT_INPUT and STREAM_PORT_OUTPUT 0..3 | one per AAF stream. Dynamic maps use mono clusters, with no AUDIO_MAP descriptor (Milan v1.2 5.3.3.9) |
| CLOCK_SOURCE 0..5 | INTERNAL, the CRF input's on STREAM_INPUT 4, and each AAF input's |
| AVB_INTERFACE 0 | flexptpd's dataset at its pin: priorities 248/248, clockClass 248, accuracy 0xFE, variance 0xFFFF, log intervals -3/0/0, port 1 |

Each port starts with eight USB clusters and ends with the loopback's two. Port 3 covers channels 25 to 32 at offsets 0 to 7. Additional clusters do not widen the stream.

Ports 0 to 2 have 10 clusters on both boards, the loopback's at offsets 8 and 9.

| Board | STREAM_PORT_INPUT 3 | STREAM_PORT_OUTPUT 3 |
|---|---|---|
| PB2 | 10 including Loopback In 01 and 02 at offsets 8 and 9 | 10 including Loopback Out 01 and 02 at offsets 8 and 9 |
| SK | 12 including Jack Out L and R at offsets 8 and 9 and Loopback In 01 and 02 at 10 and 11 | 11 including Jack In at 8 and Loopback Out 01 and 02 at 9 and 10 |

Read [the loopback map](../docs/avb-loopback.md#clusters-per-board) for cluster indices and model IDs. ADP advertises five sources and five sinks.

The image bakes the config's MAC into three mac-derived fields (ENTITY entity_id, AVB_INTERFACE mac_address and clock_identity).

milan-ctrld verifies the generated image's CRC and checks its fields form one MAC-derived identity. It checks `entity.conf` matches the compiled shape.

It then copies the image, substitutes eth0's identity, and loads the copy against its own CRC.

ADP and AECP therefore name the same entity (IEEE 1722.1-2021 Table 7-2).

## How it runs

The boot is the split platform's (`sw/firmware/ctrl/plat/ctrl_plat.c`), with the firmware unchanged.

The image is verified.

The application, AECP and contract 2.3's face are composed.

The saved state is applied through AECP's owner.

The mailbox opens with ADP held, AECP is released at the store's accepted terminal, and ADP starts last (Milan v1.2 5.6.1).

SRP is attached after the mailbox and before AECP, as the split platform attaches it.

The receive monitor's per-input format contexts (#946) are fabric registers, which this entity has no counterpart for: milan-mediad checks each input's format itself.

Every unit is compiled with the board's shape header and `CTRL_HOST_PLATFORM`, which selects THE SHAPES' host row for (1, 5, 5) (`patches/milan-fpga/0001`).

That row's figures are a stated host scheduling profile, not a measurement on the board.

The face's windows are answered by `src/aecp_far.c` from what the board has:

| AECP | Answered from |
| --- | --- |
| GET_STREAM_INFO, STREAM_OUTPUT | the datapath block: stream ID, MAAP address while SRP declares it, VLAN; msrp_accumulated_latency always valid, the presentation time offset the talker reports (Milan v1.2 5.4.2.10.2); the firmware's bridge adds REGISTERING, REGISTERING_FAILED and a declared Talker Failed's failure words from SRP; notified when the Talker declaration or the registered Listener changes (5.4.5.2) |
| GET_STREAM_INFO, STREAM_INPUT | ACMP's view, through the firmware's bridge, and SRP's: the registered Talker's accumulated latency, and a Talker Failed's failure code and bridge ID (5.4.2.10.1) |
| SET_STREAM_FORMAT | an AAF input: any 48 kHz PCM32 format of 1 to 8 channels that keeps its mapped channels; any other stream: its one format |
| SET_STREAM_INFO | an output's presentation time offset, saved, published to the talker for its next stream (5.4.2.9) |
| GET_AVB_INFO | flexptpd: grandmaster, mean link delay, asCapable, gPTP enabled; SRP_ENABLED while SRP runs; SR class A on the Domain SRP declares. Notified when any of them changes (Milan v1.2 5.4.5.2, Table 5.22): the grandmaster, asCapable, the link delay (flexptpd moves it by a nanosecond now and then, at most once per Pdelay exchange, 1 s) and the SR class A priority and VLAN ID of an adopted Domain |
| GET_AS_PATH | flexptpd's path trace (status block layout 3, or an earlier flexptpd's layout 2): the grandmaster first, then each time-aware system on the way, the board last, up to 63 entries; notified when it moves. From a flexptpd of layout 1, or a trace too long to carry, only the board as grandmaster or a grandmaster directly attached. While flexptpd's port has selected no grandmaster (down, not asCapable, or listening), the board alone, its own grandmaster (IEEE 802.1AS-2020 10.3.13.2.1, 10.3.13.2.4 h)) |
| GET_COUNTERS | AVB_INTERFACE LINK_UP, LINK_DOWN, GPTP_GM_CHANGED (each change of grandmaster flexptpd counts, also two between two polls; the first grandmaster since boot, a far one or this board once its port is MASTER, is none; afterwards the grandmaster lost, this board standing in, and back count one each), each change notified; CLOCK_DOMAIN LOCKED, UNLOCKED (INTERNAL always locked, the device generating that media clock itself; on a media clock input milan-mediad's media clock locked to it, an AAF input still locked for the 5 s it is held over after it is lost; SET_CLOCK_SOURCE to a locked source counts neither); every STREAM_INPUT and STREAM_OUTPUT from the counters milan-mediad keeps for it (below) |
| ADD/REMOVE_AUDIO_MAPPINGS | taken on either port type once milan-mediad routes that direction by the maps, also on a streaming output (GET_MILAN_INFO TALKER_DYNAMIC_MAPPINGS_WHILE_RUNNING); NOT_SUPPORTED before |
| F_COMMIT (settings) | acknowledged at once, its clock source, input formats and output offsets published in the datapath block |

## The stream counters

GET_COUNTERS serves, for each stream, the counters a media program counts, and marks valid only those (`src/media.h`, `src/aecp_far.c`).

Milan v1.2 defines STREAM_INPUT counters in Table 5.6 (5.3.8.10) and STREAM_OUTPUT counters in Table 5.4 (5.3.7.7).

Their quadlets follow Tables 5.16 and 5.17 (5.4.2.25).

Each counter's rule:
- **FRAMES_RX and FRAMES_TX** add one for each Stream Data AVTPDU received or sent, about 8000 a second at class A.

IEEE 1722.1-2021 Tables 7-157 and 7-159 define this counting behavior. The owner selected it in milan-fpga #726 and the 11-30 ruling.

Milan v1.2 Tables 5.4 and 5.6 instead describe observation intervals.

  They are published with milan-mediad's report, every 50 ms (the CRF input's every 100 ms).
- **SEQ_NUM_MISMATCH, MEDIA_RESET, TIMESTAMP_UNCERTAIN, UNSUPPORTED_FORMAT,
  LATE_TIMESTAMP and EARLY_TIMESTAMP** keep Milan's rule: one more for each
  observation interval in which the event happened.
  - The owner's 11-30 11:31 definition uses the stream's class measurement interval: 125 us for class A and 250 us for class B.

    See IEEE 802.1Q-2018 34.4, NOTE 1.
  - Every stream of the board is class A, a PDU every 125 us, so an event in
    every PDU counts about 8000 a second, and a single event counts one.
  - An event's interval is placed by its PDU: its AVTP timestamp on an input
    (the receive time when tv is clear), its slot time on an output.
  - The counts go out with milan-mediad's report.
- **MEDIA_LOCKED, MEDIA_UNLOCKED, STREAM_INTERRUPTED, STREAM_START and
  STREAM_STOP** count each event.

| Stream | Who counts it | What it counts |
| --- | --- | --- |
| STREAM_INPUT 0..3, AAF | milan-mediad's listener | FRAMES_RX: each PDU of the bound stream, whatever its format. SEQ_NUM_MISMATCH: intervals with a non-sequential sequence_num. MEDIA_RESET: with the mr bit toggled (IEEE 1722-2016 4.4.4.3). TIMESTAMP_UNCERTAIN: with tu set (4.4.4.7). UNSUPPORTED_FORMAT: with a PDU not in the input's current format. LATE_TIMESTAMP: with a valid (tv) stamp whose time is past: its frames are lost, or, for one PDU stamped off the media clock on a locked input, played where the stream leaves off. A PDU on the media clock, received just after its presentation time but still played at it, is not late. EARLY_TIMESTAMP: with one more than 4 x PTO ahead. MEDIA_LOCKED, MEDIA_UNLOCKED: the presentation servo's lock. STREAM_INTERRUPTED: no PDU played for 10 ms (none arriving, or only ones too far ahead or of another format), or a run of jumps to put the stream back on time |
| STREAM_INPUT 4, CRF | milan-mediad's CRF receive path (`src/crf_rx.c`) | the same header counters for CRF PDUs (IEEE 1722-2016 10.4); UNSUPPORTED_FORMAT for a PDU not in the Milan CRF format (Milan v1.2 Table 7.1); LATE and EARLY on its timestamp; MEDIA_LOCKED once 25 stamps in a row step on the 2 ms grid of the format, MEDIA_UNLOCKED when a step leaves it, mr toggles, or the stream stops (STREAM_INTERRUPTED: no Milan PDU processed for 10 ms, none arriving or only ones too far ahead) |
| STREAM_OUTPUT 0..3, AAF, and 4, CRF | milan-mediad's talker | STREAM_START, STREAM_STOP; FRAMES_TX: each PDU it sent; MEDIA_RESET and TIMESTAMP_UNCERTAIN: intervals in which what it sent had mr toggled or tu set. Its PDUs toggle mr at each media clock restart, a new CLOCK_SOURCE or a new run of the input it follows (README, the talker), and MEDIA_RESET counts it; on INTERNAL alone it stays 0. They carry tu for 0.25 s after a clean handover from one grandmaster to another (Milan v1.2 Annex B.1.1), and for 2 s after any other grandmaster change (to or from none, any with no flexptpd block) or a step of gPTP time (IEEE 1722-2016 4.4.4.7, Milan v1.2 4.3.5.2); outputs first started under a steady grandmaster carry none, and outputs started again carry the hold of each change the talker read meanwhile (README, the talker). The last three are zeroed at each start (Table 5.4) |

A STREAM_INPUT's counters are zeroed each time it goes from not bound to bound (Milan v1.2 5.3.8.10), however fast the bindings follow one another.

A BIND_RX to another talker while bound is a new binding too, so it zeroes them: MEDIA_LOCKED 1 and MEDIA_UNLOCKED 0 once locked. A BIND_RX to the talker it is bound to zeroes nothing.

milan-ctrld counts binding changes per sink in the owning datapath block. ACMP writes BINDING.BOUND before answering BIND_RX or UNBIND_RX.

The soft fabric observes each edge in the write that creates it.

So a burst that unbinds and binds again inside one loop pass counts each binding, and the count is in the block before the response leaves.

A binding the saved state restores at boot counts too, on from the count the previous milan-ctrld left in the block.

GET_COUNTERS compares the media and datapath binding counts while answering.

From the moment a binding changes, it reports zero until milan-mediad has cleared that binding's counters.

milan-mediad zeroes an input when it sees the count move, and drops what its socket still holds from before.

MEDIA_LOCKED is always MEDIA_UNLOCKED or one more.

Nothing is reported valid that nothing counts.

Counters are invalid if milan-mediad is absent or its `crf` role is disabled. A receive socket setup failure also leaves that input's counters invalid.

Setup can fail at interface lookup, socket creation, filtering, binding or timeout configuration. Counters become valid only after successful setup.

Failed setup closes acquired resources and logs the failed step once. Other streams continue running. The affected input remains inactive until milan-mediad restarts.

`tests/run-netns-counters.sh` injects each fault into AAF and CRF streams and reads counters over AECP.

It also queues binding bursts while both daemons are held, then sends GET_COUNTERS immediately after a BIND_RX response.

`tests/run-netns-rxfail.sh` makes each setup step fail in each input.

On INTERNAL, CLOCK_DOMAIN 0 is always locked (Milan v1.2 5.3.11.2 leaves "locked" to the manufacturer): LOCKED 1 and UNLOCKED 0 from the start, and switching to INTERNAL from an unlocked input is one LOCKED. flexptpd's lock and status do not move them.

flexptpd's status is live only while its update count is seen to move.

Two seconds without updates expires the status, whether flexptpd stopped, became stuck mid-write, or stopped updating.

Expiry clears asCapable, the link delay and the path. They come back when updates resume.

**Milan v1.3.** It is not among the specifications here.

The controller cites "Milan 1.3 - 5.3.8.10" for STREAM_INPUT's mandatory counters, the clause number of v1.2's STREAM_INPUT diagnostic counters.

la_avdecc 4.3.1.1, which reports it, requires the ten counters of v1.2's Table 5.16 at the same bits, so for STREAM_INPUT no difference can be inferred.

For STREAM_OUTPUT, la_avdecc takes the IEEE 1722.1-2021 layout (Table 7-158) from an entity whose GET_MILAN_INFO gives a specification version of 1.3 or later.

This entity's GET_MILAN_INFO has no such field (protocol_version 1), so it is judged by v1.2's Table 5.17, which is the layout served.

## Historical controller run on the one-input model

`tests/milan-compat/` is a controller on la_avdecc 4.3.1.1 (tag v4.3.1.1, 6d61a92e).

It discovers the entity over pcap, reads every descriptor, and listens for 15 s while notifications and counters arrive, printing every compatibility event and warning the library records.

The x86 run used a veth pair with the library's five default leniencies enabled, then disabled.

Both configurations tested unbound inputs and inputs bound to running AAF/CRF streams. The `streams` case adds a bridge and talker.

In all four: `IEEE17221|Milan`, Milan 1.2, zero compatibility events, zero warnings or errors.

The Milan flag stayed set throughout, so every check the library applies to a Milan 1.2 entity ran, and none recorded anything.

Among them are the mandatory counters of each descriptor, and their LOCKED/UNLOCKED, START/STOP and LINK_UP/DOWN pairs, on every GET_COUNTERS answer and notification.

The receipts hold the full output.

The same program run against the build at f405a57 reports `[Milan 1.3 - 5.3.8.10] Milan mandatory counters missing for STREAM_INPUT descriptor`, the error the owner's controller gave the board.

It also fails when milan-mediad runs without its CRF receive path.

No compatibility finding was left unfixed, so none is listed as unfixable.

## What is not met, and why no Milan certification is claimed

1. **The class A shaper** defaults to CBS offload. SRP admission updates its idle slope through `cbs_qdisc`; `rlimit` remains an explicit fallback.

   Implementation support and dated qualification evidence are separate. Each stream sends one PDU per class A interval.
2. **REBOOT** answers NOT_IMPLEMENTED: this platform has no reset port. Milan
   v1.2 5.4.2 does not ask for it.
3. **Timing:** the loop's budgets are the host row's stated profile. The
   millisecond bounds of AECP notices and SRP are not measured on the board.

## Historical acceptance record (bsp#29)

The following tables and evidence describe that review, including the pin and installation state at the time.

| Criterion | State |
| --- | --- |
| Pin: milan-fpga moved to dev-soft-core, with `make check` and the firmware gate | **open.** The pin is PR #986's published round-2 head, not its merge into dev-soft-core, which has not happened: #986 is still in review, with a fix to its `ctrl_loop.h` in progress. `make check` passes at it. milan-fpga's firmware gate at the pin was run in part (milan-fpga#983's receipts list which); gate 1b, the shards and the mutation campaigns were not completed |
| Host test: enumeration against the daemon on a veth pair | met: `tests/run-netns-aecp.sh`, and the la_avdecc run above |
| Board: a controller enumerates the board without errors | **open.** The owner's controller enumerated the f405a57 build on the board and reported the STREAM_INPUT counters error. The 49b2035 build is installed on the board: read from a controller, STREAM_INPUT 0 and 1 report all ten counters valid and STREAM_OUTPUT 0 its five. Its enumeration by the owner's controller is not recorded. This build is not installed on the board |
| Install: under the RAUC flow, or a documented manual install | **partly met.** A manual install is documented in the change's receipts: the cross-built binaries and their list, milan-ctrld, milan-mediad and milan-dp together. The 49b2035 build was installed on the board that way; this build is not. The Buildroot packages are in the defconfig, but the Buildroot image build has not been run with the published archive |

### Evidence from that review

- `make check` covers:

  - Current generated `config/` and `test_gptp`.
  - `test_media`: byte-exact AAF/CRF PDUs, observation-interval counting and the servo.
  - `tests/peer.py`: ADP, MAAP and ACMP.
  - `tests/aecp.py`: all 32 descriptors with a non-placeholder synthetic MAC, GET_MILAN_INFO, system unique ID, ACQUIRE (NOT_SUPPORTED), LOCK, and the 5.4 commands.
  - AECP unsolicited notifications, each stream's GET_COUNTERS validity, BIND_RX on inputs 0/1, counter zeroing, and KLJ2-to-KLJ3 journal migration.
  - CLOCK_DOMAIN with flexptpd stopped, stuck or replaced.
  - `tests/counters.py`: faults, binding bursts and GET_COUNTERS immediately after BIND_RX.
  - `tests/rxfail.py`: every receive setup failure for each input.
  - Talker, listener and saved-state power-cut suites, including the binding count changed by a restored binding.
- `make check-compat`: the la_avdecc run above.
- The aarch64 cross build of all four programs (milan-mediad against the
  target's alsa-lib).

This build was not installed on a device. Build `49b2035` was installed using the documented manual procedure.

No enumeration of that device by the owner's controller was recorded.

The Buildroot image build has not been run with the published archive.

milan-fpga's own firmware gate at the pin was run in part (milan-fpga#983's receipts list which).
