# TDM8 wiring on PocketBeagle 2 without the Ethernet Cap

These connections apply to the TDM8 trees. The PB2 and SK release cards boot the USB to Milan bridge.

See [configuration](../build/config-map.md), [kernel builds](../build/install-kernel.md) and [audio checks](../developer/audio-debug.md).

PocketBeagle 2 brings a **whole McASP0** out to its pre-soldered P1/P2 headers.
From the PocketBeagle 2 SRM rev A1 §4.2 "Cape Header Connectors", all at mux
**MODE 0**:

| Header pin | Ball | PADCONFIG | `AM62X_IOPAD` | McASP0 function |
|---|---|---|---|---|
| **P1.02** | E18 | 104 / `0x000F41A0` | `0x01a0` | `MCASP0_AXR0` |
| **P1.04** | D20 | 106 / `0x000F41A8` | `0x01a8` | `MCASP0_AFSX` |
| **P1.06** | E19 | 107 / `0x000F41AC` | `0x01ac` | `MCASP0_AFSR` |
| **P1.08** | A20 | 108 / `0x000F41B0` | `0x01b0` | `MCASP0_ACLKR` |
| **P1.10** | B19 | 101 / `0x000F4194` | `0x0194` | `MCASP0_AXR3` |
| **P1.12** | A19 | 102 / `0x000F4198` | `0x0198` | `MCASP0_AXR2` |
| **P2.01** | B20 | 105 / `0x000F41A4` | `0x01a4` | `MCASP0_ACLKX` |
| **P2.03** | B18 | 103 / `0x000F419C` | `0x019c` | `MCASP0_AXR1` |

Transmit clock, transmit frame sync, receive clock, receive frame sync and four data lanes.

The whole 8×8 duplex link uses four jumper wires on pre-soldered headers.

It needs no soldering, FET switch, sacrificed peripheral, or pad already owned by the stock PocketBeagle 2 device tree.

### Wiring — the default tree (`k3-am62-pocketbeagle2-tdm8.dtb`)

| FPGA | Signal | Header | Ball | Pad | Mux | SoC dir |
|---|---|---|---|---|---|---|
| BCLK 12.288 MHz | `MCASP0_ACLKX` | **P2.01** | B20 | `0x1a4` | 0 | in |
| FSYNC 48 kHz | `MCASP0_AFSX` | **P1.04** | D20 | `0x1a8` | 0 | in |
| DIN — 8 slots out | `MCASP0_AXR0` | **P1.02** | E18 | `0x1a0` | 0 | **out** |
| DOUT — 8 slots in | `MCASP0_AXR1` | **P2.03** | B18 | `0x19c` | 0 | in |
| GND | — | P1.15, P1.16, P1.22, P2.15, P2.21 | — | — | — | — |

Receive is left in the transmit clock domain (no `ti,async-mode`), so both
directions share the one BCLK/FSYNC pair. That is what makes it four wires
instead of six.

#### Pin-to-pin: PocketBeagle 2 to AX7101 J11 (default tree, full duplex)

The FPGA TDM wires come out on the AX7101's 40-pin "FPGA 40 PIN External IO"
header **J11** (`sw/litex/platforms/alinx_ax7101.py`, the `tdm` resource). Four
signals plus ground, capture and render:

