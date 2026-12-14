# Embedded AVB bridge: gPTP relay plan

This page plans items 2a and 2b of the [embedded bridge](embedded-bridge.md#remaining-work): `flexptpd` on two ports.

It is a plan, an interface proposal and a stub. No relay exists, and nothing here has run on a board.

`flexptpd` is built from the `kebag-logic/flexPTP` fork at a [pinned revision](../../br2-external/package/flexptp-gptp/flexptp.pin). Every change below reaches it as a patch in this tree.

## What flexptpd is today

It is a one-port end station: a slave, or the grandmaster. The table names each place that assumes one port.

| Piece | Where in the fork | What assumes one port |
|---|---|---|
| Core state | `gPtpCoreState` in `ptp_core.c` | one object holds the clock, the servo and the port |
| gPTP state | `PtpGptpState` in `ptp_types.h` | one peer delay state, one asCapable, one link flag, one set of intervals |
| Network Stack Driver | `network_stack_driver.h` | transmit, address and link calls take no port |
| Messages | `RawPtpMessage` in `ptp_types.h` | no field for the port a message arrived on |
| Linux driver | `nsd_linux.c` | one interface name, one set of sockets |
| BMCA | `gptp_bmca.c` | one port state: `ptp_gptp_set_port_state` |
| Sync out | `gptp_rsync.c` | reverse sync only: its own domain, from a timer, for a tester |
| Latencies | `hwoptions` in `PtpCoreState` | one ingress and egress pair in use |
| Daemon | `flexptpd.c` | one `-i` interface, one status block `/dev/shm/flexptpd.IF` |

## What a two-port relay needs

| Need | Clause | Step |
|---|---|---|
| Two PTP Ports, numbered 1 and 2 | IEEE 802.1AS-2020 5.4.3 a), 8.5.2.3 | 2a |
| Peer delay, neighborRateRatio and asCapable per port | IEEE 802.1AS-2020 11.2.2, 11.2.19, 11.2.20 | 2a |
| A state per port from the BMCA: MasterPort, SlavePort, PassivePort or DisabledPort | IEEE 802.1AS-2020 10.3.6.1 | 2a |
| Announce sent on a MasterPort | IEEE 802.1AS-2020 10.3.16 | 2a |
| Sync and Follow_Up sent on a MasterPort | IEEE 802.1AS-2020 10.2.12 | 2a from the disciplined clock, 2b after each Sync received |
| The Follow_Up correction of a relay | IEEE 802.1AS-2020 11.2.14.2.1, 11.2.15.2.3 | 2b |
| The grandmaster's time base passed on | IEEE 802.1AS-2020 10.2.2.3.11 to 10.2.2.3.13 | 2b |

The correction a MasterPort sends is the one received plus `rateRatio * (syncEventEgressTimestamp - upstreamTxTime)`.

That product is the residence time and the upstream link delay, in the grandmaster's time base (IEEE 802.1AS-2020 11.2.15.2.3, NOTE).

Both timestamps must come from one local clock. The CPSW has one, shared by its ports. Spike S1 shows whether switch mode delivers both timestamps per port.

## The interface proposal

The proposal adds four things to the core and changes none. It is [`gptp_relay.h`](../../br2-external/package/flexptp-gptp/embedded-bridge/0001-gptp-relay-interface-stub.patch) in the stub patch.

| Addition | In the header | Replaces |
|---|---|---|
| A driver with a port argument | `PtpRelayDriver`: `get_address`, `transmit` | `ptp_nsd_get_interface_address`, `ptp_nsd_transmit_msg` |
| A link change with its port | `ptp_relay_link_changed` | `ptp_nsd_link_changed` |
| A received message with its port | `ptp_relay_receive` | the core's receive entry |
| A state per port | `ptp_relay_port_state` | `ptp_gptp_set_port_state` |
| What a SlavePort hands a MasterPort | `PtpRelaySync`, `ptp_relay_follow_up_correction` | nothing: new |

