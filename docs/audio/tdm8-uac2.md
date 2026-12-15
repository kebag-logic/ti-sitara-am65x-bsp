# TDM8 wiring on MYIR MYD-AM62x

These connections apply to the TDM8 trees. The PB2 and SK release cards boot the USB to Milan bridge.

See [configuration](../build/config-map.md), [kernel builds](../build/install-kernel.md) and [audio checks](../developer/audio-debug.md).

## 1. Which I/O to use — **McASP1 on the J11 expansion header**

J11 is the 2×15 "8 bit GPMC" header on the MYD-YM62X baseboard (Foxconn `13201215CNG4M80T01`, 2.54 mm pitch — mates with any 30-way IDC socket).

Every GPMC0 *control* pin on it doubles as a **MCASP1** signal at **pad mux mode 2**, which is exactly the four-wire TDM8 link plus power and ground on one connector.

### J11 as wired on the baseboard

```
                J11 — 2x15, 2.54 mm, Foxconn 13201215CNG4M80T01
         (numbering per the schematic symbol: odd left, even right;
          confirm which end is pin 1 on the board silkscreen before plugging in)

   TDM8 use              net                pin       pin  net
   --------------------  -----------------  ---     ---   --------------------
   3V3 rail              VDD_3V3              1 [o|o]  2   VDD_5V
 * GND                   GND                  3 [o|o]  4   GND
   spare: AXR3           GPMC0_CLK            5 [o|o]  6   GPMC0_AD0/BOOTMODE00
                         GPMC0_CSn0           7 [o|o]  8   GPMC0_AD1/BOOTMODE01
 * AXR0   SoC  -> FPGA   GPMC0_WEn            9 [o|o] 10   GPMC0_AD2/BOOTMODE02
   spare: AXR1           GPMC0_OEn_REn       11 [o|o] 12   GPMC0_AD3/BOOTMODE03
 * GND                   GND                 13 [o|o] 14   GND
 * AFSX   FPGA -> SoC    GPMC0_WAIT0         15 [o|o] 16   GPMC0_AD4/BOOTMODE04
 * AXR2   FPGA -> SoC    GPMC0_ADVn_ALE      17 [o|o] 18   GPMC0_AD5/BOOTMODE05
                         GPMC0_DIR           19 [o|o] 20   GPMC0_AD6/BOOTMODE06
 * ACLKX  FPGA -> SoC    GPMC0_BE0n_CLE      21 [o|o] 22   GPMC0_AD7/BOOTMODE07
 * GND                   GND                 23 [o|o] 24   GND
                         NC                  25 [o|o] 26   NC
                         NC                  27 [o|o] 28   NC
                         NC                  29 [o|o] 30   NC

   *  = the six pins to wire.
   Pins 6,8,10,12,16,18,20,22 are BOOTMODE00..07 straps — leave them unconnected.
```

### The cable

Six conductors. Nothing else on J11 needs to be touched.

| Wire | J11 pin | SoC signal | FPGA side | Direction |
|------|---------|------------|-----------|-----------|
| 1 | **21** | `MCASP1_ACLKX` | bit clock out, 12.288 MHz | FPGA → SoC |
| 2 | **15** | `MCASP1_AFSX` | frame sync out, 48 kHz | FPGA → SoC |
| 3 | **17** | `MCASP1_AXR2` | serial data out, 8 slots | FPGA → SoC |
| 4 | **9**  | `MCASP1_AXR0` | serial data in, 8 slots | SoC → FPGA |
| 5 | **13** | `GND` | ground | — |
| 6 | **23** | `GND` | ground | — |

J11-1 (+3V3) and J11-2 (+5V) are baseboard rails; only draw from them if the
FPGA carrier's budget is known — they are not fused on the MYD side.

### Full pad mapping

| Signal (SoC side)        | J11 | SoM pin | AM62 ball | Pad offset | Mux | Pad name         | SoC dir |
|--------------------------|-----|---------|-----------|------------|-----|------------------|---------|
| `MCASP1_ACLKX` — BCLK    | 21  | L34     | M24       | `0x0090`   | 2   | `GPMC0_BE0n_CLE` | **in**  |
| `MCASP1_AFSX`  — FSYNC   | 15  | L35     | U23       | `0x0098`   | 2   | `GPMC0_WAIT0`    | **in**  |
| `MCASP1_AXR0`  — SoC→FPGA| 9   | L42     | L25       | `0x008c`   | 2   | `GPMC0_WEn`      | **out** |
| `MCASP1_AXR2`  — FPGA→SoC| 17  | L48     | L23       | `0x0084`   | 2   | `GPMC0_ADVn_ALE` | **in**  |
| `GND`                    | 3, 4, 13, 14, 23, 24 | — | — | — | — | — | — |
| `+3V3` rail              | 1   | —       | —         | —          | —   | —                | out     |
| `+5V` rail               | 2   | —       | —         | —          | —   | —                | out     |

Two more MCASP1 serializers are on the same header if you ever want a second
TDM pair (16×16 over two lanes):

| Spare        | J11 | SoM pin | Ball | Pad offset | Mux | Pad name        |
|--------------|-----|---------|------|------------|-----|-----------------|
| `MCASP1_AXR1`| 11  | L40     | L24  | `0x0088`   | 2   | `GPMC0_OEn_REn` |
| `MCASP1_AXR3`| 5   | 120     | P25  | `0x007c`   | 2   | `GPMC0_CLK`     |

Verify J11 against the vendor pin list and baseboard schematic for your revision. The [TDM8 nodes](../../res/tdm8/k3-am625x-myd-6254-tdm8.dtsi) define the pad configuration.

### Electrical notes — read before wiring

