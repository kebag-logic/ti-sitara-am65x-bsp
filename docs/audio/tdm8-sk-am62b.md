# TDM8 → USB Audio Class 2.0 gadget on the TI SK-AM62B-P1

Historical guide: versions, deployment state, and validation claims below describe the original setup. Recheck them against your checkout and hardware before use.

Run repository commands from the repository root. Replace uppercase connection placeholders with your own configuration; recorded observations are not new validation.

This extends the [MYIR TDM8/UAC2 function](tdm8-uac2.md) to TI SK-AM62B-P1.

The Kebag-Logic AVB FPGA's TDM8 link feeds a USB Audio Class 2.0 device on the AM62x USB-C port.

The host sees one multichannel UAC2 interface, allowing validation of the FPGA render/capture lanes.

```
  FPGA  ──8 slots──▶ McASP AXR rx ──▶ hw:TDM8 capture  ──alsaloop──▶ gadget playback ──USB IN ──▶ host
  FPGA  ◀─8 slots─── McASP AXR tx ◀── hw:TDM8 playback ◀─alsaloop─── gadget capture  ◀─USB OUT─── host
        ◀─BCLK 12.288 MHz ── FSYNC 48 kHz ──  (FPGA is bit-clock and frame master)
```

Everything above the device tree — the codec shim, the kernel fragment, the gadget builder, the `alsaloop` bridge, `/etc/tdm8/tdm8.env` — is shared with the MYIR board.

Read [MYIR TDM8 and UAC2](tdm8-uac2.md) first: this file only documents what is different, and §2, §7 and §10 there apply verbatim.

---

## 1. The connector problem on this board, and the two answers

On the MYIR MYD-YM62X, McASP1's four TDM wires come out on the J11 GPMC header
and nothing else wants them. The SK-AM62B-P1 is not so kind.

### McASP1 — the right McASP, the wrong connector

TI's own `main_mcasp1_pins_default` in `k3-am62x-sk-common.dtsi` muxes **exactly
the four pads the MYIR TDM8 link uses, in the same directions**:

| Signal | Pad | Mux | Ball | SoC dir |
|---|---|---|---|---|
| `MCASP1_ACLKX` — BCLK | `0x0090` | 2 | M24 | **in** |
| `MCASP1_AFSX` — FSYNC | `0x0098` | 2 | U23 | **in** |
| `MCASP1_AXR0` — SoC→FPGA | `0x008c` | 2 | L25 | **out** |
| `MCASP1_AXR2` — FPGA→SoC | `0x0084` | 2 | L23 | **in** |

so the device-tree delta is a near-copy of the MYIR one. But on the SK those four nets are the **on-board audio bus**.

A FET switch and buffer route them to three destinations:

- TLV320AIC3106 codec, serving the 3.5 mm TRRS jack.
- SII9022 HDMI bridge's I²S input.
- M.2 E-key connector's BT PCM pins.

Mainline names the three control lines on the TCA6424 expander (`exp1`, `0x22` on `main_i2c1`):

```
line 18  MCASP1_FET_EN
line 19  MCASP1_BUF_BT_EN
line 20  MCASP1_FET_SEL
```

Of the four, only **`MCASP1_AXR2` reaches J3 (pin 15)** and `MCASP1_AXR1` reaches J3-31.

`ACLKX`, `AFSX`, and `AXR0` reach no header.

Connect the FPGA at the M.2 E-key BT PCM pins, behind `MCASP1_BUF_BT_EN`, or directly at the buffer.

### McASP0 — the right connector, one pin short

The 40-pin user expansion header **J3** (RPi-compatible; `SPRUJ40` Table 2-25)
carries most of McASP0:

| J3 pin | Net name | Ball | Pad | McASP0 function (mux 0) |
|---|---|---|---|---|
| 11 | `EXP_SPI2_CS1` | B20 | `0x01a4` | `MCASP0_ACLKX` |
| 12 | `EXP_SPI2_CS0` | E19 | `0x01ac` | `MCASP0_AFSR` |
| 33 | `EXP_EHRPWM1_B` | E18 | `0x01a0` | `MCASP0_AXR0` |
| 35 | — | A19 | `0x0198` | `MCASP0_AXR2` |
| 36 | `EXP_EHRPWM1_A` | B18 | `0x019c` | `MCASP0_AXR1` |
| 38 | — | B19 | `0x0194` | `MCASP0_AXR3` |
| 39 | — | A20 | `0x01b0` | `MCASP0_ACLKR` |

**`MCASP0_AFSX` (pad `0x01a8`, ball D20) is not on J3.** That single omission is
what splits this board in two, because of how the McASP is wired internally:

* the **transmit** section is clocked by `ACLKX` + `AFSX` — always, in both
  synchronous and `ti,async-mode`;
* the **receive** section uses `ACLKX`/`AFSX` when `ASYNC = 0`, or `ACLKR`/`AFSR`
  when `ASYNC = 1`.

There is no register path that feeds the transmit section from `ACLKR`/`AFSR` (see `davinci_mcasp_hw_params()` → `mcasp_common_hw_param()` in `sound/soc/ti/davinci-mcasp.c`).

So on J3 the FPGA can drive a receive frame and nothing else: **capture only**, whichever side is master.

### So: two device trees, pick one at the boot menu

