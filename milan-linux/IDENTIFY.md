# USER-button Identify

The Ethernet-cap image enables `milan-ctrld -B auto`.

The worker named `milan-identify` reads only the `pb2-identify` evdev device.

It is created with an explicit CPU-0 affinity and SCHED_OTHER policy; creation fails rather than running on a different CPU.

Raising the control thread to FIFO later in `milan-bridge.sh` does not raise this worker.

No audio thread reads inputs or writes LED sysfs.

A stable press toggles the entity's CONTROL_IDENTIFY between 0 and 255.

Every activation expires after `identify_timeout_s` in `/etc/milan/entity.conf`
(default **30 seconds**, accepted range **1..4294**, loaded at daemon startup).
A press while on or a controller SET_CONTROL to 0 stops it immediately.
A controller SET_CONTROL to 255 starts or refreshes the same interval.
A repeated 255 refreshes the deadline without a redundant state-change notification.

The AECP owner uses its monotonic clock and the CONTROL descriptor's `reset_time`
in microseconds. The daemon sets this field from the configuration before opening
AECP; the generated firmware image and firmware pin remain unchanged. Expiry uses
the existing local-change path: value and descriptor become 0, the face acknowledges
it, and an unsolicited SET_CONTROL goes to every registered controller, including
the one that originally activated it. The LED worker restores the saved settings.
Busy face/transport work is retained until it can complete; there is no fabricated
controller command. Timeout also works when the button worker is disabled.
The deadline participates in controller SET rollback together with its value.

Release and key-repeat do not toggle.

Holding for more than three seconds has no additional action: the initial press still toggles once.

gpio-keys uses a 50 ms debounce; the reader also requires a stable 50 ms transition.

It requests monotonic evdev timestamps so scheduler-delayed batches retain their press/release ordering.

A key held at startup or after SYN_DROPPED is resynchronized without inventing a press.

Missing/disconnected input is retried every second and logged; controller Identify and the LED still work.

Only the existing control loop calls `aecp_identify_toggle`.

Accepted local changes update both the owner value and CONTROL descriptor, publish the face change, wait for its acknowledgement, and use the existing unsolicited SET_CONTROL fan-out to every registered controller.

A press that starts identification also sends IDENTIFY_NOTIFICATION (milan-fpga patch 0014), after that fan-out and again each second while the identification lasts, on each AVB interface.
Its form is what la_avdecc, the library Hive runs, takes as one (`CommandStateMachine::handleAecpResponse`): an AEM unsolicited response (command_type 0x0026, u = 1, SUCCESS) to the identification multicast address 91:e0:f0:01:00:01, with controller_entity_id 90:e0:f0:ff:fe:01:00:01 and the entity's own target_entity_id.
Its payload is SET_CONTROL's for the IDENTIFY control (CONTROL, its index, 255); la_avdecc reads only the target_entity_id.
la_avdecc ends an entity's identification 1.2 s after its last notification, hence the repeat.
A press that ends identification, its expiry and a controller's SET_CONTROL send none, since la_avdecc reads any notification as identifying; a controller's own identification is announced by its SET_CONTROL fan-out only.
The notification waits for transport backpressure and is sent once.
Whether Milan v1.2 5.4.5.4 makes this a "shall", and its destination, payload and the case of a press that ends identification, are clause checks for the owner (MILAN12 gap 5.4.5.4).

Busy changes remain pending, including transport backpressure.

A local press does not fabricate a controller command or a solicited response, and is not blocked by another controller's entity lock.

Controller SET_CONTROL retains its existing lock, validation, requester exclusion and no-change behavior.

Identify remains volatile, as before.

References: IEEE 1722.1-2021 7.3.4 (value units, including UNITLESS),
7.3.5.2 (CONTROL_IDENTIFY semantics: 0 off, 255 on), 7.2.22 Table 7-38
(`reset_time`, microseconds), 7.4.39 (IDENTIFY_NOTIFICATION) and 7.5.2 (unsolicited responses);
Milan v1.2 5.3.12, 5.4.5.2 and 5.4.5.4 (IDENTIFY state, unsolicited SET_CONTROL, identification notification).
The 30-second choice is product policy, not a normative Milan duration.

## Hardware sources and LED choice

