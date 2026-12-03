# Peer delay requester checks

Build the real requester against deterministic timestamp and transmit stubs. No sockets, clocks, interfaces, or hardware are accessed.

```sh
sh validation/gptp-ascapable/run.sh FLEXPTP OUTPUT_BINARY PROFILE
```

Use the fully patched flexPTP source and the installed flexptpd configuration. Omitting PROFILE runs the requester checks without configuration checks.

The checks cover the fifth loss, missing Follow_Up, response deadlines, duplicate responses, cease duration, recovery, and unchanged 802.1AS-2020 defaults.

The Milan profile selects `ptp gptp pdelay2011 on` and `ptp gptp lostresp 3`. Changing the transmitted minor version alone does not select requester behavior.

IEEE 802.1AS-2011 Figure 11-8, including both corrigenda, compares lostResponses before incrementing. Thus four losses retain asCapable, and the fifth clears it.

Milan v1.2 4.2.6.2.6 permits an implementation choice for late responses. This profile rejects responses beyond 15.006181 milliseconds, including the round trip and clock tolerance.

A duplicate invalidates its exchange. It counts as one loss, including duplicates arriving after completion. Three successive requests answered by different clocks start the configured cease.

The default requester retains its existing 802.1AS-2020 behavior. The profile option is independent of minorVersionPTP and the cease interval.