| | `k3-am625-sk-tdm8.dtb` | `k3-am625-sk-tdm8-j3.dtb` |
|---|---|---|
| McASP | **McASP1** | **McASP0** |
| Directions | 8 in **and** 8 out | 8 in only |
| `TDM8_DIRECTION` | `duplex` | `capture` |
| UAC2 interface | 8-in / 8-out | 8-in / 0-out |
| Where the cable goes | M.2 E-key BT PCM pins / the audio buffer | J3, a plain ribbon |
| On-board `AM62x-SKEVM` card | disabled (McASP1 is ours) | still there |
| Gotcha | the TCA6424 FET lines have to isolate the codec | J3-39/J3-12 are the TIFS trace UART |

`build-tdm8-uac2-sk.sh stage` puts both on the card plus `notdm8` (the same
kernel on the stock SK device tree), with `tdm8` as the default and
`prompt 1 / timeout 30`, so the serial console always has a way out.

### Wiring — McASP1 variant (8×8)

Four wires plus ground, same contract as the MYIR link:

| Wire | SoC signal | FPGA side | Direction |
|------|------------|-----------|-----------|
| 1 | `MCASP1_ACLKX` | bit clock out, 12.288 MHz | FPGA → SoC |
| 2 | `MCASP1_AFSX` | frame sync out, 48 kHz | FPGA → SoC |
| 3 | `MCASP1_AXR2` | serial data out, 8 slots | FPGA → SoC |
| 4 | `MCASP1_AXR0` | serial data in, 8 slots | SoC → FPGA |
| 5,6 | `GND` | ground | — |

#### Pin-to-pin: full duplex, SK-AM62B-P1 to AX7101 J11

There is NO clean J3-to-J11 ribbon for full duplex.

Only `MCASP1_AXR2` reaches the 40-pin header, at J3-15.

Tap `ACLKX`, `AFSX`, and `AXR0` at the M.2 E-key BT PCM pins behind `MCASP1_BUF_BT_EN`, or at the on-board audio buffer.

| Function | AX7101 J11 pin (ball) | Direction | SoC signal (ball) | SK access point |
|---|---|---|---|---|
| Data out, 8 slots (render) | **5** (A20) | FPGA -> SoC | `MCASP1_AXR2` (L23) | **J3-15** (on the header) |
| BCLK 12.288 MHz | **6** (B20) | FPGA -> SoC | `MCASP1_ACLKX` (M24) | M.2 E-key / buffer (no header) |
| FSYNC 48 kHz | **8** (F19) | FPGA -> SoC | `MCASP1_AFSX` (U23) | M.2 E-key / buffer (no header) |
| Data in, 8 slots (capture) | **7** (F20) | SoC -> FPGA | `MCASP1_AXR0` (L25) | M.2 E-key / buffer (no header) |
| GND | **1**, **37**/**38** | shared | `GND` | J3 ground (for AXR2) + M.2/buffer ground |

Before connecting, isolate the TLV320AIC3106 codec, SII9022 HDMI, and M.2 BT loads using TCA6424 lines `MCASP1_FET_EN`, `MCASP1_BUF_BT_EN`, and `MCASP1_FET_SEL`.

Determine polarity experimentally, then configure GPIO hogs in the DTS. Otherwise the FPGA and codec can drive against each other.

Same 3.3 V, same 22-33 ohm series resistor in BCLK, same <= 15 cm ribbon rule.

Exact M.2 E-key and buffer pins for ACLKX, AFSX, and AXR0 require the SK-AM62B-P1 schematic (TI SPRUJ40/EVM schematic), unavailable during the original work.

Until verified, use the header-only McASP0/J3 capture path: one plain ribbon, eight inputs.

Full duplex requires the schematic or scoped buffer nets to finish the three off-header wires safely.

### Wiring - split full duplex (capture AND render), the recommended 8x8

The SPLIT tree `k3-am625-sk-tdm8-split.dtb` provides capture and render. One McASP transmits, the other receives; the FPGA's BCLK and FSYNC each fan out to both.

McASP1 transmits (feeds the FPGA capture), McASP0 receives in async mode (captures the FPGA render).

This is better than the single-McASP McASP1 tree because only the transmit CLOCK pair has to leave the header; every data wire is on J3.

Two off-header wires instead of three, and no bus-isolation FET juggling.

| Function | AX7101 J11 pin (ball) | Direction | SK signal (ball, pad) | SK access point |
|---|---|---|---|---|
| BCLK 12.288 MHz | **6** (B20) | FPGA -> SoC | MCASP0_ACLKR (A20, 0x1b0) **and** MCASP1_ACLKX (H25, 0x024) | **J3-39** and **OSPI0_D6 (solder)** |
| FSYNC 48 kHz | **8** (F19) | FPGA -> SoC | MCASP0_AFSR (E19, 0x1ac) **and** MCASP1_AFSX (J22, 0x028) | **J3-12** and **OSPI0_D7 (solder)** |
| Data out, render (8 slots) | **5** (A20) | FPGA -> SoC | MCASP0_AXR0 (E18, 0x1a0), SoC RX | **J3-33** |
| Data in, capture (8 slots) | **7** (F20) | SoC -> FPGA | MCASP1_AXR1 (L24, 0x088), SoC TX | **J3-31** |
| GND | **1**, **37**/**38** | shared | GND | J3-25/34 (and a ground beside the OSPI solder pads) |

BCLK and FSYNC each drive two 3.3 V CMOS loads. Place the 22–33 ohm series resistor at the FPGA before the split; keep both stubs short.

BCLK from J11.6 goes to J3-39 and to the OSPI0_D6 pad; FSYNC from J11.8 goes to J3-12 and to the OSPI0_D7 pad.

Only those two clock wires (OSPI0_D6/D7, balls H25/J22) are off-header solder points; the two data wires and both grounds are on J3.

While booted, this tree relinquishes:

