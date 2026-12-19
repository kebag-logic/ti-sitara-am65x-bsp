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

### Before connecting J11

These notes apply to the MYD-YM62X routing above. Verify the baseboard revision and schematic before wiring.

- Match the 3.3 V GPMC bank. Leave supply pins 1 and 2 disconnected. Limit ribbon length to 15 cm. Use 22–33 Ω series resistors at the drivers.
- **Open JP2** to disconnect J11-15 from the LVDS branch. Otherwise the extra stub loads FSYNC.
- Leave pins **6, 8, 10, 12, 16, 18, 20 and 22** disconnected. GPMC0_AD0 through AD7 select BOOTMODE00 through BOOTMODE07. Never drive these pins during reset.

## The clock and framing contract with the FPGA

The FPGA is **bit-clock and frame master**.

| Signal | Contract |
|---|---|
| BCLK (ACLKX)| `rate × slots × slot_width` = 48 000 × 8 × 32 = **12.288 MHz**, FPGA → SoC |
| FSYNC (AFSX)| **48 kHz**, FPGA → SoC |
| Framing     | `dsp_a`: FSYNC is a **1-BCLK-wide pulse**; slot 0 starts **one BCLK after** the FSYNC edge; MSB first |
| Slots       | 8 × 32 bit; 24 valid bits left-justified in each slot (`S32_LE`) |

Set `TDM8_RATE` to match the external clock. McASP receives and transmits in the same clock domain.

## Bring-up and troubleshooting

Use these checks for the McASP trees on MYIR, [PB2](tdm8-pb2.md) and [SK](tdm8-sk-am62b.md). Confirm the wiring and card names for the selected tree first.

| Symptom | Check |
|---|---|
| PCM opens block | Start FPGA BCLK and FSYNC before opening the PCM. Scope both at the receiver. Check both pairs on split and asynchronous trees. |
| Slots rotated or samples shifted | Compare the first bit with FSYNC. `dsp_a` delays data by one clock. `dsp_b` starts on the edge. Also check slot width and order. |
| Capture is zero | Check data on the selected AXR pin and FSYNC polarity. Compare `simple-audio-card,frame-inversion` with the FPGA waveform. |
| Repeated xruns on the USB bridge | Check clock drift and the [alsaloop settings](../../br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh). Increase `TDM8_LATENCY_US` from 8000 per direction to test for scheduling delays. |

For the alsaloop path, `TDM8_SYNC=samplerate` uses rate conversion. `none` copies directly and can drift. `captshift` requires capture rate adjustment support.

See the [MYIR settings](../../br2-external/board/myir-am62x/rootfs-overlay/etc/tdm8/tdm8.env) and [PB2 settings](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/tdm8/tdm8.env). The Milan daemon uses its own servo.