The source is the [PocketBeagle 2 schematic, revision v1.0, sheets 11 and 15](https://github.com/beagleboard/pocketbeagle-2/blob/be5f0a4a84b8279968722a813887cf7cae3e22ff/pocketbeagle2_sch.pdf).

The PDF SHA-256 is `a399b293eebeb5b9e7c041f645a18ec3b945ad6952e26b2187a1c356f81ff1d2`.

SW1 grounds USER_BTN.

The Q2 stage drives BOOTMODE11 high when pressed; that signal is GPMC0_AD11, ball R21, GPIO0_26.

Pinmux is offset 0x0068, mode 7, input without an internal pull.

The kernel's `arch/arm64/boot/dts/ti/k3-am62-verdin.dtsi` independently names this pad, ball and GPIO mapping.

The input is active HIGH, despite SW1 itself grounding USER_BTN.

The separate power button SW2/PMIC is untouched.

The boot-strap power-up function remains unchanged; do not hold USER during boot for this test.

The LED is schematic **LED3, GPIO0_4, active high**, corresponding to `/leds/led-3` in the BSP kernel's `arch/arm64/boot/dts/ti/k3-am62-pocketbeagle2.dts`.

That device tree sets it off with no default trigger.

The Ethernet-cap DT assigns `/leds/led-3` the stable label `kl:identify`.
The reader accepts that LED class name or an `of_node` resolving to exactly
`/sys/firmware/devicetree/base/leds/led-3`; it never guesses an indicator suffix.
A missing LED is reported once at worker startup and LED writes are disabled until
restart. Controller state, timeout and button handling continue. A transient update
or restoration failure is retried every second, with one diagnostic per failure
streak. Trigger resolution is done before activation; trigger/settings are saved
on each activation, not at worker startup.

LED1/GPIO0_6 keeps heartbeat, LED2/GPIO0_5 keeps mmc1, and LED4/GPIO0_3 keeps its existing behavior.

No link/USB/stream/clock LED status scheme is added.

Kernel sources above were checked at the BSP Linux commit, v7.1 (`8cd9520d35a6c38db6567e97dd93b1f11f185dc6`).

`drivers/leds/trigger/ledtrig-heartbeat.c` computes the idle period as `300 + 6720/7 = 1260 ms`.

Divide by five: **252 ms**, implemented by the timer trigger with **126 ms on / 126 ms off**.

This follows the idle reference, not the heartbeat's load-dependent acceleration.

Actual edges have kernel jiffy/scheduling quantization (the checked BSP uses HZ=1000).

On activation, save the selected trigger.

On OFF or orderly SIGTERM/SIGINT shutdown, restore it, including static brightness for `none`, delay_on/off for `timer`, and invert for `heartbeat`.

Other LEDs are never written.

Restoration errors are logged and retried while running.

SIGKILL/power loss cannot execute cleanup; power-cycle boot restores the device-tree defaults.

## The identify key per board, and the SK-AM62B-P1's LD11

`milan-ctrld -b NAME` picks the identify key by its evdev device name; the key code follows from the name.

| `-b` | Key | Board |
|---|---|---|
| `pb2-identify` (default) | `KEY_PROG1` | PocketBeagle 2 USER button, gpio-keys in the Ethernet Cap tree |
| `tps65219-pwrbutton` | `KEY_POWER` | a TPS65219 PMIC's push button; no shipped board uses it |

Any other name is refused at start.

`milan-ctrld -B none` reads no key: the LED alone shows Identify, which a controller sets.

`milan-bridge.sh` passes `AVB_IDENTIFY_BUTTON` from `/etc/avb/avb.env` as `-b`, with `-B auto`.

The SK-AM62B-P1 has no identify key. Its `avb.env` sets no `AVB_IDENTIFY_BUTTON`.

On a device tree compatible with `ti,am625-sk`, `milan-bridge.sh` always starts `milan-ctrld -B none -b pb2-identify`. A value in `avb.env` or in `/data/etc/avb/local.env` does not change that.

SW5, the TPS6521904's push button, is the power button only. A short press while the bridge runs does nothing: Linux reports `KEY_POWER`, and nothing in the image acts on it.

**Holding SW5 for 7.2 to 8.8 s cuts the board's power at once** (`tPB_OFF`, SLVSGA0D, not configurable). It is an unclean hard power-off: Linux does not shut down first.

The LED is LD11, "User Test LED 2", TCA6424 line 23 (`IO_EXP_TEST_LED`, SPRUJ40F Table 2-26), labelled `kl:identify` at `/leds/led-3` as on the PocketBeagle 2.

LD1 on GPIO1_49 keeps mainline's heartbeat.

## Host checks

Use a freshly fetched firmware tree with every patch in `patches/milan-fpga` applied (0014 for IDENTIFY_NOTIFICATION);
Buildroot's milan-fpga-src package and tools/fetch-milan-fpga.sh apply them.
The pin itself is unchanged.

```
make MILAN_FPGA=/path/to/patched-firmware all check-identify check-identify2 check-identify-integration
```

`test_identify.c` exercises actual AECP receive/fan-out with two registered controllers, simulated Linux input events, debounce/hold/repeat, GET and controller SET, no-op SET, local lock behavior, face acknowledgement and transmit backpressure.
It checks each IDENTIFY_NOTIFICATION's every field, that it follows the SET_CONTROL fan-out, and that only a press that starts identification sends one; `test_identify_timeout.c` checks its one-second repeat, its end at a press, the expiry and a controller's SET_CONTROL 0, and its backpressure.

It weak-links only the new entry point so the same test can fail at runtime against the old owner, rather than at compile time.

The integration test runs the real daemon and worker in a private network namespace.

A test-only LD_PRELOAD library answers the evdev ioctls for a FIFO; real read/poll deliver input_event records.

LED sysfs is simulated by regular files.

It checks wire responses and exactly one notice per recipient, actual thread affinity/policy, a delayed press/release batch, controller-driven LED changes, trigger restoration and shutdown restoration.
It checks the IDENTIFY_NOTIFICATIONs on the wire: the first within 0.5 s of the press, none 1.2 s apart while it lasts, none after the press that ends it, none for a controller's identification.

It also exercises the standalone wire GET tool.

It removes its directory and datapath block when it passes and keeps them, named, when it fails.

`make check` includes both.

## Board acceptance (not covered by the host tests)

Rebuild the kernel/DTB and milan-fpga-src/milan-bridge packages; install them as a whole image and reboot into the new Ethernet-cap DTB.

Updating only userspace does not create the evdev input.

Run the entity's Identify tests again.

On the controller host facing the entity, use Python 3 and CAP_NET_RAW/root:

```
python3 identify-control.py --interface IFACE --entity-id ENTITY_HEX --mac ENTITY_MAC get
python3 identify-control.py --interface IFACE --entity-id ENTITY_HEX --mac ENTITY_MAC --seconds 60 watch
```

`get` prints only 0 or 255.

`set255` and `set0` set and read back.

`watch` registers a controller, prints unsolicited SET_CONTROL sequence/value pairs, and deregisters on exit.

Use the actual discovered identity; no fixed address belongs in the image.

Keep the observer's controller interface distinct from the controller's so their controller identities do not collide.

On the device run `validation/pb2-tsn/check-identify.sh /path/to/peer-get-wrapper`.

The executable wrapper runs the above wire GET **from the peer**, returns its exit status and prints just its value.

Its transport and addresses belong to the private test setup.

Local packet transmission on the entity interface is not a substitute for a received wire command.

The check records LED triggers and verifies worker placement. Operator prompts cover a short press and a hold exceeding three seconds.

It checks GET_CONTROL, timer settings, restoration, and controller-driven ON/OFF transitions.

Keep the watcher log and the controller screenshots: the controller highlighting and the physical LED rate require board observation.

Run alongside streaming to confirm the new housekeeping work stays off audio cores and repeat the normal compliance smoke set.

## Automatic timeout board check

After rebuilding kernel/DTB, milan-fpga-src and milan-bridge together, run:

```
validation/pb2-tsn/check-identify2.sh /path/to/peer-identify-wrapper 30
```

The executable wrapper invokes `tools/identify-control.py` on a separate peer
interface facing the entity, with `--interface`, `--entity-id`, `--mac` and optional
`--index` supplied privately, and forwards all remaining arguments unchanged.
Use an interface/controller identity distinct from Hive. Start with Identify off.
The script registers the peer, verifies the advertised interval, starts Identify,
checks LED3 timer 126/126, waits for an unsolicited OFF on the wire and GET=0,
and checks restoration of the original trigger and its settings. It also checks
other LED triggers stayed unchanged and retains evidence in a named directory.
The peer answers CONTROLLER_AVAILABLE probes while waiting. No SET0 is used to
make the timeout test pass. Keep Hive open and separately record the physical
LED3 blink and Hive turning off. The older interactive button check should be
completed within each configured interval.

`check-identify2` covers fake LED class/DT trees (including absent `of_node`,
wrong-node decoys and one-shot missing-LED logging), exact restoration,
configuration bounds, expiry, repeated SET255, SET0 cancellation, button toggling,
face/egress backpressure, rollback and clock wrap. The integration test exercises
these paths through the running daemon and validates the peer timeout helper.
