# TDM8 on the SK-AM62B-P1

Use the [USB tree](../../res/tdm8-sk/k3-am625-sk-usb.dts) for Milan with the analogue jack. The expansion options below repurpose audio pins.

## Which tree matches the connection?

| Device tree source | Path | Check before wiring |
|---|---|---|
| [J3 McASP0](../../res/tdm8-sk/k3-am625-sk-tdm8-j3.dts) | Capture on J3 pins 39, 12 and 33 | Check for firmware UART traffic on the clock pins. Disabling the Linux node cannot stop firmware. |
| [J3 McASP1](../../res/tdm8-sk/k3-am625-sk-tdm8-j3-mcasp1.dts) | Capture without using the UART pins | Follow this variant's receive clock and data assignments. |
| [McASP1](../../res/tdm8-sk/k3-am625-sk-tdm8.dts) | Duplex via the on-board audio bus | Verify isolation of codec, HDMI and Bluetooth loads against the board schematic. |
| [OSPI](../../res/tdm8-sk/k3-am625-sk-tdm8-ospi.dts) | McASP1 via flash pads | Check the flash conflict and clock access. |
| [Split](../../res/tdm8-sk/k3-am625-sk-tdm8-split.dts) | McASP1 transmit and McASP0 receive | Check J3-39 for firmware UART activity and isolate the flash. See the split wiring below. |

## Split wiring

Scope J3-39 first. If firmware drives UART1 TX there, do not connect BCLK. The split tree also takes the OSPI NOR and EHRPWM1 pins.

Check the board revision and flash isolation before driving the OSPI pads. Each clock feeds two loads. Keep branches short with series termination before the split.

| FPGA signal | McASP1 transmit | McASP0 receive |
|---|---|---|
| BCLK out | OSPI0_D6, ACLKX | J3-39, ACLKR |
| FSYNC out | OSPI0_D7, AFSX | J3-12, AFSR |
| Data | DIN from J3-31, AXR1 | DOUT to J3-33, AXR0 |
| Ground | J3-6 | Shared ground |

Use `TDM8_CARD_ID_TX=TDM8TX` and `TDM8_CARD_ID_RX=TDM8RX` in `/etc/tdm8/tdm8.env`.

The FPGA supplies [bit clock and frame sync](tdm8-uac2.md#the-clock-and-framing-contract-with-the-fpga). J3 lacks the transmit frame sync. Receive clocks alone support capture.

See [kernel builds](../build/install-kernel.md), [board settings](../build/config-map.md) and [audio checks](../developer/audio-debug.md).

See [TDM8 bring-up and troubleshooting](tdm8-uac2.md#bring-up-and-troubleshooting) before opening a PCM.
