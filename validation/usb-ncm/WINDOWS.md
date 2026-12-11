# Windows laptop acceptance: NCM, audio and AVDECC

Run after the board test installs the candidate at a planned reboot.

Do not restart its gadget or USB interface to test it.

No custom INF, Zadig, WinUSB replacement or driver package is part of this solution.

Npcap is the separate capture prerequisite for the controller, not a USB network driver.

1. Record Windows edition, build (`winver`), laptop USB port and candidate image revision privately.

   Check Windows 10 1903+ and Windows 11 separately.

   Microsoft currently documents in-box UsbNcm for Windows 11/Server 2022; the older Windows 10 build claim needs direct evidence.

   Before claiming success on Windows 10, confirm that its own driver store contains `UsbNcm.inf` with `USB\MS_COMP_WINNCM` and `UsbNcm.sys`.

   Do not copy a newer system's driver into it to turn a failed acceptance into a pass.
2. On normal enumeration, Device Manager > Network adapters should show **UsbNcm Host Device** (localized display names may differ), with no warning.

   Properties > Driver > Driver Details must identify Microsoft's **UsbNcm.sys**; Details > Compatible Ids should contain **USB\MS_COMP_WINNCM**.

   Save those views and the matching portion of `C:\Windows\INF\setupapi.dev.log`.

   A matching display name alone is insufficient.

   The UAC2 device must still use the Windows audio class driver, **usbaudio2.sys**.
3. With USBView/USBPcap, save the descriptor evidence: UAC2 interfaces 0..2,
   NCM IAD/control 3 and data 4, BOS platform UUID
   `D8DD60DF-4589-4CC7-9CD2-659D9E648A9F`, vendor code 0xbc, OS 2.0 set size
   46. The vendor-IN request is `c0 bc 00 00 07 00 2e 00`.

       Its response must give WINNCM to first interface 3 only.

       The parser in this directory checks those bytes when combined with the configfs dump; no ID belongs to audio.
4. Check `Get-NetAdapter` for link **Up**.

   Preserve the existing address policy: the device does not acquire a new DHCP service from NCM.

   Use the laptop's assigned host address for this control subnet (no default gateway or DNS on the USB adapter); record any laptop configuration change so it can be restored.

   `Get-NetIPConfiguration -InterfaceIndex <index>` must show that address.

   `ping -S <host-address> <device-control-address>` must succeed, and the route must use this adapter.

   An automatic 169.254 address paired with the existing static device address is not a valid test.
5. With Npcap installed and its access permissions satisfied, select this USB adapter in the controller.

   Record the expected entity IDs from the RJ45 network, then verify the controller discovers **the local entity and every remote end station**.

   On a remote entity, read descriptors, toggle an appropriate reversible control, and restore it.

   Verify an unsolicited notification from that remote entity reaches the controller.

   Capture both-way ADP/ACMP multicast and AECP unicast on the USB adapter; IP ping alone cannot prove this.

   Avoid another active network route/interface masking a broken USB path.
6. Verify 32-channel 48 kHz S32_LE audio in both directions and run the existing bit-exact USB-hour procedure with the controller and normal control traffic active.

   Before any stream bind, read both formats, adapt the listener to the talker, read back, and restore the original after the test.

   Save ramp results, xruns, entity inventory and driver/descriptor evidence with the candidate.

Failure triage: record driver store, descriptor and SetupAPI evidence before making changes.

VID/PID retain the development values. PB2 derives bcdDevice from the image version at boot, as described in README.md: 4.0.0 gives `REV_4000`.

A stale cached device or previous third-party driver association is not a successful fresh-install test.

Use a clean laptop/OS instance for the no-install claim; do not silently repair the result by installing a custom INF.

Missing UsbNcm on an older Windows build is an OS support limit, not something BOS can manufacture.

## Microsoft references

- The July 2018 [Microsoft OS 2.0 Descriptors Specification](https://learn.microsoft.com/en-us/windows-hardware/drivers/usbcon/microsoft-os-2-0-descriptors-specification) defines:

  - Standard BOS, platform capability, and capability data (Tables 3-5).
  - Descriptor-set retrieval (Table 6).
  - Set, configuration-subset, function-subset and Compatible ID headers (Tables 10-13).

  These define discovery, request fields and function-level scope.
- [USB device class drivers included in Windows](https://learn.microsoft.com/en-us/windows-hardware/drivers/usbcon/supported-usb-classes), **Communications and CDC Control (02h), Subclass 0Dh (NCM)**: UsbNcm.sys / UsbNcm.inf, Windows 11 and Server 2022.

  The **Audio (01h)** row covers class-based audio binding.

  This table does not substantiate all Windows 10 1903+ builds; that part remains a laptop acceptance requirement.
- Microsoft's [NCM host INF source](https://github.com/microsoft/NCM-Driver-for-Windows/blob/release_21H2/host/UsbNcmSample.inf), **Standard.NT$ARCH$**, **UsbNcm_Device.NT.Services**, and **Strings**: the WINNCM compatible ID, service association and expected adapter label.

  This is reference source, not a driver package to install.
- [Microsoft OS descriptors for USB devices](https://learn.microsoft.com/en-us/windows-hardware/drivers/usbcon/microsoft-defined-usb-descriptors),
  **Operating system support** and **Why does Windows issue a string descriptor
  request to index 0xEE?** explain OS descriptor support and OS 1.0 caching.