- OSPI NOR flash (`&ospi0`): D6/D7 carry the transmit clock.
- MAIN_UART1: J3-39/J3-12 carry TIFS trace UART; scope J3-39 first.
- EHRPWM1 on J3-33.
- The on-board 3.5 mm codec (`&codec_audio`), because McASP1 is reassigned.

It registers TWO ALSA cards, TDM8TX and TDM8RX.

To run it: build with `BOARD=TARGET ./build-tdm8-uac2-sk.sh all`, select the `tdm8-split` label at the boot menu (or set `TDM8_DEFAULT_LABEL=tdm8-split`), and in `/etc/tdm8/tdm8.env` set `TDM8_DIRECTION=duplex` and uncomment `TDM8_CARD_ID_TX=TDM8TX` and `TDM8_CARD_ID_RX=TDM8RX`.

The bridge then pumps the host's USB-OUT into TDM8TX (McASP1 -> FPGA capture) and TDM8RX (McASP0 <- FPGA render) into the host's USB-IN, an 8-in / 8-out UAC2 device on the USB-C port.

McASP transmit always uses its own ACLKX/AFSX.

No transmit frame sync reaches this board's expansion headers: MCASP0_AFSX is on D20, MCASP1_AFSX on J22.

Splitting does not change that constraint. TRANSMIT uses McASP1, whose AXR1 data pin is J3-31.

RECEIVE uses asynchronous McASP0 on J3 ACLKR/AFSR, confining off-header wiring to the transmit-clock pair.

Before connecting, take the on-board loads off the bus, or the codec and the FPGA will drive into each other.

The expander lines are named, so find them rather than counting:

```sh
gpiofind MCASP1_FET_EN MCASP1_BUF_BT_EN MCASP1_FET_SEL
# e.g. gpiochip2 18 / gpiochip2 19 / gpiochip2 20

# read the as-booted state first, then try the other one and re-check with a scope
gpioget $(gpiofind MCASP1_FET_EN)
gpioset $(gpiofind MCASP1_FET_EN)=0
```

The device tree does not specify these three polarities; this BSP does not guess them.

After proving working levels, uncomment the `gpio-hog` block in `res/tdm8-sk/k3-am625-sk-tdm8.dts` with those levels to preserve them across reboot.

### Wiring — McASP0 / J3 variant (8 in)

| Wire | J3 pin | SoC signal | FPGA side |
|------|--------|------------|-----------|
| 1 | **39** | `MCASP0_ACLKR` | bit clock out, 12.288 MHz |
| 2 | **12** | `MCASP0_AFSR` | frame sync out, 48 kHz |
| 3 | **33** | `MCASP0_AXR0` | serial data out, 8 slots |
| 4 | 6, 9, 14, 20, 25, 30, 34 | `GND` | ground |

#### Pin-to-pin: SK-AM62B-P1 J3 to AX7101 J11

The FPGA TDM wires come out on the AX7101's 40-pin "FPGA 40 PIN External IO"
header **J11** (`sw/litex/platforms/alinx_ax7101.py`, the `tdm` resource). For
the capture-only J3 path connect exactly these, ground included:

| Function | AX7101 J11 pin (ball) | Direction | SK-AM62B J3 pin (signal) |
|---|---|---|---|
| BCLK 12.288 MHz | **6** (B20) | FPGA -> SoC | **39** (`MCASP0_ACLKR`) |
| FSYNC 48 kHz | **8** (F19) | FPGA -> SoC | **12** (`MCASP0_AFSR`) |
| Data, 8 slots (render) | **5** (A20) | FPGA -> SoC | **33** (`MCASP0_AXR0`) |
| GND | **1** | shared | **34** (or 6/9/14/20/25/30) |
| GND | **37** (or 38) | shared | **25** (or another J3 ground) |

Five conductors, three signals and two grounds. Rules:

- **No power rail between the boards.** AX7101 J11.2 is +5 V and J11.39/J11.40 are +3.3 V; SK J3-1/17 are `VCC3V3_EXP` and J3-2/4 are `VCC5V0_EXP`.

  Leave all of them unconnected; the SK powers from its own USB-C.
- Both ends are 3.3 V I/O (AX7101 banks 15/16 at 3.3 V; the SK J3 bank is 3.3 V),
  so no level shifter.
- Put a 22-33 ohm series resistor in the BCLK wire (J11.6 -> J3-39), and scope
  J3-39 for TIFS trace-UART traffic before plugging in.
- Ribbon <= 15 cm; pair each signal with an adjacent ground at both ends.
- Continuity-check that AX7101 J11 pins 1, 37 and 38 are ground (the vendor
  schematic draws them with a ground symbol but does not number the rail).

The FPGA's capture-in pin (`din`, J11.7, ball F20, SoC -> FPGA) and `mclk`
(J11.3) are **not used** on the J3 capture-only path; they belong to the McASP1
duplex variant above.

Two on-board owners are released by `k3-am625-sk-tdm8-j3.dts`:

* **`&epwm1` → disabled.** `EHRPWM1_B` is the same pad as `MCASP0_AXR0`.
* **`&main_uart1` → disabled.** J3-39 and J3-12 are `UART1_TXD`/`UART1_RXD`, and mainline marks that node `status = "reserved"` with the comment *"Main UART1 is used by TIFS firmware"*.

  Disabling the node prevents Linux from claiming the pads, but cannot stop TIFS firmware.

  If that firmware emits trace, it continues driving J3-39 against the FPGA's BCLK.

  Scope J3-39 for UART traffic before you plug the cable in, and put a 22–33 Ω series resistor in the BCLK wire either way.

J3 uses a 3.3 V bank.

