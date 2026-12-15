# TDM8 wiring on MYIR MYD-AM62x

These connections apply to the TDM8 trees. The PB2 and SK release cards boot the USB to Milan bridge.

See [configuration](../build/config-map.md), [kernel builds](../build/install-kernel.md) and [audio checks](../developer/audio-debug.md).

## McASP1 on J11

Check the [TDM8 nodes](../../res/tdm8/k3-am625x-myd-6254-tdm8.dtsi) against the schematic for your revision. Keep power rails and boot straps disconnected.

| Wire | J11 pin | SoC signal | FPGA side | Direction |
|------|---------|------------|-----------|-----------|
| 1 | **21** | `MCASP1_ACLKX` | bit clock out, 12.288 MHz | FPGA → SoC |
| 2 | **15** | `MCASP1_AFSX` | frame sync out, 48 kHz | FPGA → SoC |
| 3 | **17** | `MCASP1_AXR2` | serial data out, 8 slots | FPGA → SoC |
| 4 | **9**  | `MCASP1_AXR0` | serial data in, 8 slots | SoC → FPGA |
| 5 | **13** | `GND` | ground | — |
| 6 | **23** | `GND` | ground | — |

## 2. The clock and framing contract with the FPGA

The FPGA is **bit-clock and frame master**.

| Signal | Contract |
|---|---|
| BCLK (ACLKX)| `rate × slots × slot_width` = 48 000 × 8 × 32 = **12.288 MHz**, FPGA → SoC |
| FSYNC (AFSX)| **48 kHz**, FPGA → SoC |
| Framing     | `dsp_a`: FSYNC is a **1-BCLK-wide pulse**; slot 0 starts **one BCLK after** the FSYNC edge; MSB first |
| Slots       | 8 × 32 bit; 24 valid bits left-justified in each slot (`S32_LE`) |

Set `TDM8_RATE` to match the external clock. McASP receives and transmits in the same clock domain.

## 11. iPhone and iPad (USB profile)

On the PB2 and SK bridge, set `TDM8_USB_PROFILE=ios` in `etc/avb/local.env` on the persistent partition and reboot.

The [bridge profile](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/uac2-milan.env) selects the channel count. The [gadget builder](../../br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh) handles the channel mask and clock requests.