`PtpRelaySync` holds the members of the standard's PortSyncSync structure that a relay with one domain needs (IEEE 802.1AS-2020 10.2.2.3).

Ports are counted from 0 in the interface. The portNumber on the wire is that index plus 1.

The proposal leaves the state split out on purpose. Splitting `gPtpCoreState` touches every unit of the core and belongs to step 1 below.

## The stub and its test

The stub keeps the port count and the driver, checks every argument and answers `PTP_RELAY_NOT_IMPLEMENTED`. Every port stays a DisabledPort.

It is a patch series of its own, in [`embedded-bridge/`](../../br2-external/package/flexptp-gptp/embedded-bridge/0001-gptp-relay-interface-stub.patch) under the package. Buildroot applies the patches directly in the package directory only, so no image takes it.

[`test_embedded_bridge_gptp.py`](../../tools/test_embedded_bridge_gptp.py) holds that offline:

| Check | How |
|---|---|
| The release source is unchanged | the stub series is applied on the release series; every release file is byte-identical |
| The daemon cannot contain the stub | the fork lists its sources by name, and no release file names the stub |
| The stub answers as the header says | its unit test, compiled as the fork compiles its units, warnings as errors |
| The unit test can fail | a planted fault in the port check fails it |

## Order of work

Each step keeps the fork's unit tests and conformance suite passing before the next begins.

| Step | Work | Offline test | Item |
|---|---|---|---|
| 1 | split the state into one instance and an array of one port; no change in behaviour | the fork's suites, unchanged | 2a |
| 2 | the driver and the messages carry a port; the Linux driver opens one socket set per interface | the fork's two-daemon namespace test, on port 0 | 2a |
| 3 | a second port: peer delay and asCapable on each | three daemons on two veth pairs | 2a |
| 4 | the BMCA over two ports; Announce on a MasterPort | grandmaster moved from one end of the chain to the other | 2a |
| 5 | Sync on a MasterPort from the disciplined clock | time error at the last daemon of a chain | 2a |
| 6 | the status block per port, the end station's block unchanged | the block's readers in `milan-linux`, unchanged | 2a |
| 7 | relay timing: `PtpRelaySync` from the SlavePort, the correction on the MasterPort | the correction against a computed one; residence time at most 10 ms (IEEE 802.1AS-2020 B.2.2) | 2b |

Item 2a is estimated at 16 to 25 days and item 2b at 12 to 20, see the [remaining work](embedded-bridge.md#remaining-work).

Software timestamps on veth pairs prove the logic of steps 3 to 7, not their accuracy. Accuracy needs the SK and an inline tap.

## What the end station must not notice

| Contract | Today | With two ports |
|---|---|---|
| The PHC | one, disciplined by `flexptpd` | the same one |
| The status block | `/dev/shm/flexptpd.IF`, read by `milan-ctrld`, `milan-mediad` and `milan-dp` | same name, same layout |
| The daemon without the option | the release's `flexptpd` | the same source, held by the test above |

## Open points

| Point | Settled by |
|---|---|
| Receive and transmit timestamps per port in switch mode | spike S1 |
| The interface name behind the status block, once RGMII1 takes `eth0` | item 4, see [port names](embedded-bridge.md#port-names) |
| How the MSRP bridge daemon learns each port's asCapable | step 6: the status block per port |

## References

| Document | Clauses used |
|---|---|
| IEEE 802.1AS-2020 | 5.4.3, 8.5.2.3, 10.2.2.3, 10.2.12, 10.3.6.1, 10.3.16, 11.2.2, 11.2.14.2.1, 11.2.15.2.3, 11.2.19, 11.2.20, B.2.2 |
| The flexPTP fork at the pinned revision | `src/flexptp/ptp_core.c`, `ptp_types.h`, `network_stack_driver.h`, `gptp_bmca.c`, `gptp_rsync.c`, `linux/flexptpd.c` |
