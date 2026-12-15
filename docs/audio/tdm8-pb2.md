# TDM8 wiring on PocketBeagle 2 without the Ethernet Cap

These connections apply to the TDM8 trees. The PB2 and SK release cards boot the USB to Milan bridge.

See [configuration](../build/config-map.md), [kernel builds](../build/install-kernel.md) and [audio checks](../developer/audio-debug.md).

**Never drive a PB2 I/O pin while the board is unpowered.** Match 3.3 V I/O levels and connect ground first.

Remove the [Ethernet Cap](../network/pb2-ethcap.md) first. Its Ethernet signals use the same pins.

## Synchronous duplex

The [synchronous tree](../../res/tdm8-pb2/k3-am62-pocketbeagle2-tdm8.dts) shares transmit and receive clocks.

| FPGA | Signal | Header | Ball | Pad | Mux | SoC dir |
|---|---|---|---|---|---|---|
| BCLK 12.288 MHz | `MCASP0_ACLKX` | **P2.01** | B20 | `0x1a4` | 0 | in |
| FSYNC 48 kHz | `MCASP0_AFSX` | **P1.04** | D20 | `0x1a8` | 0 | in |
| DIN — 8 slots out | `MCASP0_AXR0` | **P1.02** | E18 | `0x1a0` | 0 | **out** |
| DOUT — 8 slots in | `MCASP0_AXR1` | **P2.03** | B18 | `0x19c` | 0 | in |
| GND | — | P1.15, P1.16, P1.22, P2.15, P2.21 | — | — | — | — |

## Independent receive clocks

The [asynchronous tree](../../res/tdm8-pb2/k3-am62-pocketbeagle2-tdm8-async.dts) adds AFSR on P1.06 and ACLKR on P1.08. Scope P1.08 for firmware UART traffic before driving it. Leave it disconnected if active.

See the [clock and framing contract](tdm8-uac2.md#the-clock-and-framing-contract-with-the-fpga).

See [TDM8 bring-up and troubleshooting](tdm8-uac2.md#bring-up-and-troubleshooting) before opening a PCM.
