# Windows hosts

## USB network

The gadget uses CDC-NCM and Microsoft OS descriptors with compatible ID `WINNCM`. Windows 11 supplies the in-box UsbNcm driver; no separate driver is required.

Microsoft's [supported classes](https://learn.microsoft.com/en-us/windows-hardware/drivers/usbcon/supported-usb-classes) table documents NCM for Windows 11. This release does not promise Windows 10 networking support.

The gadget configuration is `br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh:305-317`. Its NCM profile is `br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/uac2-milan.env`.

## USB audio

UAC2 uses the in-box USB Audio 2.0 driver, available from Windows 10 1703, through WASAPI. This release includes no ASIO driver.

See Microsoft's [USB Audio 2.0 documentation](https://learn.microsoft.com/en-us/windows-hardware/drivers/audio/usb-2-0-audio-drivers). The gadget creates `uac2.0` in `tdm8-uac2.sh:261`.

## AVDECC controllers

Install Npcap for Hive or a la_avdecc controller, then select the USB network adapter, normally displayed as “UsbNcm Host Device”.

[la_avdecc supports Npcap](https://github.com/L-Acoustics/avdecc/blob/dev/CHANGELOG-avdecc.md). Adapter names can change; identify the adapter by unplugging and reconnecting the bridge.

Only ATDECC crosses the USB network bridge. No gPTP or Milan streams cross it. USB audio uses its separate UAC2 function.

The packet filter is `br2-external/board/bb-pocketbeagle2/rootfs-overlay/etc/avb/control-relay-avdecc.bpf`; [control relay documentation](control-relay.md) describes the filtering.

## Cached descriptors

If the device appears under “Other devices”, Windows may have cached older descriptors for the same VID, PID, and device revision.

In Device Manager, uninstall that device and select “delete the driver” when offered. Disconnect the bridge before clearing its descriptor cache.

Export the matching registry key first. With administrator access, remove only `HKLM\SYSTEM\CurrentControlSet\Control\usbflags\<VID><PID><REV>`, then reconnect.

The current NCM identifiers are VID `1D6B`, PID `0104`, revision `0101`. Confirm the device's hardware IDs before editing its matching cache key.

The identifiers are set in `tdm8-uac2.sh:244-246,311`. Microsoft documents the [cache key format](https://learn.microsoft.com/en-us/windows-hardware/drivers/usbcon/usb-device-specific-registry-settings).

Alternatively, choose Update driver → Browse → Let me pick → Network adapters → Microsoft → UsbNcm Host Device, where that driver is available.

## IP addresses

AVDECC does not need IP. Use Ethernet for SSH, or configure a USB address through [owner provisioning](owner-provisioning.md).
