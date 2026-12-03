# gPTP conformance suite

`flexptpd` against a Python tester across a veth pair, in a private user and network namespace (`unshare -rn`): no root, no real interface touched.

vethA is the DUT, vethB the tester.

Both run on software timestamps; the tester's clock is `CLOCK_REALTIME`, the DUT's a virtual clock over it (`-s -O -D`).

```sh
cmake -S linux -B build && cmake --build build      # build/flexptpd
tests/conformance/run.sh                            # self-tests, then every check
tests/conformance/run.sh -k g2                      # the checks whose name holds "g2"
tests/conformance/run.sh --selftest-only
FLEXPTPD=tests/conformance/mock_flexptpd.py tests/conformance/run.sh   # the harness against a test double
```

Exit 0 when everything passed. One `PASS`/`FAIL` line per check ID; the
evidence (a pcap and the DUT log per check, `summary.txt`) goes to
`tests/conformance/out/<time>/`, or `$OUT`.

Against the test double, a check in its `UNMODELLED` table is expected to fail: `XFAIL`, with the reason.

`XPASS`, one that passes, fails the run; so does `STALE`, a listed ID that no check reports in a full run.

## Files

| File | What |
|---|---|
| `gptp.py` | 802.1AS frames: build and parse every message and TLV; self-test |
| `status.py` | the `/dev/shm` status block (seqlock, `PtpGptpStatus` mirrored with ctypes and checked against `gptp_status.h`); self-test |
| `tester.py` | the L2 endpoint (software TX/RX timestamps, capture, pcap) and the roles: `GrandMaster`, `PdelayResponder`, `PdelayInitiator`, `ReverseSyncReceiver`, `send_signaling()` |
| `selftest_tester.py` | the tester against itself, no DUT |
| `dut.py` | `flexptpd` started per check, per the daemon's command-line contract |
| `checks.py` | the checks and their tolerances |
| `run.py`, `run.sh` | the runner, and the namespace around it |
| `mock_flexptpd.py` | a test double of the daemon, to exercise the harness; passing against it proves the harness, not the standard. `UNMODELLED` names the checks it does not model, and why |

## Checks

