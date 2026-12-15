# TDM8 on the SK-AM62B-P1

Use the [USB tree](../../res/tdm8-sk/k3-am625-sk-usb.dts) for Milan with the analogue jack. The expansion options below repurpose audio pins.

## Which tree matches the connection?

| Device tree source | Path | Check before wiring |
|---|---|---|
| [J3 McASP0](../../res/tdm8-sk/k3-am625-sk-tdm8-j3.dts) | Capture on J3 pins 39, 12 and 33 | Check for firmware UART traffic on the clock pins. Disabling the Linux node cannot stop firmware. |
| [J3 McASP1](../../res/tdm8-sk/k3-am625-sk-tdm8-j3-mcasp1.dts) | Capture without using the UART pins | Follow this variant's receive clock and data assignments. |
| [McASP1](../../res/tdm8-sk/k3-am625-sk-tdm8.dts) | Duplex via the on-board audio bus | Verify isolation of codec, HDMI and Bluetooth loads against the board schematic. |
| [OSPI](../../res/tdm8-sk/k3-am625-sk-tdm8-ospi.dts) | McASP1 via flash pads | Check the flash conflict and clock access. |
| [Split](../../res/tdm8-sk/k3-am625-sk-tdm8-split.dts) | McASP1 transmit and McASP0 receive | Route the transmit clocks separately. The two ALSA cards are TDM8TX and TDM8RX. |

The FPGA supplies [bit clock and frame sync](tdm8-uac2.md#2-the-clock-and-framing-contract-with-the-fpga). J3 lacks the transmit frame sync. Receive clocks alone support capture.

See [kernel builds](../build/install-kernel.md), [board settings](../build/config-map.md) and [audio checks](../developer/audio-debug.md).