- The expander switches `VCC3V3_EXP` (J3-1/17) through `EXP_PS_3V3_En`, and `VCC5V0_EXP` (J3-2/4) through `EXP_PS_5V0_En`.
- Leave J3-27/28 alone: `I2C0` serves the HAT ID EEPROM there.

Keep the ribbon ≤ 15 cm and use the ground pins next to the signals, not only the ends.

### USB side

The gadget binds **usb0** (`31000000.usb`), the DRD behind the **USB-C port**, which on this board is also the power inlet.

Both TDM8 device trees set `dr_mode = "peripheral"` so the gadget binds deterministically; PD is negotiated by the TPS6598x independently, so the board still powers up normally.

Drop that override to go back to mainline's role switching.

There is no USB3 PHY: the gadget runs USB 2.0 high-speed, and 8 ch × 4 B × 48 kHz = 192 B per 125 µs microframe against 1024 B available.

Sources for the pin tables: `SPRUJ40` *EVM User's Guide: SK-AM62, SK-AM62B,
SK-AM62B-P1* Table 2-25, cross-checked against the `P11/P26/P33/P36 of J3`
comments and `main_mcasp1_pins_default` in mainline `k3-am62x-sk-common.dtsi`,
and against `doc/board/ti/am62x_sk.rst` in U-Boot.

---

## 2. Clock and framing contract

