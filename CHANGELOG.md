# Changelog

## 4.0.4

Hosts see USB device revision 40.04 (`0x4004`).

Updating to 4.0.4 resets the controller settings (names, bindings, formats, maps) once, because the entity model changes ([updating](docs/avb-loopback.md#updating-to-404)).

### Kernel

- The kernel is Linux 7.3, up from 7.1: `uname -r` reads `7.3.0-tdm8-pb2-rt`.
- The PocketBeagle 2 and the SK-AM62B-P1 take one kernel configuration of their own, with the boards' drivers built in ([kernel configuration](docs/build/config-map.md#kernel-configuration)). The kernel image is half the size.
- The release kernel has no debugfs, tracers or perf: build with `KL_DEVELOPER=1` for them.
- The Ethernet driver drops a frame whose DMA descriptor names no valid port, counted in `rx_dropped`. Before, such a frame could crash the kernel.
- The kernel scripts refuse a kernel tree of another release before they patch it.

### Audio and streams

- After a grandmaster change, gPTP steps the clock once when it is more than 100 us off. Below 20 ms it was slewed, for up to a minute ([finding 9](docs/findings/09-servo-windup.md#a-step-onto-a-new-grandmaster)).
- `ptp gmstep NS` in flexptpd's configuration file sets that threshold; 0 turns the step off, and anything but a number is refused.
- Each step of the gPTP clock gives every sent stream one mr toggle, one MEDIA_RESET and 2 s of tu, without a sequence gap. A slew gives none.
- A toggled mr stays for at least eight PDUs (IEEE 1722-2016 4.4.4.3). milan-mediad logs each step and its amount to syslog.
- MAAP takes PDUs from the all-zero source address as a peer's (IEEE 1722-2016 Annex B). They were dropped, so a range such a peer held could be claimed over it.
- The loopback is between the AVB streams: a controller maps any received stream channel onto "Loopback In", and "Loopback Out" onto any sent one ([guide](docs/avb-loopback.md)).
- USB is 32 × 32 again: input channels 33 and 34, "Loopback 01" and "Loopback 02", are gone ([USB audio names](docs/usb-names.md)).
- The SK-AM62B-P1's streams start without waiting for its headset codec, about 4 s sooner. The jack and its microphone join when the codec appears.

### Boot

- The SK-AM62B-P1 boots with no U-Boot countdown, 2 s sooner. A card that still has the old 2 s changes over once a slot is marked good.

### USB network

- A Windows 10 or 11 host without a working NCM adapter can use RNDIS: `TDM8_NET_FUNCTION=rndis` in `/data/etc/avb/usb-net.env` ([RNDIS](docs/integrator/usb-rndis.md)). NCM stays the default.
- An empty `TDM8_NET_FUNCTION` stops the gadget, as an unknown value does. It no longer builds an ECM network without the rate cap.
- A Linux host kit gives the board a stable interface name and a ping that keeps working ([Linux hosts](docs/linux-hosts.md)).
- On a USB replug the control relay attaches only its USB side again when its Ethernet side is intact ([control relay](docs/control-relay.md)).
- The relay's six devices have descriptions and a link group of their own, so `ip link show group default` lists only the board's interfaces.

### Building and developing

- The root file system builds its packages in parallel, each seeing only the packages it declares ([parallel build](docs/build/buildroot.md#per-package-directories-and-parallel-build)).
- `make release` builds only from clean checkouts at their pins, in a new output folder, with its documented inputs ([what it guarantees](docs/build/reproducible-build.md#what-make-release-guarantees)).
- Every download of the release image's root file system is checked against its hash.
- `make dev-*` builds one piece and `deploy-*` tries it on a board ([one piece](docs/developer/build-one-piece.md)).
- A reboot drops a file or module on trial. `rollback-slot` takes back a kernel or device tree, on the PocketBeagle 2 and the SK-AM62B-P1.
- `make sim` runs the 32 × 32 bridge on a PC, without a board.
- The classic BPF filters the board attaches with `tc` have readable source: `prio_bpf.py` prints and names each one ([reading the filters](docs/traffic-priority.md#reading-and-debugging-the-filters)).
- The guides are shorter and checked against the code, with a new [audio debugging guide](docs/developer/audio-debug.md).
- Each pull request needs a signed local CI run at its head ([continuous integration](docs/developer/ci.md#local-ci-mandatory)).
- The CI checks also run under `act` on a host without the AppArmor setting, or with a read-only folder around the checkout.

## 4.0.3

The first release since 4.0.1. 4.0.2 was not released: its release candidates, 4.0.2-rc0 to rc20, were for testing.

Hosts see USB device revision 40.03 (`0x4003`).

The main changes, each detailed in the list below:

- After a 1 s Ethernet link loss, Talker streams return in about 11 to 12 s instead of about 30 s: MAAP probes its held range again.
- The Ethernet driver drops what the talker queued while the port was down; after a clean grandmaster handover, PDUs carry tu for 0.25 s.
- flexptpd stays locked through a CPU load step: its servo follows the clock's frequency as board power moves it.
- A new grandmaster a few ms off is followed at the clock's full rate: flexptpd's servo no longer winds up. Some grandmaster-change orderings still overshoot ([#83](https://github.com/kebag-logic/ti-sitara-am65x-bsp/issues/83)).
- The USB loopback is a Talker source a controller can map. Updating to 4.0.3 resets the controller settings once: the entity model changes.
- A talker catching up after a late wake no longer holds back its PDUs: its pace waits sleep, and class A's TX NAPI thread runs above it.
- ADP announces once after a link-up draw, not 13 times. LATE_TIMESTAMP again counts a single PDU stamped in the past.
- GPTP_GM_CHANGED counts a grandmaster lost and back. A late talker no longer moves the SK-AM62B-P1 microphone's pitch or drops its frames.
- The SK-AM62B-P1 runs the same image; its 3.5 mm jack plays at 0 dB, and its AVB stack starts when its PHY attaches late.
- The SK-AM62B-P1 starts AVB after a power-on that held the PMIC's interrupt line. It has no identify key: IDENTIFY blinks LD11, and SW5 is the power button only.
- Maintainability, no change to what the boards run: one make target per build step, each board's facts in one file, the documentation in one place.
- A release build in a pinned container with a build receipt, and continuous integration on every pull request.

In detail:

- After a late wake, the talker sleeps out its pace waits and spins only their last 20 us.

  It spun them whole. During a catch-up, the Ethernet driver's TX NAPI thread, on the talker's CPU below its priority, then got no CPU.

  The PDUs posted meanwhile were held for up to about 1 ms, then sent at once.

  The class A shaper then delivered the PDUs after them late, outside a 125 us presentation time offset's window.

  A catch-up whose slots leave the talker no time to sleep no longer holds them either: the next item puts the NAPI thread above the talker.

  At the pacing check, before the kernel's path, each gap is at least the spacing less 20 us. Ten slots span at least nine spacings less 1 us.

  The schedule forgives a wait up to 20 us late. The window can delay later slots and slow recovery.

  A skip keeps the schedule too: the first slot after the slots a late wake skips still leaves the pace after the PDUs before it.

  The SK-AM62B-P1's microphone (Jack In) took the frames its codec captured while the talker was late for an excess.

  Its rate servo then moved the pitch by up to 1000 ppm, and past twice its queue it dropped frames.

  Jack In now judges its queue at the level its slot was due to see, as the talker does for the USB channels.

  After skipped slots, their frames go at once. A talker later than Jack In's queue leaves the level unjudged.
- Class A's TX NAPI thread runs at SCHED_FIFO 71, above the talker's 70 on the talker's CPU (`AVB_NAPI_A_TX_PRIO` in `avb.env`).

  A talker catching up after a late wake can no longer hold off the thread that hands its PDUs to the Ethernet controller.

  The class A shaper still decides when each PDU goes on the wire.

  The talker gives up about 9 us of each 125 us slot to it. Class A's RX NAPI thread stays at 68, below the listener.

  The boot reads the priority back and starts no AVB stack when it is wrong. 70, the talker's own, is refused.

  The talker's own priority (`AVB_MEDIAD_PRIO`) must be 0 to 99 in plain digits: the boot and `milan-mediad` refuse `+70` or `070`.

  `avb-irq.sh check` fails when the running talker is on the other side of the thread than the settings put it.

  An empty `AVB_NAPI_A_TX_PRIO` puts the thread back at `AVB_NAPI_PRIO`, 68, as before.
- GPTP_GM_CHANGED counts a grandmaster lost and back (+2), as GET_AVB_INFO shows it.

  Boot beside a grandmaster that already announces counts 0, and so does a link flap while the board is grandmaster.

  The first grandmaster after boot can be the board itself: another one taking over then counts 1.

  Changes that come and go between two 100 ms polls are counted too, from flexptpd's own count.

  An ordinary restart of milan-ctrld counts nothing. A restart of flexptpd under another grandmaster counts 2: it names the board's own clock first, then that grandmaster again.

  Rare cases around a restart or a first read can still count wrong, until milan-ctrld restarts or the board reboots. `softfab.c` lists them.
- LATE_TIMESTAMP again counts a single PDU stamped in the past on a locked input, once per PDU.

  Since 4.0.2-rc3 such a PDU was played where the stream left off, and not counted.

  A stamp a few frames off the stream but not yet past is not counted, also just after a step of gPTP time back.

  While the USB host takes no audio, a PDU stamped more than 250 us in the past is counted too.
- After a link-up the entity announces itself after a random 0 to 4 s delay, then every 5 to 9 s (Milan v1.2 5.6.3.5.3).

  It no longer repeats that 13 times, 500 ms apart.

  One ENTITY_DISCOVER soon after a link-up got 11 to 13 ENTITY_AVAILABLEs in 6 s; now it gets 1 or 2.

  At a start with the link already up, a service restart too, the delay is 0 to 2 s (5.6.3.5.2).
- `milan-linux/tools/fetch-milan-fpga.sh` fetches its tree again when a patch was added, edited or dropped, and `make` rebuilds from it.

  A reused tree kept a dropped patch, so a host build could still hold the repeats.
- A PHY not attached at boot no longer stops the AVB stack: the boot gate no longer reboots the board for it.

  The SK-AM62B-P1 booted without its stack, then rebooted in a loop: its boot link check could not read the PHY.

  A PHY not attached to eth0 yet (`SIOCGMIIPHY`: `EINVAL`, `EOPNOTSUPP`, `ENODEV`) is read again for up to 3 s, once per boot, then reported `PENDING` (exit 3).

  Any other read error is still a failure, so the PocketBeagle 2 fails closed as before. `PENDING` goes to syslog, not the kernel log.

  PAUSE and EEE are still set off before the check. A PHY that reads and shows either on still takes eth0 down.

  After each admission with a `PENDING` check, one verifier checks that open again every second, up to 300 s ([link policy](docs/link-policy.md)).

  It runs outside the admission lock, ends with a stop, a close or a new open, and refuses only the open it checked.

  A port closed between preparation and admission is opened again before admission. The PocketBeagle 2's boot is unchanged when its PHY reads.
- The USB control relay attaches to usb0 again by itself when usb0 comes back, so the entity stays visible to the USB host's controller.

  After the host's USB network dropped and returned, the relay's copies kept failing (`tc mirred to Houston: device usb0 is down`) until a relay restart.

  A watcher on CPU 0 reads usb0 every second. When usb0 is back after a drop, or as a new device, it stops and starts the relay ([USB control bridge](docs/control-relay.md)).

  It never changes the gadget or usb0's link. Both boards run the same relay.
- The SK-AM62B-P1's jack plays at 0 dB from every boot, not at the codec driver's -23.5 dB.

  The sound modules load after the AVB stack starts, so the mixer script found no card, waited 10 s in the boot and gave up unseen.

  A udev rule now sets the mixer when the codec's card registers, after the driver's defaults ([SK bring-up](docs/integrator/bring-up-sk-am62b.md)).

  The stack's start no longer waits for the card. The script logs to syslog. The headset microphone (Jack In) is set as before.
- The USB loopback is a Talker source: a controller can map "Loopback 01" and "Loopback 02" onto any Talker stream's channels (4.0.4 replaces it: [the AVB stream-port loopback](docs/avb-loopback.md)).

  They are mono AUDIO_CLUSTERs of STREAM_PORT_OUTPUT 3. The PocketBeagle 2 has them at offsets 8 and 9 (64, 65), the SK-AM62B-P1 at 9 and 10 (67, 68).

  A mapped channel carries what USB input channels 33 and 34 return: output channels 1 and 2, delayed by the loopback latency, bit for bit.

  It is silent when the computer plays nothing.

  `SET_NAME` renames them; input channels 33 and 34 take the name at the next boot.

  The model IDs change to `0x024B4C4250420203` and `0x024B4C534B000103`.

  Updating to 4.0.3 resets the controller settings (names, bindings, formats, maps) once because the entity model changes; the previous settings stay on the other slot for a rollback.

  milan-ctrld logs one warning naming the previous model's journal and never changes, renames or deletes it. A provisioned bridge's fixed `journal-soc-<id>.bin` stays too: the new model saves beside it, to `journal-soc-<id>-<model>.bin`.

  On a board first started on the new model, milan-ctrld creates a blank journal for the previous model.

  A rollback to the other slot then starts there on its defaults.

  milan-ctrld starts whatever saved state it finds: when it cannot read or import it, it logs why and starts on the model's defaults.

  A PocketBeagle 2 microphone tap never takes the loopback's offsets, with or without the loopback running. A frame the USB return never plays is silent on the mapped channel.

- The SK-AM62B-P1's 3.5 mm jack plays: its playout no longer jumps forever on the codec's 1.1 ms fixed latency.

  The codec's path holds frames past its PCM buffer, so the first presentation error after a placement was 1.1 ms.

  That is over the 1 ms that places a playout again: the jack's playout was placed again every 100 ms, and the jack stayed silent.

  The jack's playout now measures that latency after each placement and skips as many frames. Any later error past 1 ms still places it again.

  milan-mediad logs the latency it measured, once per placement, at most once every 10 s. The USB gadget's playout does not measure and is unchanged.
- The SK-AM62B-P1 starts its AVB stack after a power-on that left the PMIC's interrupt line held low.

  The board's supply was removed while its USB cable stayed connected. Every later boot, on either slot, stalled 28.7 s (`irq 25: nobody cared`).

  The AVB PHY then read as powered down (BMCR `0x1940`), so `avb-link` refused it and the stack never started. Only removing the supply and the USB cable cleared it.

  On the SK the PMIC's nINT, the SoC's EXTINTn and both DP83867 INT/PWDN_N pins are one net. After a reset that pin is the PHY's power-down input.

  The PMIC driver now clears, once at probe, the interrupt flags already pending (kernel patch `0040`). It masks them in software only, so a pending flag held the line.

  It logs what it found, once: `pending at probe: INT_SOURCE ...` with the raw flags, `MASK_CONFIG` and `POWER_UP_STATUS`. A boot with nothing latched prints nothing.

  `POWER_UP_STATUS` is cumulative: nothing clears it, so it does not show how this power-up happened.

  Failed I2C transfers are retried. If the line is not read back released, the PMIC's interrupt stays disabled until the next boot, and the line says so.

  Which flag held the line on the board is still open. That log line names it on the next such power-on.

  The driver does not use regmap's `init_ack_masked`. That acks every masked flag at each interrupt request, and could lose a power-button release.

  The PocketBeagle 2 runs the same kernel and PMIC, so it gains the clear and the log line too.

  The SK's AVB PHY makes INT/PWDN_N an interrupt output at every reset, `ti,int-pwdn-output` (kernel patches `0041`, `0042`). A held line can no longer power it down.

  The driver writes that setting from known bits and reads it back. A missed MDIO read can no longer make the PHY drive the line.

  If that setting fails at probe, the driver stays bound and the port's open retries it. A second failure refuses the open, never the generic PHY driver.

  Every PHY interrupt source stays masked, so the PHY never drives the line. Wake-on-LAN is neither offered nor accepted for that PHY.

  The PocketBeagle 2 Ethernet Cap wires the pin to a GPIO of its own and is unchanged. Its build fails if its tree sets `ti,int-pwdn-output`.

  The `avb-link` check that refuses a powered-down PHY is unchanged.

- The SK-AM62B-P1 has no identify key. A controller's IDENTIFY blinks LD11; SW5 is the power button only.

  `milan-bridge.sh` starts `milan-ctrld -B none` on the SK's device tree, whatever `avb.env` or `/data`'s `local.env` set. The SK's `avb.env` no longer sets `AVB_IDENTIFY_BUTTON`.

  A short SW5 press while running does nothing. Holding SW5 for 7.2 to 8.8 s is an unclean hard power-off, as before.

  The PocketBeagle 2's USER button still toggles Identify, unchanged.

  The SK card build checks `-B none` in the image's `milan-bridge.sh`, and now extracts that file first. A local CI test checks that the card checks read only extracted files.
- Continuous integration, no change to what the boards run. Each pull request runs `make check` and a privacy scan on GitHub Actions, with no secret and no board ([continuous integration](docs/developer/ci.md)).
- flexptpd stays locked through a load step on all four cores: its servo follows the PHC's frequency as board power moves it (flexPTP patch `0033`).

  Four loaded cores move that frequency 135 to 195 ppb within 10 s.

  With 4.0.2-rc10 the time error then peaked at 94 to 119 ns, past the 100 ns lock limit, and lock was lost once.

  On the board, five load onsets now peak at 48 to 73 ns, and flexptpd stays locked through them and through a 1 h soak under load.

  Between load steps the time error falls from 17.5 to 10.6 ns rms. The cost: the tuning's Sync-to-Sync steps grow from 0.88 to 1.56 ppb rms.

  The media clock does not show that cost: audio stayed bit-exact through the onsets and the soak, and no stream counter moved.

  `ptp servo st`, `sg` or `stm` in flexptpd's configuration file no longer aborts flexptpd, and `stm default` restores the start value (flexPTP patch `0034`).

  Local CI applies the flexPTP patches to the pinned fork, runs the fork's unit tests, and replays the servo through recorded load onsets. It needs a fork clone: `FLEXPTP_TREE`.
- flexptpd's servo no longer winds up past the clock's frequency limit (flexPTP patch `0035`, [finding 9](docs/findings/09-servo-windup.md)).

  A new grandmaster a few ms off, under the 20 ms step threshold, is slewed.

  On the SK-AM62B-P1 the commanded tuning reached 15.9 M ppb at 5 ms and 59 M ppb at 8.8 ms, against the clock's limit of 488281 ppb.

  The clock stayed at its limit past zero: the time overshot by 3.7 ms, and the lock came after 57.5 s (8.8 ms: none in 60 s).

  The tuning now stays within the limit the PHC reports, and the servo predicts with the tuning the clock took. Within the limit nothing changes.

  On the host, 1, 5 and 8.8 ms lock in 16, 26 and 34 s, with an overshoot of 4 ns at most; 50 ms is stepped as before.

  The step threshold stays at 20 ms: no new steps.

  A grandmaster change while tracking carried the servo's state over: a step of 0.5 to 2.5 ms overshot by up to 174 us on the host.

  The servo now starts afresh from the clock's frequency on the first Sync after the grandmaster change, if that Sync's time error moved more than 1 us.

  Host cases, 8 Sync/s, new time with that Sync: +-2, 5 and 10 us, and +-0.5, 1, 2.5, 5, 8.8 and 19.9 ms.

  Each overshoots 4 ns at most.

  At the 1 us threshold, -1 us is carried over (324 ns overshoot) and +1 us restarts (4 ns). Both are within the 1 us bound the test holds.

  If the new time arrives a Sync later, the same grandmaster steps, or a short gap rejects that Sync, 0.5 to 2.5 ms still overshoot as before ([#83](https://github.com/kebag-logic/ti-sitara-am65x-bsp/issues/83)).

  That is up to 174 us, with 2 zero crossings. Lock times after a change are informational.

  flexptpd's binary changes.
- The release build in a pinned container, no change to what the boards run. A container build and a host build of one commit give the same images.

  `make release` runs the whole recipe and writes `images/receipt-VERSION.json`: the build's inputs, tools and image hashes ([building in a container](docs/build/container.md)).
- After a 1 s Ethernet link loss, the bridge's Talker streams return about 11 to 12 s after the loss instead of about 30 s.

  On the board, its peer saw no late PDU and no sequence error across the bridge's own link losses.

  Streams from a peer that draws a new address range at the link's return still take about 30 s.

  MAAP probes the address range it held again (IEEE 1722-2016 Table B.7 note a), so every Talker keeps its destination and is declared again at once.

  If another device took the range meanwhile, MAAP takes a new one, and those streams wait out the 29.5 s hold-off as before.

  After `ip link set down` and up, the PocketBeagle 2's Ethernet driver drops what the talker queued while the port was down, instead of sending it seconds late.

  It drops on each port as that port opens, and counts the frames in the port's TX dropped counter (`ip -s link`): 512 per link loss on the board.

  After a clean handover from one grandmaster to another, Talker PDUs carry tu for 0.25 s (Milan v1.2 Annex B.1.1), not 2 s.

  Any other grandmaster change keeps 2 s: one lost, one found from none, or any while flexptpd's block cannot be read.

  Without a grandmaster, tu clears after those 2 s, as before. Outputs first started under a steady grandmaster carry no tu.

  The talker holds tu for each change it reads, also with no output streaming while the USB loopback keeps it running, as on the board.

  So a link loss that makes the bridge its own grandmaster, then finds the other again, holds tu 2 s from the return.

  Without the loopback, outputs restarted under the same grandmaster carry no tu.

  A talker that cannot open AF_XDP logs why before it sends on a packet socket.
- Documentation in one place, no change to what the boards run. Every guide lives under `docs/`; [docs/README.md](docs/README.md) sends integrators, managers and developers each to one entry page.

  The top-level `README.*` copies are gone. Comments in scripts, device trees and root file system files name the `docs/` page instead.

  Local CI checks those names, and checks the uppercase words in shell examples against the placeholder table.
- One entry point per build step, no change to what the boards run. The top-level `Makefile` names them (`make help`): loaders, kernel, root file system, bundle, cards.

  It is the one copy of the release recipe; `tools/test_makefile.py` holds it to its command lines. The three `build-tdm8-uac2*.sh` scripts take their shared kernel and boot menu steps from `scripts/lib/board-build.sh`.
- Configuration in one place, no change to what the boards run. Each board's facts live in `boards/<board>.conf`: U-Boot tree, defconfigs, output folder, staged modules and device trees.

  The build scripts read them there. `tools/check_board_confs.py` and `tools/check-tdm8-env.sh` run in local CI. The [configuration map](docs/build/config-map.md) lists the build knobs and the copies that stay.
- Build reproducibility. The PocketBeagle 2 and SK loaders that `build.sh` makes are the same bytes for one commit, from fresh source trees; the card loaders stay the pinned ones.

  A rerun of the root file system build on the same tree changes nothing; it removes only the kernel modules it installed.

  The MYIR kernel's version string carries the commit date and a fixed build user and host.

  Every build takes the commit date from `tools/version.py epoch`; the kernels' version strings give it in UTC. Without git metadata a build carries the build time instead of failing.
- Build safety, no change to what the boards run. `build.sh` stops at the first failing command.

  The root file system build stops on missing or stale staged kernel modules; `KL_MODDIR_OPTIONAL=1` turns that into a warning.
- The SK-AM62B-P1 runs the PocketBeagle 2's kernel, image and RAUC bundle on an A/B card. Its own files are picked at boot from the device tree.
- USB loopback on every board: the computer's input has 34 channels.

  Channels 33 and 34, "Loopback 01" and "Loopback 02", carry back what the computer plays on output channels 1 and 2, bit for bit.

  The latency is constant (about 6 ms by design), with or without Milan streams ([docs/usb-names.md](docs/usb-names.md#the-loopback)).
- The USB descriptors change only by that: 34 input channels and their 2 names. The output side, the AVDECC model, the streams and the `ios` profile (still 32 × 32) are unchanged.

  `TDM8_LOOPBACK_CHANNELS=0` in `/data/etc/avb/local.env` turns the loopback off.
- On the SK-AM62B-P1, the 3.5 mm jack's microphone is an AVDECC audio cluster, "Jack In", after the 32 outputs.

  A controller maps it into any channel of the last stream output with ADD_AUDIO_MAPPINGS. Unmapped, it carries nothing.

  It is rate-adapted to the media clock, so it is not bit-exact. The SK model ID changes to `0x024B4C534B000102`: an SK keeps no saved settings of the previous model.
- milan-mediad reaches ALSA through one module (`alsa_port.c`), with one policy for every PCM: open, buffer sizes, start and stop, xrun and suspend recovery.

## 4.0.2-rc3

Release candidate for testing, not qualified. It includes the 4.0.2-rc2 changes, which were not published on their own (the first three lines).

- A boot that the deadline reboots first saves its evidence to `/data/log/failed-boot`: the failed health criterion, `dmesg`, syslog and the failed init steps. The newest three are kept.
- The kernel has no GPU or display drivers. The board no longer loads the PowerVR driver and its display helpers (about 1.2 MB), whose probe failed at every boot.
- The M4F's remoteproc driver loads only with diagnostics on, for the observer. A release boot no longer logs a failed firmware load for `am62-mcu-m4f0_0-fw`.
- CLOCK_DOMAIN 0 stays LOCKED while the media clock holds over for a disconnected AAF clock-source stream (5 s).
- SET_CLOCK_SOURCE to a locked source no longer counts an UNLOCKED/LOCKED pair.
- LATE_TIMESTAMP counts only packets that arrived too late to be played.
- Re-patching an input to another talker resets its counters (MEDIA_LOCKED 1, MEDIA_UNLOCKED 0).
- milan-mediad no longer loses on-time PDUs at PTO 0.125 ms. They were lost in bursts about every 195 s, rc1 included.
- The listener's drain and the playout's take, which were free-running, now share one 125 us grid at a fixed half-tick offset.
- The playout never takes a frame whose drain is still in progress.
- GPTP_GM_CHANGED no longer counts this clock standing as grandmaster before any Announce since link-up. It reads 0 after boot, link flaps and flexptpd restarts on an unchanged grandmaster.
- The USB-to-Milan bridge is ported to the TI SK-AM62B-P1 starter kit, Ethernet on RGMII2, built by `build-tdm8-uac2-sk.sh card`. It has not run on an SK board yet.
- On the SK-AM62B-P1, the 3.5 mm headphone jack is an output: clusters "Jack Out L" and "Jack Out R", which a controller maps from a stream input.
- Hosts see USB device revision 40.02 (`0x4002`), as for 4.0.2-rc0 and rc1.

## 4.0.2-rc1

Release candidate for testing, not qualified.

- Fixes 4.0.2-rc0, which never appeared on USB and went back to the previous slot after three boots.
- The cause: the board's shell wrote the USB channel names one line at a time, the kernel kept only the last one, and the USB gadget was not built.
- The talker again sends a slot that woke late while it can still be presented (125 us before its presentation time).
- 4.0.2-rc0 dropped such late slots below half the PTO.
- A forward gPTP step counts as one only past 50 ms, as in 4.0.1; a smaller apparent jump is a late wake.

## 4.0.2-rc0

Release candidate for testing, not qualified.

- Listeners play each sample at its AVTP presentation time; the USB leg follows at a constant 1 ms, the same across starts and relocks.
- Listeners accept AAF frames up to 2.126 ms early (Milan 4.4.2.1); a frame that arrives after the playout lead counts as LATE_TIMESTAMP.
- An AAF media clock source that pauses for up to 5 s is held; its return continues on the held timeline without a restart.
- The talker skips the slots it can no longer deliver in time after a late wake, instead of falling behind; a forward gPTP step is told apart from a stall.
- CLOCK_DOMAIN 0 stays LOCKED on its INTERNAL source; it no longer flaps between LOCKED and UNLOCKED (Milan v1.2 5.3.11.2).
- USB audio names follow the AVDECC names: the streams are "AVB In" and "AVB Out", the channels "AVB In 01".."AVB In 32" and "AVB Out 01".."AVB Out 32".
- Hosts no longer show "Playback Inactive" / "Capture Inactive". A controller's rename of a channel reaches USB at the next boot ([docs/usb-names.md](docs/usb-names.md)).
- New optional USB profile for iPhone and iPad hosts: `TDM8_USB_PROFILE=ios` in `/data/etc/avb/local.env`.
- The iOS profile gives the first two computer-to-network channels front left/right. Apart from that and the names above, the default USB descriptors are those of 4.0.1.
- VERSION accepts a release-candidate suffix `-rcN`. Hosts see USB device revision 40.02 (`0x4002`).

## 4.0.1

- Boot falls back to slot A only after one retry of the environment read; a pending update into B is kept.
- Before, a failed first card access in U-Boot made the first reboot after an update into B come up on A.
- The factory card's `boot.scr` is now built from the tree, with Buildroot's `mkimage`, so the tag rebuilds the whole card.
- The three loaders come from outside the tree and are pinned by sha256. They are byte for byte those of 4.0.0.
- Hosts see USB device revision 40.01 (`0x4001`).

## 4.0.0

Release name "4.00.00". VERSION, tags and file names say `4.0.0`.

- 4.0.0 is the validated 3.96.42 software under a new major version, by owner decision. It rebuilds byte for byte from its tag, like 3.96.42.
- Only the version, the build date and the USB device revision differ from 3.96.42 in the image.
- Since 3.96.40: a grandmaster's frequency change after a takeover is measured over the last 6 s of Sync messages.
- Since 3.96.40: the gPTP daemon builds from its pinned fork revision with this tree's recipe.
- Since 3.96.40: Buildroot is pinned, and the image, the bundle and the SD card rebuild byte for byte from the tag.
- Hosts see USB device revision 40.00 (`0x4000`). From 4.0.0 it packs MAJOR, one-digit MINOR and two-digit PATCH; the build refuses versions it cannot pack.
- New: how to rebuild a release from its tag, the factory card layout and root login are documented.

## 3.96.42

- Rebuild every file of the image, the bundle and the SD card byte for byte from the release tag, in any directory.
- Pin Buildroot (`buildroot.pin`), and take every build date from the BSP commit.
- No functional change from 3.96.41. Hosts see USB device revision 96.42.

## 3.96.41

- Report the grandmaster's frequency change after a takeover from the last 6 s of Sync messages, closer to the rate on the wire.
- The clock's own rate and time at the takeover are unchanged.
- Build the gPTP daemon from the pinned fork revision with this tree's Buildroot recipe, so the release rebuilds bit for bit from its tag.
- Hosts see USB device revision 96.41.

## 3.96.40

- Bring the Ethernet link back sooner after an AVB service restart: the PHY trains while the traffic filters are installed, as at boot.
- Derive the USB device revision from the image version. Hosts see revision 96.40.

## 3.96.39

- Re-admit the Ethernet port after an administrative restart, so it recovers without a reboot.
- Announce the entity as soon as the link returns, then repeat the announcement so a late far side still sees it.
- Never relay USB management traffic addressed to the board itself onto the Ethernet port.
- Keep the AVB services running when the link is toggled rapidly.
- Reset the gPTP lock status on every grandmaster change, so it is reported only after the clock has settled on the new grandmaster.
- Derive the USB device revision from the image version. Hosts see revision 96.39.
- Kernel version string carries the neutral build identity.

## 3.96.34

- Report gPTP lock only after the phase error magnitude settles, so a settling clock is no longer reported as locked.
- Apply the initial gPTP phase at Sync ingress and correct the startup clock prediction.
- Start the admitted AVB stack and copper link training earlier in boot, and keep discovery and clock readiness through startup.
- Decouple control discovery from MAAP, and improve discovery recovery and saved model migration.
- Shorten full-width sample copies in the media path.
- Derive the USB device revision from the image version. Hosts see revision 96.34.

## 3.96.29

- Ship the 32-channel USB bridge with diagnostics off by default.
- Derive the USB device revision from the image version. Hosts see revision 96.29.

## 3.96.21

- Bound milan-ctrld's exit after SIGTERM to its deadline and keep the journal writer's failures visible.
- Give the AEM entity the release as firmware_version, apply the owner's hostname before syslogd, and run milan-rx-filter best effort.
- Keep each CPSW receive steering rule matching while the rx-mode update rewrites it (ethcap 0022).
- Keep CPU 0 responsive under flood: TX NAPI threads by queue, best-effort NAPI time-shared, layout checked before any write (ethcap 0023).
- Strict priority at every DMA and bus arbitration point, one traffic shaper, no round robin (ethcap 0024-0036).
- Start milan-mediad once milan-ctrld's datapath is ready, and bring the AVB USB gadget up before udev's coldplug.
- iproute2 is built from source with libmnl and adds devlink, rdma, vdpa, netshaper, tipc, dcb and dpll.

Known issues:

- The 3.96.11 talker ships; it fails 26 of 38 pacing scenarios. The fix moves to a later build.
- USB audio is not bit-exact under stress. Deferred to a later build.
- Deferred: the grandmaster-rate estimator, AECP p99 latency under stress, three further open issues, and the boot-time target under 15 s.
- Board test harness: the USB entity link-flap test can fail on the host's 0.25 s USB probe under load; 3.96.11 fails it the same way.

## 3.96.11

- Write saved-state journal operations behind from RAM, retrying failed writes, and bound the exit's drain. Install the PRU/M4F observer, off by default.

## 3.96.10

- Keep one USB link netlink socket for the worker's life; split saved-state writes from their sync so slow media meet the program timeout. Preserve assertions.

## 3.96.9

- Respin built-but-not-shipped 3.96.8 with asynchronous USB discovery and repaired SRP/format-change and carrier-origin ADP harness checks. Include the opt-in management CPU policy, disabled by default; preserve priority assertions.

## 3.96.8

- Merge the load-test isolation, evidence and harness fixes with the board fixes for NTP, MAAP persistence and board checks.
- Demote FIFO helpers to checked SCHED_OTHER/nice10; test production entries; preserve assertions.

## 3.96.7

- Stop playout during backoff so intentional queue refill does not count as USB underruns; preserve genuine underrun accounting. Measure loop pitch over its complete observation interval.
- Account for servo tuning application time when estimating the previous grandmaster rate, reset unusable Sync history, and floor the signed frequency-change encoding.
- 3.96.6 was skipped and never shipped; this release combines the intermittent-failure fixes and the grandmaster-change fixes.

## 3.96.5

- Derive the Kebag-Logic prototype model identity and USB serial prefix from entity.conf; retain certification_version 0.0.0.0.

- Preserve live media fixture mappings when replacing NVM test publishers.
- Read control-plane media snapshots without truncatable mappings, retaining the last complete sample and following replacement publishers safely.

## 3.96.4

- Complete CRF multicast setup before accepting packets for a new binding, preventing setup delay from creating late timestamps.

## 3.96.3

- Preserve the selected media clock during datapath snapshot contention, preventing false AAF lock transitions.

- Retain the last complete AECP counter snapshot while its publisher is busy.
- Revalidate the live CRF binding before counting a receive timeout after unbind.

## 3.96.2

- Add monotonic media-path and USB completion diagnostics without changing sample or routing decisions.
- Bound observed kernel waits during host-test teardown and exclude intentional idle silence from transmit diagnostics.
- Preserve unchanged USB audio inputs during binding changes and move receive socket configuration off the audio thread.
- Leave queued control packets in the kernel until the firmware mailbox has room.
- Bracket playout clock and queue-depth sampling to reject preemption-induced timing errors.
- Retain protocol assertions while separating host cleanup and per-input observation windows.
- Dump the queried CPSW port and check port 2 on PB2, avoiding inactive port 1 defaults.
- Restore the Q8 port TX priority map after port open, carrier return and mqprio teardown.
- Check the register lifecycle on the host and after each board qualification event.

## 3.96.1

Fixed local USB entity visibility without an Ethernet link and suppressed duplicate relay copies.

Retains the build-time compiled-device-tree EEE policy check and corrected first-boot checker introduced in 3.96.0.

Adds relay duplicate coverage and board tests for no-link USB discovery, link flaps, reconnects under load, rapid toggles and concurrent streams.

The board test harness also grades registration timing from captured wire events.

Public payloads retain generic first-boot identity and persistent SSH provisioning.

## 3.96.0

Initial versioned Bosphorus bridge release for PocketBeagle 2 with Ethernet Cap, combining USB audio and AVDECC control with Milan Ethernet.

Includes eight traffic queues, ordered control traffic, disabled PAUSE and EEE, talker recovery, asynchronous saved-state updates, and compiled device-tree policy checks.

Board identity and SSH host keys are created at first boot and retained on the persistent partition. Public images contain no provisioned keys.

USB host discovery requires an active Ethernet link. A fix is pending.

The maintainers selected MAJOR 3 and MINOR 96 for this release. Subsequent build changes increment PATCH.
