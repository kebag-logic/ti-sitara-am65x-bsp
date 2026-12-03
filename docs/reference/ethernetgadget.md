# USB Ethernet gadget guide

[USB Ethernet Gadget: A Beginner's Guide](ethernetgadget.pdf) is a third-party Raspberry Pi reference. Its instructions do not establish AM62x support.

## License and adaptation

The original document is copyright 2021–2024 and licensed under [CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/). Its colophon remains in the PDF.

This adaptation replaces literal network-address and serial-number examples with symbolic labels. The original 35 pages, instructions, and copyright notice remain; the adaptation uses the same license.

## Placeholder meanings

Replace labels with locally selected values before running commands. Repeated labels represent the same value; distinct endpoint labels require distinct values.

| Label | Meaning |
|---|---|
| `NET_A_MIN`, `NET_A_MAX` | Lower and upper bounds of the RFC 1918 private /8 block |
| `NET_B_MIN`, `NET_B_MAX` | Lower and upper bounds of the RFC 1918 private /12 block |
| `NET_C_MIN`, `NET_C_MAX` | Lower and upper bounds of the RFC 1918 private /16 block |
| `DEVICE_IP`, `HOST_IP` | Device and host addresses in the same chosen subnet |
| `NET_ONE`, `NET_TWO` | Distinct /24 network bases within the chosen private address space |
| `MASK_24` | Dotted-decimal netmask for a /24 prefix |
| `MAC_FORMAT` | Six hexadecimal octets separated by colons, demonstrating address notation |
| `LOCAL_MAC` | Locally administered unicast example; follow the guide's second-digit constraint |
| `MAC_ONE`, `MAC_TWO` | Two distinct locally administered unicast addresses |
| `INTERFACE_MAC` | MAC address of the interface selected by the configuration example |
| `SERIAL_VALUE` | Locally chosen gadget serial string |

The original examples associate `MAC_ONE` and `MAC_TWO` with opposite endpoints in different sections. Select consistent host/device values for your own configuration.