Identical to the MYIR link — see [MYIR TDM8 and UAC2, section 2](tdm8-uac2.md#2-the-clock-and-framing-contract-with-the-fpga).

The FPGA owns the oscillator and supplies bit clock and frame sync:

- BCLK = 48 000 × 8 × 32 = 12.288 MHz; FSYNC = 48 kHz.
- Framing: `dsp_a`, eight 32-bit slots, 24 valid bits left-justified (`S32_LE`).

`TDM8_RATE` only tells software what to expect; nothing on the AM62x side can force a rate onto a link it does not clock.

The McASP1 tree runs **synchronous** (no `ti,async-mode`) because `MCASP1_ACLKR`
/`AFSR` are not wired. The J3 tree runs **asynchronous**, which is the whole
reason it can receive at all.

---

## 3. What this adds to the BSP

| File | Role |
|---|---|
| `res/tdm8-sk/k3-am625-sk-tdm8.dts` | McASP1 8×8 device tree. `#include`s mainline `k3-am625-sk.dts`. |
| `res/tdm8-sk/k3-am625-sk-tdm8-j3.dts` | McASP0-on-J3 capture-only device tree. |
| `res/tdm8-sk/apply-tdm8-sk-dts.sh` | Idempotently copies both into `linux/arch/arm64/boot/dts/ti/` and registers them in that `Makefile`. |
| `res/kl-sk-am62b.config` | Kernel fragment: the SK delta on top of `arm64 defconfig` + `res/kl-tdm8-uac2.config`. Pins `CONFIG_LOCALVERSION="-tdm8-sk"`. |
| `build-tdm8-uac2-sk.sh` | `fetch → shim → dts → config → dtb → build → {deploy \| stage}`. |
| `br2-external/board/common/rootfs-overlay/` | The board-independent half of the rootfs overlay, **moved out of `board/myir-am62x/`**: `usr/sbin/tdm8-uac2.sh`, `etc/init.d/S99usb_gadgets`, `root/setup_gadgets.sh`, `root/remove_usb.sh`. Both boards' defconfigs now list two overlay dirs. |
| `br2-external/board/ti-sk-am62b/` | SK `post-build.sh` (default `KL_MODDIR=.kstage-tdm8-sk/lib/modules`) plus this board's `etc/tdm8/tdm8.env`, `etc/network/interfaces` and `root/.ssh/authorized_keys`. |
| `br2-external/configs/ti_sk_am62b_avb_defconfig` | Buildroot config. Mirrors the MYIR one minus RAUC/`libubootenv` (no A/B layout on this board yet) plus `libgpiod` for the `MCASP1_FET_*` lines. |
| `build.sh` | New `SK` target: `am62x_evm_{r5,a53}_defconfig` → `u-boot-official/out_sk/`. |
| `build-spare-sd.sh` | Gained `BOOTSRC` / `UBOUT` / `R5_NAME` / `R5` / `TISPL` / `UB` overrides. MYIR defaults unchanged. |

Shared with the MYIR board: `res/tdm8/kl-tdm8-dummy.c`,
`res/tdm8/apply-tdm8-kernel.sh`, `res/tdm8/patches/`, `res/kl-tdm8-uac2.config`.

### The BCDMA cyclic-RX kernel patch

`res/tdm8/patches/0001-dmaengine-ti-k3-udma-count-bcdma-cyclic-rx-static-tr-z-in-bursts.patch` is a fix in `drivers/dma/ti/k3-udma.c`, and it applies to this board for the same reason it applies to the other two: the SoC, not the wiring.

Without it an 8-channel capture dies after exactly one period with `read error: Input/output error`, whatever the period size.

On a BCDMA `DEV_TO_MEM` cyclic channel the upstream driver programs the PDMA static TR Z (`BSTCNT`) in elements, but the PDMA counts it in bursts of `elcnt` elements.

The two agree only while `elcnt` is 1.

These boards set `rx-num-evt = <32>`, requesting 32-word McASP bursts.

The PDMA closes a packet every 32 periods, but every period's last TR carries EOP. The cyclic TR descriptor therefore retires after the first period.

The patch computes Z per period in bursts, matching the packet-mode branch. It retains EOP on every RX period, allowing BCDMA RX teardown to finish.

The first version of this fix (kernel build `#5`, 2026-09-17) took EOP off RX instead.

Capture ran, but every capture stop then timed out in `udma_synchronize()` (`chan<N> teardown timeout!`) and fell back to the hard channel reset.

The alsaloop bridge restarts capture on every xrun, and on the PocketBeagle 2 that left CPU 0 in an interrupt livelock (RCU stall) seconds after the bridge started.

This version (build `#6`, 2026-09-28) ran the bridge for 30 minutes with one teardown completion per capture stop and no stall.

`res/tdm8/apply-tdm8-kernel.sh` stages it with the codec shim, so the `shim` phase of `build-tdm8-uac2-sk.sh` applies it and every kernel-building phase runs `shim` first.

It is not a manual step, and nothing is committed into the `linux` submodule. Proof on the board:

```sh
arecord -D hw:TDM8,0 -c8 -f S32_LE -r48000 -d3 /tmp/c.wav
ls -l /tmp/c.wav        # exit 0 and exactly 4608044 bytes
```

**No stop-time residue.** With this version a capture stop completes its teardown.

A `chan<N> teardown timeout!` at stop, or an RCU stall on CPU 0 soon after the bridge starts, means the kernel still carries the build `#5` workaround: rebuild from the current `res/tdm8/patches/` and redeploy.

[PocketBeagle 2 TDM8 and UAC2, section 3](tdm8-pb2.md#3-what-this-adds-to-the-bsp) has the full write-up.

### No device-tree injector here

The MYIR board boots a vendor blob with no source and no `__symbols__`, which is why `res/tdm8/mk-tdm8-dtb.py` exists.

Mainline carries `k3-am625-sk.dts`, so the SK trees are ordinary sources that `#include` it and are built by `dtc` in the normal way. Verify the delta at any time:

```sh
./build-tdm8-uac2-sk.sh dtb
diff <(dtc -q -I dtb -O dts res/tdm8-sk/k3-am625-sk.dtb) \
     <(dtc -q -I dtb -O dts res/tdm8-sk/k3-am625-sk-tdm8.dtb)
```

For the McASP1 tree that is: the model string, `dr_mode`, `tdm-slots 2 → 8`, `tx/rx-num-evt`, `status = "disabled"` on `codec_audio`, and the two new root nodes.

`serial-dir` and the pinmux need no change at all — TI already has `1 0 2 0` and the four pads.

### One kernel tree, two boards

`build-tdm8-uac2.sh` (MYIR) and `build-tdm8-uac2-sk.sh` (SK) share `./linux` and each rewrites `linux/.config` in its `config` step.

Run one board's `image` or `all` through to the end before starting the other's; switching boards means a full reconfigure and rebuild either way.

The two kernels do *not* collide once built — `-tdm8` vs `-tdm8-sk` keeps `/lib/modules` and the staged `Image-*.gz` apart.

---

## 4. Build and deploy to a live board

```sh
# one shot: clone v7.1, add the shim + device trees, config, build, deploy
BOARD=TARGET ./build-tdm8-uac2-sk.sh all

# or step by step
./build-tdm8-uac2-sk.sh shim     # kl-tdm8-dummy.c into linux/ + Kconfig/Makefile,
                                 # and res/tdm8/patches/*.patch into the tree
./build-tdm8-uac2-sk.sh dts      # both SK .dts into linux/ + ti/Makefile
./build-tdm8-uac2-sk.sh config   # arm64 defconfig + the two fragments
./build-tdm8-uac2-sk.sh dtb      # tdm8, tdm8-j3 and stock SK dtbs -> res/tdm8-sk/
./build-tdm8-uac2-sk.sh build    # shim again, then Image.gz + modules -> .kstage-tdm8-sk/
./build-tdm8-uac2-sk.sh deploy   # scp + a new extlinux menu, originals kept
```

Env: `KVER` (default `v7.1`), `BOARD` (set your SSH alias explicitly), `JOBS`,
`CROSS_COMPILE` (default `aarch64-linux-gnu-`).

`config` pulls `/proc/config.gz` from `$BOARD` if it answers and otherwise starts from plain `arm64 defconfig`, which already carries the whole K3 base.

It then asserts that `SND_SOC_KL_TDM8_DUMMY`, `SND_SIMPLE_CARD`, `SND_SOC_DAVINCI_MCASP`, `USB_F_UAC2`, `USB_CONFIGFS` and `USB_DWC3_AM62` survived `olddefconfig`, and separately that `MMC_SDHCI_AM654`, `GPIO_PCA953X` and `REGULATOR_GPIO` are `=y` — the microSD's `vmmc` regulator hangs off the TCA6424 expander, so as modules the board cannot reach its own rootfs.

`deploy` writes a **new** `extlinux.conf` with `tdm8`, `tdm8-j3` and `notdm8` and
keeps the original as `extlinux.conf.orig`.

This path leaves the rootfs alone. For `alsaloop`, `amixer`, `libsamplerate` and
`gpioset`, build the rootfs as in §5.

---

## 5. Build it into the image

Same ordering rules as [MYIR TDM8 and UAC2, section 5](tdm8-uac2.md#5-build-it-into-the-image) — the numbered steps there apply,
with these substitutions:

| MYIR | SK-AM62B-P1 |
|---|---|
| `./build.sh MYIR` | `./build.sh SK` |
| `./build-tdm8-uac2.sh image` | `./build-tdm8-uac2-sk.sh image` |
| `.kstage-tdm8/lib/modules` | `.kstage-tdm8-sk/lib/modules` |
| `res/spare-sd/boot` | `res/spare-sd-sk/boot` |
| `myir_am62x_avb_defconfig` | `ti_sk_am62b_avb_defconfig` |
| `tiboot3-am62x-gp-myc-am62x.bin` | `tiboot3-am62x-hs-fs-evm.bin` |
| kernel release `7.1.0-tdm8` | `7.1.0-tdm8-sk` |

### The commands, in order

From the BSP root. The numbers are the steps below.

[MYIR TDM8 and UAC2, section 5](tdm8-uac2.md#5-build-it-into-the-image) has the same list for the MYIR board, and [PocketBeagle 2 TDM8 and UAC2](tdm8-pb2.md) for the PocketBeagle 2.

```sh
# 0. host prerequisites - docs/build/prerequisites.md, and ./fetch.sh once for the sources
./build.sh SK                                # 1. bootloaders -> u-boot-official/out_sk
./build-tdm8-uac2-sk.sh image                # 2. kernel + patches + shim + DTBs + modules
sed -i 's/^TDM8_ENABLE=no/TDM8_ENABLE=yes/' \
  br2-external/board/ti-sk-am62b/rootfs-overlay/etc/tdm8/tdm8.env  # 3. start at boot
# 4. rootfs - MUST follow 2 and 3
make -C ../buildroot O=$PWD/../buildroot-sk \
     BR2_EXTERNAL=$PWD/br2-external ti_sk_am62b_avb_defconfig
make -C ../buildroot O=$PWD/../buildroot-sk
BOOTSRC=res/spare-sd-sk/boot UBOUT=u-boot-official/out_sk \
R5_NAME=tiboot3-am62x-hs-fs-evm.bin KIMG_NAME=Image-7.1.0-tdm8-sk.gz \
ROOTTAR=../buildroot-sk/images/rootfs.tar.gz \
  ./build-spare-sd.sh res/spare-sd-sk/sk-am62b-tdm8.img            # 5. the card image
sudo dd if=res/spare-sd-sk/sk-am62b-tdm8.img of=/dev/sdX \
     bs=4M conv=fsync status=progress                              # 6. flash
```

Step 2 is where the codec shim **and** `res/tdm8/patches/*.patch` reach the
kernel tree; there is no separate patch step. On the board afterwards:

```sh
arecord -D hw:TDM8,0 -c8 -f S32_LE -r48000 -d3 /tmp/c.wav
ls -l /tmp/c.wav        # exit 0 and exactly 4608044 bytes
```

### Step 0 — host prerequisites

See [Host prerequisites and source trees](../build/prerequisites.md). For this pipeline: an `aarch64-linux-gnu-` toolchain for
the A53 side, `arm-none-linux-gnueabihf-` for the R5 SPL and OP-TEE, `bc`, `dtc`,
`python3`, and — for step 5 — `sudo`, a loadable `loop` module, `mtools`,
`e2fsprogs` and `util-linux`.

```sh
which aarch64-linux-gnu-gcc arm-none-linux-gnueabihf-gcc dtc bc python3 mformat mkfs.ext4
grep -qw loop /proc/devices && echo "step 5 will work"
```

### Step 1 — bootloaders

```sh
./build.sh SK
```

Produces `u-boot-official/out_sk/r5/tiboot3-am62x-{gp,hs-fs,hs}-evm.bin`,
`out_sk/a53/tispl.bin` and `out_sk/a53/u-boot.img`.

#### Which `tiboot3` — this matters, and it is board-specific

The three are different *containers*, not one image with three signatures
(`arch/arm/dts/k3-am625-sk-binman.dtsi`):

| variant | SPL content | TIFS firmware blob | keyfile |
|---|---|---|---|
| `gp` | `u_boot_spl_unsigned` | `ti-fs-firmware-am62x-gp.bin`, plain | `ti-degenerate-key.pem` |
| `hs-fs` | `u_boot_spl_fs` | `…-hs-fs-enc.bin`, **encrypted**, + `-hs-fs-cert.bin` | `custMpk.pem` |
| `hs` | `u_boot_spl` | `…-hs-enc.bin`, **encrypted**, + `-hs-cert.bin` | `custMpk.pem` |

A GP device's ROM ignores the certificate but needs the GP TIFS build; an HS-FS device's ROM authenticates the certificate and needs the HS-FS TIFS.

Neither boots the other's image. The ROM rejects the wrong variant before UART output, so a wrong `tiboot3.bin` looks like a dead board.

**Use the `hs-fs` image**: SK-AM62B-P1 ships HS-FS silicon, and binman symlinks `tiboot3.bin` to exactly that one.

A symlink alone proves nothing: the MYIR board links `tiboot3.bin` to HS-FS despite being GP.

See [Silicon security variants and bootloader selection](../boards/silicon.md). For MYIR, `build-spare-sd.sh` therefore defaults to `tiboot3-am62x-gp-myc-am62x.bin`.

Confirm on your own board from the U-Boot banner — `print_cpuinfo()` in
`arch/arm/mach-k3/common.c` prints the device type after the family and
revision:

```
SoC:   AM62X SR1.0 HS-FS        <- or GP, or HS-SE
```

Linux's `k3-socinfo.c` does not expose this in sysfs, so U-Boot is the place to look.

If your board says **GP**, nothing needs rebuilding — `build.sh SK` made all three variants and `build-spare-sd.sh` just copies `$R5` to `::tiboot3.bin`, so swap that one file on the finished card:

```sh
mcopy -o -i res/spare-sd-sk/sk-am62b-tdm8.img@@1048576 \
  u-boot-official/out_sk/r5/tiboot3-am62x-gp-evm.bin ::tiboot3.bin
```

or pass `R5_NAME=tiboot3-am62x-gp-evm.bin` to step 5 and rebuild the image.

### Step 2 — kernel, device trees, modules

```sh
./build-tdm8-uac2-sk.sh image
```

`image` is `fetch → shim → dts → config → dtb → build → stage`; it touches no
board. Outputs: `linux/arch/arm64/boot/Image.gz`, `res/tdm8-sk/*.dtb`,
`.kstage-tdm8-sk/lib/modules/7.1.0-tdm8-sk/`, and a staged
`res/spare-sd-sk/boot/` with all three extlinux labels.

### Step 3 — which variant starts at boot

`br2-external/board/ti-sk-am62b/rootfs-overlay/etc/tdm8/tdm8.env` ships
`TDM8_ENABLE=yes` and `TDM8_DIRECTION=capture`. Set the direction to match the
boot label **before** step 4:

- the default `tdm8` (McASP1) label is duplex, so set `TDM8_DIRECTION=duplex`;
- the `tdm8-j3` label is capture only, so keep `TDM8_DIRECTION=capture`; the gadget then advertises 8-in / 0-out.

> **Stale-content flag:** earlier revisions of this guide said the file ships `duplex`. The tracked file ships `capture`,
> while `build-tdm8-uac2-sk.sh` selects the duplex `tdm8` label by default.
>
> This guide does not say which of the two is intended.

### Step 4 — rootfs

One Buildroot checkout, two boards: `.config` and `output/` are per build
directory, so building the SK in `../buildroot` itself overwrites the MYIR ones.
Give the SK its own output directory instead:

```sh
make -C ../buildroot O=$PWD/../buildroot-sk \
     BR2_EXTERNAL=$PWD/br2-external ti_sk_am62b_avb_defconfig
make -C ../buildroot O=$PWD/../buildroot-sk
```

Images then land in `../buildroot-sk/images/` — note that is `<O>/images/`, not
`<O>/output/images/`, which is what step 5's `ROOTTAR` has to point at.

In-tree works too if you do not care about the MYIR `.config`:

```sh
cd ../buildroot
make BR2_EXTERNAL=$(pwd)/../ti-sitara-am65x-bsp/br2-external ti_sk_am62b_avb_defconfig
make
cd ../ti-sitara-am65x-bsp
```

Re-run defconfig even on an existing tree. Both boards' defconfigs now list two overlay directories; an older `.config` silently misses `tdm8-uac2.sh`.

```sh
tar tzf ../buildroot-sk/images/rootfs.tar.gz |
  grep -cE 'lib/modules/7\.1\.0-tdm8-sk/.*(kl-tdm8-dummy|davinci-mcasp|simple-card)|usr/sbin/tdm8-uac2\.sh|etc/tdm8/tdm8\.env|usr/bin/alsaloop'
# expect 6 or more
```

### Step 5 — the microSD image

```sh
BOOTSRC=res/spare-sd-sk/boot \
UBOUT=u-boot-official/out_sk \
R5_NAME=tiboot3-am62x-hs-fs-evm.bin \
KIMG_NAME=Image-7.1.0-tdm8-sk.gz \
ROOTTAR=../buildroot-sk/images/rootfs.tar.gz \
  ./build-spare-sd.sh res/spare-sd-sk/sk-am62b-tdm8.img
```

`ROOTTAR` is not optional — without it the script falls back to the MYIR board snapshot. Use `../buildroot/output/images/rootfs.tar.gz` if you built in-tree.

`KIMG_NAME` is only the presence check; the whole staged `res/spare-sd-sk/boot/` tree is copied, so the card boots `tdm8` by default with `tdm8-j3` and `notdm8` on the serial console.

The card comes out as MBR p1 = FAT32 (`tiboot3.bin`, `tispl.bin`, `u-boot.img`,
`Image-*.gz`, `ti/*.dtb`, `extlinux/`) and p2 = ext4 rootfs. That is what the
SK's U-Boot wants: `boot_targets` starts at `mmc1`, and the extlinux bootmeth
looks for `extlinux/extlinux.conf` under both `/` and `/boot/`.

The A/B card (`build-spare-sd-ab.sh`) and the RAUC bundle are **not** ported to
this board — `res/ab/boot.cmd`, the MYIR `fw_env.config` offsets and
`etc/rauc/system.conf` are all MYIR-specific. The SK gets the single-slot image
only.

### Step 6 — verify, then flash

```sh
IMG=res/spare-sd-sk/sk-am62b-tdm8.img
mdir -i $IMG@@1048576 ::
mdir -i $IMG@@1048576 ::/ti
mtype -i $IMG@@1048576 ::/extlinux/extlinux.conf | head -5     # default tdm8

dtc -q -I dtb -O dts res/tdm8-sk/k3-am625-sk-tdm8.dtb |
  sed -n '/audio-controller@2b10000 {/,/^\t\t};/p'
# -> status = "okay"; tdm-slots = <0x08>; serial-dir = <0x01 0x00 0x02 0x00 ...>

strings linux/arch/arm64/boot/Image | grep -m1 'Linux version'   # 7.1.0-tdm8-sk
ls .kstage-tdm8-sk/lib/modules/                                  # 7.1.0-tdm8-sk

sudo dd if=$IMG of=/dev/sdX bs=4M conv=fsync status=progress
```

Set the boot-mode switches to **SD** before powering up — `SW2: 01000000`,
`SW1: 11000010`, ON = 1 (U-Boot `doc/board/ti/am62x_sk.rst`). Console is the
XDS110 USB debug port, `ttyS2`, 115200 8N1.

---

## 6. Bring-up

```sh
uname -r                                   # 7.1.0-tdm8-sk
cat /proc/device-tree/model                # ... + Kebag-Logic TDM8 ...

# start the FPGA clocking BCLK/FSYNC FIRST - McASP is the slave and will not
# advance a single frame without them
/etc/init.d/S99usb_gadgets start
/usr/sbin/tdm8-uac2.sh status
```

What "good" looks like on the **McASP1** tree:

```sh
cat /proc/asound/cards
#  0 [TDM8       ]: simple-card - TDM8
#  1 [UAC2Gadget ]: UAC2_Gadget - UAC2_Gadget

aplay   -D hw:TDM8,0 --dump-hw-params /dev/zero  2>&1 | grep -E 'CHANNELS|RATE|FORMAT'
arecord -D hw:TDM8,0 --dump-hw-params -d1 /dev/null 2>&1 | grep -E 'CHANNELS|RATE|FORMAT'
dmesg | grep -iE 'mcasp|tdm8|simple-card|uac2'
```

On the **J3** tree the stock card is still registered, so expect `0 [AM62x-SKEVM]`, `1 [TDM8]`, `2 [UAC2Gadget]` — which is why `/etc/tdm8/tdm8.env` looks cards up by **id**, not index.

`aplay -D hw:TDM8,0` is expected to fail there: that device tree has no TX serializer.

Proving the wire, and the host side, are exactly as in [MYIR TDM8 and UAC2, section 6](tdm8-uac2.md#6-bring-up):

```sh
arecord -D hw:TDM8,0 -c 8 -f S32_LE -r 48000 -d 2 /tmp/tdm8.wav
lsusb -v -d 1d6b:0104 | grep -E 'bNrChannels|bSubframeSize|tSamFreq|bmAttributes'
```

A one-slot rotation in the captured channels means `dsp_a` ↔ `dsp_b`; an all-zero
capture with healthy framing means FSYNC polarity (`simple-audio-card,frame-inversion`).

---

## 7. Tunables

The SK ships `br2-external/board/ti-sk-am62b/rootfs-overlay/etc/tdm8/tdm8.env` as `/etc/tdm8/tdm8.env`. It sets the variables of the
MYIR table ([MYIR TDM8 and UAC2, section 8](tdm8-uac2.md#8-tunables)).

It also carries `TDM8_CARD_ID_TX` and `TDM8_CARD_ID_RX` commented out, for the split tree. Its values match the MYIR file except in these rows:

| Variable | SK value | Notes |
|---|---|---|
| `TDM8_DIRECTION` | `capture` | `duplex` \| `capture` \| `playback`. `capture` = the J3 device tree: UAC2 becomes 8-in / 0-out and only the `to-host` alsaloop leg runs. The default `tdm8` label wants `duplex`; see step 3 |
| `TDM8_USB0_IP` | board-specific `/24`; see the tracked file | the SK and MYIR files ship distinct addresses, so the two boards can share a host |
| `TDM8_ECM_DEV_ADDR` | board-specific; see the tracked file | ditto, distinct from the MYIR gadget |
| `TDM8_ECM_HOST_ADDR` | board-specific; see the tracked file | ditto, distinct from the MYIR gadget |

`TDM8_ENABLE=yes` is the same as on MYIR: `S99usb_gadgets` builds the TDM8 gadget + bridge at boot.

---

## 8. Troubleshooting

Everything in [MYIR TDM8 and UAC2, section 9](tdm8-uac2.md#9-troubleshooting) applies. Board-specific additions:

| Symptom | Cause |
|---|---|
| No `TDM8` card, `AM62x-SKEVM` present | the `notdm8` label was selected, or you are on the McASP1 tree and `codec_audio` won the race — check `cat /proc/device-tree/model` and the booted `fdt` |
| `TDM8` card exists, every open blocks | FPGA not driving BCLK/FSYNC — or, on the McASP1 tree, the FET switch still has the codec on the bus. `gpioget $(gpiofind MCASP1_FET_EN)` |
| Capture is all zeros on the McASP1 tree | the FET is routing McASP1 to the codec or HDMI bridge instead of your cable |
| J3 tree: BCLK looks like UART framing | the TIFS firmware is driving J3-39 (`UART1_TXD`). Scope it; disabling `&main_uart1` only stops Linux |
| J3 tree: `aplay` fails with `Invalid argument` | expected — no TX serializer. Set `TDM8_DIRECTION=capture` |
| Host sees 8-in / 8-out on the J3 tree | `TDM8_DIRECTION` is still `duplex`; the OUT endpoint has nowhere to go |
| No `UAC2Gadget` card | `cat /sys/kernel/config/usb_gadget/g/UDC` should read `31000000.usb`. If `/sys/class/udc` is empty, the Type-C port is not in device role — check `dr_mode = "peripheral"` made it into the booted tree |
| Board does not reach its rootfs | `GPIO_PCA953X`/`REGULATOR_GPIO`/`MMC_SDHCI_AM654` must be `=y`; the microSD's `vmmc` is gated by the TCA6424 expander |
| Boots the stock TI image instead | boot-mode switches, or U-Boot found `/boot/extlinux/extlinux.conf` on another partition first |

---

## 9. Relationship to the MYIR board

The two are independent targets in one tree: separate bootloader output dirs (`out_myir` / `out_sk`), separate Buildroot defconfigs, separate kernel releases, separate staged boot dirs and images.

They share the `linux/` submodule, the codec shim, the TDM8 kernel fragment and the whole userspace bridge, so a fix to `tdm8-uac2.sh` or `kl-tdm8-dummy.c` lands on both.

Run the same FPGA image against both boards. The [validation log](../testing/tdm8-validation.md) covers MYIR; SK supplies an independent McASP receiver to distinguish FPGA faults from board faults.
