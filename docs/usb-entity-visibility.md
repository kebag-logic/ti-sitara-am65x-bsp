# Local entity visibility on USB

The USB network is a controller transport. Removing the Ethernet cable must not remove the Bosphorus Bridge entity from that controller.

`milan-linux/src/usb_control.c` gives the existing entity a bounded ADP/AECP/ACMP socket on usb0, using the same entity ID, source MAC, model, configuration and interface index.

This does not create another media interface or change Ethernet SRP, gPTP, MAAP, stream bindings or queues.

The socket appears automatically when usb0 appears, including after daemon startup. Carrier and device replacement are checked every 250 milliseconds of service.

The existing ADP state machine supplies USB advertisement timing and discovery handling. Its carrier is USB carrier.

Ethernet advertisements still follow Ethernet carrier. Link restoration requests advertising within the existing zero-to-four-second Milan delay.

The available index survives carrier loss and increments after each successful advertisement. Shutdown sends a departure on each transport. Restart resets the index.

Local AECP/ACMP transmissions go directly to USB. The Ethernet copy carries reserved mark 0x40000000, preventing a second copy from the relay.

The relay no longer injects duplicate USB requests into the local Ethernet packet socket. It still forwards permitted traffic to remote Ethernet entities.

The USB socket admits only subtypes FA, FB and FC. No gPTP, MRP/SRP, AVTP stream data or MAAP uses it.

USB control uses priority 6 and the reserved mark, avoiding best-effort demotion. MRP is serviced first; each USB service pass drains at most 64 frames.

Existing mailbox rate limits and the [traffic priority order](traffic-priority.md) remain unchanged.

Previously, `softfab.c:tx_flush` sent every entity frame through Ethernet. Ethernet carrier also governed local ADP advertisements. Relay mirroring could not provide an independent USB advertisement lifetime.

## Protocol references

IEEE 1722.1-2021 sections 6.2.2.5 and 6.2.2.15 define advertisement lifetime and available index. Section 6.2.4 and Figure 6-2 define entity advertisement.

IEEE 1722.1-2021 sections 6.2.5.2.1–2 cover interface transmission.

Sections 6.2.7.1.5–6 and 6.2.7.2, with Figure 6-5, cover carrier changes.

Milan v1.2 sections 5.6.1 and 5.6.3.5.3 cover readiness and link restoration.

Sections 5.6.3.5.6/10 and Table 5.50 cover link loss and timers.

Milan v1.2 section 5.3.8.10 and Table 5.4 distinguish input counter reset on binding from persistent output start/stop counters.

IEEE 802.1Q-2018 section 10.7.6.3 defines Applicant transmission actions. With Milan Table 4.3's five-second LeaveTime, LeaveAll alone does not establish withdrawal when declarations resume.

## Validation

Farm tests cover no-link discovery, 20 link cycles, loaded reconnects, rapid toggles, concurrent streams and daemon resource growth. Relay namespace tests cover duplicate suppression.

Physical audio, pacing and hardware priority require separate board qualification. Native farm results do not establish those properties.