| Function | AX7101 J11 pin (ball) | Direction | PocketBeagle 2 pin | PB2 signal |
|---|---|---|---|---|
| BCLK 12.288 MHz | **6** (B20) | FPGA -> SoC | **P2.01** | `MCASP0_ACLKX` |
| FSYNC 48 kHz | **8** (F19) | FPGA -> SoC | **P1.04** | `MCASP0_AFSX` |
| Data out, render (8 slots) | **5** (A20) | FPGA -> SoC | **P2.03** | `MCASP0_AXR1` (SoC RX) |
| Data in, capture (8 slots) | **7** (F20) | SoC -> FPGA | **P1.02** | `MCASP0_AXR0` (SoC TX) |
| GND | **1**, **37**/**38** | shared | **P1.15/16/22**, **P2.15/21** | GND |

Use the same electrical rules as the other boards:

- Connect no power rail between boards: AX7101 J11.2 is +5 V; J11.39/40 are +3.3 V.
- Leave PB2 P1.14/P2.23 3V3 unconnected unless the FPGA needs a reference.
- Both ends use 3.3 V; no level shifter is needed.
- Put a 22–33 ohm series resistor in BCLK (J11.6 → P2.01).
- Keep ribbon length ≤15 cm, with ground beside each signal.

This is the whole link: four signals on pre-soldered headers, no solder points, no sacrificed peripheral. The FPGA's `mclk` (J11.3) is unused.

P1.14 and P2.23 provide 3V3 if the FPGA needs a reference.

All expansion signals are 3.3 V. Follow the SRM warning: never drive an I/O pin while the board is unpowered.

### Wiring — the async tree (`k3-am62-pocketbeagle2-tdm8-async.dtb`)

For an FPGA that drives two independent clock pairs. Same three transmit wires,
plus:

| FPGA | Signal | Header | Ball | Pad | Mux | SoC dir |
|---|---|---|---|---|---|---|
| BCLK (RX domain) | `MCASP0_ACLKR` | **P1.08** | A20 | `0x1b0` | 0 | in |
| FSYNC (RX domain) | `MCASP0_AFSR` | **P1.06** | E19 | `0x1ac` | 0 | in |

and `MCASP0_AXR1` on P2.03 moves into that receive domain.

**Scope P1.08 before you connect anything to it.** P1.06/P1.08 are `MAIN_UART1` RXD/TXD.

`k3-am62-pocketbeagle2.dts` declares `&main_uart1` with both `status = "reserved"` and `bootph-pre-ram`.

The reserved status prevents Linux from probing or muxing those pads; `bootph-pre-ram` lets U-Boot mux them.

TI's device-manager firmware conventionally uses AM62x `MAIN_UART1` for trace output.

The async tree disables `&main_uart1` so nothing in Linux re-muxes them behind your back, and that is all a device tree can do.

If something is driving P1.08 it is `UART1_TXD`, an output, and your FPGA would be driving into it. P1.06 is `UART1_RXD`, an input, so it is harmless either way.

Use the four-wire tree unless you actually need split clock domains.

### Two SoC balls per header pin — and why the device tree parks four pads

PocketBeagle 2 retains classic PocketBeagle 36-pin headers by tying two SoC balls to one header pin across much of P1/P2.

SRM section 4.2 explains that the second BALL row identifies another processor pin connected to that same expansion-header pin.

Every pin this link uses is such a pin:

| Header pin | Our ball | Partner ball | Partner's MODE 0 | Partner pad |
|---|---|---|---|---|
| P1.02 | E18 `MCASP0_AXR0` | AA19 | `RGMII2_TX_CTL` | `0x164` |
| P1.04 | D20 `MCASP0_AFSX` | Y18 | `RGMII2_TD0` | `0x16c` |
| P1.06 | E19 `MCASP0_AFSR` | AD18 | `RGMII1_TD3` | `0x140` |
| P1.08 | A20 `MCASP0_ACLKR` | *(none — single-ball pin)* | — | — |
| P2.01 | B20 `MCASP0_ACLKX` | AD24 | `MDIO0_MDC` | `0x160` |
| P2.03 | B18 `MCASP0_AXR1` | AB22 | `MDIO0_MDIO` | `0x15c` |

The partners are all CPSW/MDIO functions, and PocketBeagle 2 has no Ethernet connector, so nothing in the stock tree drives them.

But "nothing in the stock tree" is not the same as "guaranteed high-Z", and the FPGA is driving those partner balls whether we like it or not.

Both TDM8 trees add a second pinctrl group, parking each partner at mux 7 (GPIO), `PIN_INPUT`.

An unclaimed GPIO remains an input, keeping the pad from driving the net. The enabled receiver lets `gpioget` read the line during debugging.

Without it, a pad left at its reset mux could drive against the FPGA.

### Conflicts with the stock device tree: none

`k3-am62-pocketbeagle2.dts` muxes `0x194`/`0x198`/`0x1ac`/`0x1b0` for `main_uart1`, which is exactly why the default tree deliberately picks the *other* four McASP0 pads — `0x19c`, `0x1a0`, `0x1a4`, `0x1a8` appear in no pinctrl group of the stock tree.

`main_uart1`, the four user LEDs (GPIO0_3..6 on the OSPI0_D0..D3 pads), `main_uart6` (the console), `main_i2c0`/`main_i2c2`, the microSD and both USB ports are untouched.

The default TDM8 tree boots and consoles exactly like the stock one.

## 2. Clock and framing contract

Identical to the MYIR and SK links — see [MYIR TDM8 and UAC2, section 2](tdm8-uac2.md#2-the-clock-and-framing-contract-with-the-fpga).

The FPGA owns the oscillator and supplies bit clock and frame sync:

- BCLK = 48 000 × 8 × 32 = 12.288 MHz; FSYNC = 48 kHz.
- Framing: `dsp_a`, eight 32-bit slots, 24 valid bits left-justified (`S32_LE`).

`TDM8_RATE` only tells software what to expect; nothing on the AM62x side can force a rate onto a link it does not clock.

The default tree runs **synchronous** (no `ti,async-mode`). The async tree exists
only for an FPGA whose two directions are in different clock domains.
