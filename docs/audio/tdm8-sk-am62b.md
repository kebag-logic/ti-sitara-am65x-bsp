# TDM8 wiring on SK-AM62B-P1 expansion options

These connections apply to the TDM8 trees. The PB2 and SK release cards boot the USB to Milan bridge.

See [configuration](../build/config-map.md), [kernel builds](../build/install-kernel.md) and [audio checks](../developer/audio-debug.md).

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

## 2. Clock and framing contract

Identical to the MYIR link — see [MYIR TDM8 and UAC2, section 2](tdm8-uac2.md#2-the-clock-and-framing-contract-with-the-fpga).

The FPGA owns the oscillator and supplies bit clock and frame sync:

- BCLK = 48 000 × 8 × 32 = 12.288 MHz; FSYNC = 48 kHz.
- Framing: `dsp_a`, eight 32-bit slots, 24 valid bits left-justified (`S32_LE`).

`TDM8_RATE` only tells software what to expect; nothing on the AM62x side can force a rate onto a link it does not clock.

The McASP1 tree runs **synchronous** (no `ti,async-mode`) because `MCASP1_ACLKR`
/`AFSR` are not wired. The J3 tree runs **asynchronous**, which is the whole
reason it can receive at all.
