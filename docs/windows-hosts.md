# Windows hosts

## USB network

| Item | Value |
|---|---|
| Class | CDC-NCM, with Microsoft OS descriptors |
| Compatible ID | `WINNCM` |
| Driver | the in-box UsbNcm driver of Windows 11 |
| Windows 10 | networking not promised by this release |
| Gadget setup | `br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh:305-317` |
| NCM profile | `br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/uac2-milan.env` |

No separate driver is required. Microsoft lists NCM in its [supported classes](https://learn.microsoft.com/en-us/windows-hardware/drivers/usbcon/supported-usb-classes).

## USB audio

| Item | Value |
|---|---|
| Driver | the in-box USB Audio 2.0 driver, from Windows 10 1703 |
| API | WASAPI |
| ASIO | no driver in this release |
| Gadget function | `uac2.0`, created in `tdm8-uac2.sh:261` |

See Microsoft's [USB Audio 2.0 documentation](https://learn.microsoft.com/en-us/windows-hardware/drivers/audio/usb-2-0-audio-drivers).

## AVDECC controllers

Install Npcap for Hive or a la_avdecc controller. Then select the USB network adapter.

It normally shows as “UsbNcm Host Device”. [la_avdecc supports Npcap](https://github.com/L-Acoustics/avdecc/blob/dev/CHANGELOG-avdecc.md).

Adapter names can change. Unplug and reconnect the bridge to identify it.

| Crosses the USB network bridge | Does not cross |
|---|---|
| ATDECC; IPv4, ARP and IPv6 frames, copied within a budget | gPTP, Milan streams, USB audio |

USB audio uses its separate UAC2 function.

The packet filters are in `br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/`: `control-relay-avdecc.bpf` for ATDECC, and the shared `control-relay.bpf` for IPv4, ARP and IPv6.

See the [control relay documentation](control-relay.md).

## Cached descriptors

Windows may cache older descriptors for the same identifiers. The device then appears under “Other devices”.

| Step | Action |
|---|---|
| 1 | Disconnect the bridge. |
| 2 | In Device Manager, uninstall that device; choose “delete the driver” if offered. |
| 3 | Export the matching registry key. |
| 4 | As administrator, remove only `HKLM\SYSTEM\CurrentControlSet\Control\usbflags\<VID><PID><REV>`. |
| 5 | Reconnect the bridge. |

| Identifier | Value | Set by |
|---|---|---|
| VID | `1D6B` | `tdm8-uac2.sh` |
| PID | `0104` | `tdm8-uac2.sh` |
| Revision | follows the release: `4000` for 4.0.0, `9642` for 3.96.42 | `usb-bcd-device`, from `VERSION` ([Versioning](versioning.md#usb-device-revision)) |

Confirm the hardware IDs before editing the cache key. Microsoft documents the [cache key format](https://learn.microsoft.com/en-us/windows-hardware/drivers/usbcon/usb-device-specific-registry-settings).

The driver can also be picked by hand, where available:

```text
Update driver → Browse → Let me pick → Network adapters → Microsoft → UsbNcm Host Device
```

## IP addresses

AVDECC does not need IP. Use Ethernet for SSH.

For a USB address, see [owner provisioning](owner-provisioning.md).