| ID | Asserted | Tolerance |
|---|---|---|
| G1.1 | a 2 s link drop: link down seen, status still refreshed, SLAVE again | within 10 s |
| G1.3a/b | idle CPU with stdin at EOF; SIGTERM | <= 2 %; exit within 1 s |
| G1.4 | runs on an interface without IPv4 | |
| G2.1 | Pdelay_Req interval in LISTENING, MASTER, SLAVE | 1 s +/-10 % |
| G2.2a | neighborRateRatio = (1 + responder rate) / (1 + DUT drift), 50 ppm / 20 ppm | 1 ppm |
| G2.2b | meanLinkDelay in 0..100 us, and the tester's own measurement | within 50 us |
| G2.3a-d | asCapable drops: link delay above the threshold; the 10th lost response (not the 9th); two responders; the DUT's own identity; and comes back | drop within 4 s (2.5 s after the 10th loss), back within 6 s |
| G2.4a/b | the DUT's Pdelay_Resp: turnaround; majorSdoId 1, two-step, logMessageInterval 0x7F, requestingPortIdentity, sequenceId, domain 0, controlField 5, t3 >= t2 | 10 ms |
| G2.5a/b | `ptp latency`: ingress 40 us, then egress 40 us, against the same DUT without: meanLinkDelay 20 us less, and as a slave its clock 20 us ahead, then behind (IEEE 802.1AS-2011 8.4.3) | 5 us |
| G2.5c-e | `ptp latency INGRESS EGRESS MBPS`: ingress 40 us at the link's own speed, as G2.5a; at another speed, and 0 at the link's own over 40 us at any: as without (IEEE 802.1AS-2011 8.4.3) | 5 us |
| G2.6a-c | the tester answers every Pdelay_Req from two clock identities: by default the DUT keeps requesting; with `ptp gptp cease 300` none after the third for 10 s, and a link toggle ends the cease (a request within 3 s, asCapable again); with `ptp gptp cease 8` the requests resume by themselves (Milan v1.2 4.2.6.2.5) | 10 s |
| G3.1 | each priority-vector field one better / one worse: SLAVE / MASTER; a path trace holding the DUT and stepsRemoved 255 are ignored | role within 6 s |
| G3.2a/b | Announce stops / Sync stops: reselection (counter or state) | 2.5..5 s / 0.25..1.2 s |
| G3.3 | Sync/Follow_Up 5 ms ahead from a foreign port identity: clock unmoved, syncRx 0; the same from the announcing port is used | 1 ms |
| G3.4a-e | as grandmaster: Announce fields (248/248, GM identity byte order, stepsRemoved 0, path trace [DUT], ptpTimescale); Announce 1 s; Sync two-step -3 (its flags twoStepFlag alone) with paired Follow_Up + TLV (its flags 0, IEEE 802.1AS-2011 11.4.2.3); Sync 125 ms; nothing sent once not asCapable | +/-10 % |
| G3.6a/b | the status block's path trace: as grandmaster [DUT]; as SLAVE to a grandmaster one bridge away, the bridge's Announce path trace then the DUT (IEEE 802.1AS-2020 10.3.9.23) | within 3 s / 15 s |
| G3.6c/d | the same master's trace grows to 62 entries: all 62 then the DUT, the 63 the layout holds; to 63 entries: none, never a trace cut | within 5 s each |
| G3.7a/b/c | as grandmaster, the mean interval over 10 s of Sync (125 ms), Announce (1 s) and Pdelay_Req (1 s): the first capture to the last over their count, within 0.1 % of the exact value (IEEE 802.1AS-2020 10.7.2.1, 11.5.2.1; Milan v1.2 4.2.6.2.2) | 10 s |
| G3.8a | as grandmaster, the Announce's clockAccuracy 0xFE and offsetScaledLogVariance 0x436A, a clock of unknown quality (IEEE 802.1AS-2011/Cor1-2013 8.6.2.3 b), 8.6.2.4 b)) | 4 s |
| G3.8b/c | every message's minorVersionPTP: 1 by default (IEEE 802.1AS-2020 10.6.2.2.3); 0 with `ptp gptp minorversion 0` (IEEE 802.1AS-2011 10.5.1, 11.4.1: the nibble reserved) | 4 s each |
| G3.9a-d | a slave of grandmaster A loses it, then takes grandmaster B 553 s from A's timescale; then B steps its time by 553 s, then by 0.5 s: no skew compensation beyond +/-1000 ppm, and locked again each time, time error under 1 ms | 30 s each |
| G3.10 | grandmaster alone, then SLAVE of the tester's better grandmaster: no Announce, Sync or Follow_Up sent in 5 s (IEEE 802.1AS-2011 10.2.11, 10.3.13: on a MasterPort only) | 5 s |
| G3.11a/b | as SLAVE, the tester's Sync goes on with no Follow_Up, then with Follow_Ups of another sequenceId: reselection as when Sync stops (IEEE 802.1AS-2011 11.2.13: only a Sync and its own Follow_Up are sync information) | 0.25..1.2 s |
| G3.12a/b | as SLAVE of a better grandmaster whose Announce has no path trace TLV: by default no path (IEEE 802.1AS-2020 10.3.9.23); with `ptp gptp pathretain on` the DUT alone, as when it was grandmaster, then with a TLV the trace and the DUT, and without one again the same (IEEE 802.1AS-2011 10.3.10.2.1 d)) | 3 s / 5 s |
| G3.13a-g | as SLAVE, each Follow_Up 150 ms after its Sync, after the next; Sync every 250 ms at logMessageInterval -3 with each Follow_Up 200 ms late, past the Sync's interval; Sync every 62.5 ms at logMessageInterval -3 with each Follow_Up 80 ms late, after the next Sync: reselection as when Sync stops; each Follow_Up before the next Sync at the same three rates, and the Follow_Up of every other Sync only: still SLAVE (IEEE 802.1AS-2011 with Cor1, 11.2.13 Figure 11-6: followUpReceiptTimeoutTime, the latest Sync) | 0.25..1.2 s / 3 s |
| G3.14a-c | as SLAVE, the tester's Announce 3.002 s apart (logMessageInterval 0): in every gap the DUT acts as grandmaster (its own Announce, Sync or Follow_Up from 2.7 s after one Announce to 1 s after the next), as the timeout instant passes first; 2.990 s apart: in none; 2.9995 s apart: in every gap, within the tie's 1 ms, the receipt times' error (owner ruling 2026-11-05, FPGA-gPTP #100 item 3: the timeout wins the tie; IEEE 802.1AS-2011 Figure 10-13, Figure 10-15 newInfo; Milan v1.2 4.2.6.2.3 Table 4.2) | 20 s each |
| G3.15a/b | grandmaster alone, then SLAVE of the tester's grandmaster (its time 10 ppm fast, the DUT's clock 20 ppm) for 33 s, then it stops: as grandmaster again the Follow_Up TLV's gmTimeBaseIndicator is one it did not carry before; its scaledLastGmFreqChange is 2^41 x (the DUT's time / the grandmaster's it followed - 1), from the DUT's kept tuning (IEEE 802.1AS-2011 10.2.8.2.1 j)-l), 11.4.4.3.7, 11.4.4.3.9) | 50 % or 100 ppb (software timestamps) |
| G3.15c/d | G3.15a/b with each Follow_Up 100 ms after its Sync and the grandmaster 30 ppm slow: the tuning set on a Sync counts from its Follow_Up | 50 % or 100 ppb |
| G3.15e/f | G3.15a/b with the grandmaster's rate moving 20 ppb a second, to about the DUT's own at the end: the frequency change is the grandmaster's when it stopped, not its average over the Syncs kept (330 ppb behind) | 100 ppb |
| G3.16 | port DISABLED with no peer: the DUT is its own grandmaster and path and sends no Sync, Follow_Up or Announce; the same after peer loss and a link flap; gmCapable off, priority1 255 or slave-only: no grandmaster (IEEE 802.1AS-2011 10.3.12.1.4 b), g), i)) | 2-15 s per transition |
| G3.17a/b | grandmaster alone, then SLAVE, then DISABLED by peer loss: as grandmaster again the Follow_Up TLV's gmTimeBaseIndicator is one more than before; a later link flap keeps it | 15 s |
| G4.1 | message interval requests 1/-2/1, then -128, 126, 127 (pdelay) | +/-10 % |
| G4.2 | a foreign-organization and a short TLV change nothing | |
| G5.1 | reverse sync off by default; on: domain 1 only, two-step, Follow_Up TLV, nothing on domain 0; default 90 % of the Sync interval, `interval 200`, `rate 50` | +/-5 % |
| G5.2 | time error by the egress method = the DUT's reported timeError = its virtual clock error | 50 us |
| G5.3 | the grandmaster stops: reverse sync goes on | >= 80 % of the expected count |

On veth with software timestamps the link delay measures 1-3 us, above 802.1AS's 800 ns, so every check runs with `ptp gptp nbthresh 100000`.

`ptp rsync rate PCT` is taken as PCT of the incoming Sync *interval* (`RSYNC_RATE_IS_INTERVAL_PCT` in `checks.py`).