* **3V3 I/O.** Every GPMC0 pad on J11 is a 3.3 V bank. Level-match the FPGA side;
  do not drive 1V8-only pins at 3V3 or vice-versa.
* **`JP2` must be OPEN.** `SoC_GPMC0_WAIT0` (our FSYNC, J11-15) is also wired through `R571` 22 Ω and jumper **JP2** to `LVDS0_TP_PEN` on the LVDS connector.

  The schematic note reads *"JP2 & JP3 Connect: LVDS / JP2 & JP3 Disconnect: GPMC"*. Leave JP2 disconnected, or FSYNC carries a stub to the LVDS header.

  (`JP3`/`GPMC0_DIR` is the same story but we do not use that pin.)
* **None of the four TDM8 pins is a boot strap.** `GPMC0_CLK`, `WEn`, `OEn_REn`, `WAIT0`, `ADVn_ALE` and `BE0n_CLE` have an empty Bootstrap column in the MYIR pin list.

  By contrast **`GPMC0_AD0..AD7` on J11 (pins 6,8,10,12,16,18,20,22) are `BOOTMODE00..07`** — never let the FPGA drive those while the board is in reset.
* **Signal integrity.** BCLK is 12.288 MHz on a pin header.

  Keep ribbon length ≤15 cm and place a 22–33 Ω series resistor at each driver.

  Use ground pins J11-13/14 beside the signals, rather than only the end pins.

### Why not McASP0 or McASP2

* **McASP0** is consumed on the baseboard.

  `SoC_MCASP0_ACLKX/AFSX/AXR0/AXR1` (SoM L13–L16) land on a **74CBTLV3257PW** 4-bit 2:1 bus mux driven by `AUDIO_SEL`/`JP1`, which routes them either to the SII9022 HDMI I2S or to the SGTL5000 codec.

  Its other pins (`MCASP0_AFSR/ACLKR/AXR2/AXR3`, SoM L7/L8/L11/L12) are wired as UART1. Nothing reaches a header.
* McASP2 exposes eight data lanes on J11 (`GPMC0_AD0..AD7`, mux 3), but no clock pair.

  `MCASP2_ACLKX/AFSX` appear only on:

  - `GPMC0_AD12/AD13`, absent from J11.
  - RGMII2 pins, used by the AVB Ethernet port.
  - `UART0_RTSn/CTSn`, used for baseboard `LVDS1_I2C_SDA/SCL`.

  And those eight lanes are the BOOTMODE straps.

### USB side

The gadget binds the **USB-C OTG port (J15/J10)**, UDC `31000000.usb`. This board
has **no USB3 PHY** — the gadget runs USB 2.0 high-speed, which is plenty:

```
8 ch × 4 B × 48 000 Hz = 1.536 MB/s per direction = 192 B per 125 µs microframe
```

against 1024 B/microframe for a single high-speed isochronous endpoint (~19 %).
Even 8 ch × 32 bit × 96 kHz fits.

---

## 2. The clock and framing contract with the FPGA

The FPGA is **bit-clock and frame master**.

That is deliberate: no `AUDIO_EXT_REFCLK` / MCLK pad reaches J11, so the AM62x cannot hand the FPGA a master clock, and a local oscillator on the FPGA gives the better jitter anyway.

| | |
|---|---|
| MCLK        | FPGA-local (typically 24.576 MHz). **Not wired to the SoC.** |
| BCLK (ACLKX)| `rate × slots × slot_width` = 48 000 × 8 × 32 = **12.288 MHz**, FPGA → SoC |
| FSYNC (AFSX)| **48 kHz**, FPGA → SoC |
| Framing     | `dsp_a`: FSYNC is a **1-BCLK-wide pulse**; slot 0 starts **one BCLK after** the FSYNC edge; MSB first |
| Slots       | 8 × 32 bit; 24 valid bits left-justified in each slot (`S32_LE`) |

If the FPGA emits slot 0 *on* the FSYNC edge instead, switch the device tree to
`simple-audio-card,format = "dsp_b"`. If FSYNC is active low, add
`simple-audio-card,frame-inversion`. Both live in
`res/tdm8/k3-am625x-myd-6254-tdm8.dtsi`.

**The rate is whatever the FPGA clocks.** McASP is a slave here; nothing in ALSA can force 48 kHz onto the wire.

`TDM8_RATE` in `/etc/tdm8/tdm8.env` only tells the software what to expect — it must match the FPGA build.

McASP runs in **synchronous** mode (no `ti,async-mode`), because `ACLKR`/`AFSR` have no pad on J11: receive is clocked from the transmit clock domain.

A side-effect is that both directions must use the same rate, channel count and sample width — which is what the bridge wants anyway.

## 11. iPhone and iPad (USB profile)

`tdm8-uac2.sh` builds the same descriptors for every host unless the owner
selects a USB profile.

On the USB-to-Milan bridge the setting goes in
`etc/avb/local.env` on the persistent partition, which `uac2-milan.env` reads last. It takes effect
at the next boot (or the next `gadget-up`):

```sh
TDM8_USB_PROFILE=ios
```

An iPhone 17 (USB-C) powers the board, accepts the configuration and offers its
32 board-to-host channels as an input, but offered no output. The `ios` profile
changes only the host-to-board side:

| Variable | Default | `ios` | Effect |
|---|---|---|---|
| `TDM8_OUT_CHMASK` | *(empty)* | `0x3` | the first host-to-board channels get spatial locations (front left/right); channels 3-32 keep none. `bmChannelConfig` of the USB streaming input terminal and the OUT AS header |
| `TDM8_CLK_SET_CUR` | `no` | `yes` | f_uac2 accepts a host's SET_CUR of the fixed 48 kHz clock instead of stalling it (upstream f_uac2 always accepted it) |

See the [gadget builder](../../br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh) for profile selection and fallback when attributes are absent.
