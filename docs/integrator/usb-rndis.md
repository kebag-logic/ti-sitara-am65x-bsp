# USB network on Windows: RNDIS

The board's USB network link, usb0, is NCM by default. Windows takes NCM with Microsoft's in-box UsbNcm driver, Linux and macOS with their own.

RNDIS is the fallback for a Windows 10 or 11 host whose NCM adapter does not work. The owner selects it on the board; the host installs nothing.

## When to use it

- Keep NCM, the default, for Linux, macOS and every Windows host whose NCM adapter works.
- Select RNDIS for a Windows host whose driver store has no UsbNcm (some Windows 10 builds), or whose NCM adapter stays under Other devices without a driver.
- Do not select RNDIS for a Mac: macOS has no RNDIS driver, so the Mac loses the USB network. Its USB audio still works.
- A Linux host takes RNDIS with its `rndis_host` driver, where its distribution builds that driver.

## What changes and what stays

The setting changes the USB network function only. usb0 keeps its name, its addresses, its cap, its priority bands and its control bridge.

| | NCM (default) | RNDIS |
|---|---|---|
| configfs function | `ncm.usb0` | `rndis.usb0` |
| Interface numbers | audio 0 to 2, network 3 and 4 | network 0 and 1, audio 2 to 4 |
| Windows driver | UsbNcm, compatible ID `WINNCM` | Remote NDIS, compatible ID `RNDIS`, sub-compatible ID `5162001` |
| Function class (IAD) | CDC NCM | Miscellaneous, RNDIS over Ethernet (`EF/04/01`) |
| Interface string | `TDM8_NCM_NAME` | the kernel's RNDIS strings |
| usb0 cap, each way | 50 Mbit/s, `bulk_mbps` (NCM patch `0004`) | 50 Mbit/s, `bulk_mbps` (patch `0005`) |
| Priority | ATDECC band first ([`usb-net-priority.sh`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/usb-net-priority.sh)) | the same |
| Ethernet control bridge | [`control-relay.sh`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/control-relay.sh) on usb0 | the same |

Both functions get the same Microsoft OS descriptors: the OS 1.0 string and the OS 2.0 set in the BOS, vendor code `0xbc`, USB version 2.10.

RNDIS goes first in the configuration, interfaces 0 and 1, the order Windows expects of a composite device with RNDIS. NCM keeps the audio first.

The cap is the kernel's: [patch `0005`](../../res/tdm8-pb2/ncm-patches/0005-usb-gadget-f_rndis-pace-bulk-requests.patch) gives RNDIS the `bulk_mbps` attribute NCM has. `u_ether` then paces both alike, one request in flight each way.

The kernel configuration keeps `CONFIG_USB_CONFIGFS_RNDIS=y` ([`pb2_linux_defconfig`](../../res/pb2_linux_defconfig)), so RNDIS needs no other image.

## Select RNDIS

Add one line to the owner's settings and reboot. The gadget is built once per boot, from [`tdm8-uac2.sh`](../../br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh).

```sh
ssh TARGET
echo TDM8_NET_FUNCTION=rndis >> /data/etc/avb/local.env
reboot
```

Back to NCM: delete that line and reboot.

```sh
ssh TARGET
sed -i '/^TDM8_NET_FUNCTION=rndis$/d' /data/etc/avb/local.env
reboot
```

Check the spelling. Any value other than `ecm`, `ncm` or `rndis` stops the whole gadget at boot, audio included, with `unsupported TDM8_NET_FUNCTION` in the log.

Reach the board over Ethernet to correct it.

`TDM8_NCM_BULK_MBPS`, 1 to 50, sets the cap for either function. [Owner provisioning](../owner-provisioning.md) describes `local.env`.

## Host test

[`test-net-function.py`](../../validation/usb-ncm/test-net-function.py) runs the gadget builder against a fake configfs, without a board. It dumps the tree for NCM, RNDIS and ECM.

```sh
python3 validation/usb-ncm/test-net-function.py --out NEWDIR
```

Each dump must match its fixture in [`validation/usb-ncm/fixtures`](../../validation/usb-ncm/fixtures). The NCM and ECM fixtures were taken from the builder before RNDIS existed.

A change to the default gadget's tree fails the test. `validation/usb-ncm/selftest.sh` runs it, and local CI runs that.

## Windows 10 and 11 manual check

Before you start:

- Run this procedure once on Windows 10 and once on Windows 11.

- Record privately: the Windows edition and build, the laptop USB port used, and the image version on the board. Never in a public file.

   Run this command to get the edition and build:

   ```powershell
   winver
   ```

- Check that the in-box driver exists. Run this command:

   ```powershell
   Select-String -Path C:\Windows\INF\rndiscmp.inf -Pattern 'MS_COMP_RNDIS'
   ```

   It must print at least one line. If no line: OS limit, stop and record it. Never install a driver to turn it into a pass.

- No custom INF or driver package is part of the check.

- Have Npcap, an AVDECC controller and iperf3 for Windows on the laptop, and an Ethernet path to the board for ssh.

1. Select RNDIS on the board, over ssh on Ethernet:

   ```sh
   ssh TARGET
   echo TDM8_NET_FUNCTION=rndis >> /data/etc/avb/local.env
   reboot
   ```

   The gadget is built once per boot. A misspelled value stops it: see [Select RNDIS](#select-rndis).

2. After the board boots, check the board side over ssh on Ethernet.

   Check the gadget functions:

   ```sh
   ls /sys/kernel/config/usb_gadget/g/functions
   ```

   The list must show rndis.usb0 and uac2.0. There must be no ncm.usb0.

   Check the cap:

   ```sh
   cat /sys/kernel/config/usb_gadget/g/functions/rndis.usb0/bulk_mbps
   ```

   It must print 50.

   Check the compatible ID Windows reads:

   ```sh
   cd /sys/kernel/config/usb_gadget/g/functions/rndis.usb0/os_desc/interface.rndis
   cat compatible_id sub_compatible_id
   ```

   It must print RNDIS, then 5162001.

   Check the qdisc:

   ```sh
   tc qdisc show dev usb0
   ```

   It must show `qdisc prio 51:` with `bands 2`, as with NCM.

3. Plug the laptop.

   Device Manager under Network adapters must show Remote NDIS Compatible Device. Localized names may differ. There must be no warning sign.

   The adapter under Other devices without a driver is a failure: save its Compatible Ids and stop.

   Open Properties, then Details. Compatible Ids must contain `USB\MS_COMP_RNDIS&MS_SUBCOMP_5162001`.

   The Inf name must be rndiscmp.inf. On the Driver tab, the provider must be Microsoft.

   Save screenshots and the matching part of `C:\Windows\INF\setupapi.dev.log`.

4. Check that audio still works.

   The Sound control panel must list the board's input and output.

   In Device Manager, open Sound, video and game controllers. The driver must be usbaudio2.sys.

   Windows may list audio as a new device the first time, because RNDIS now takes interfaces 0 and 1 and audio moved to 2..4.

   Set the default devices again if needed.

5. Check the link. Run this command:

   ```powershell
   Get-NetAdapter
   ```

   The adapter must show Up.

   On the board, `ip -6 addr show dev usb0` shows its `fe80::` address. Ping it with the adapter's `ifIndex` from `Get-NetAdapter`, or ping the provisioned IPv4 address:

   ```powershell
   ping <board fe80 address>%<ifIndex>
   ```

   Note any laptop setting you changed, so you can restore it.

6. Use AVDECC through the bridge.

   With Npcap installed, select this USB adapter in the AVDECC controller.

   The controller must discover the board's own entity and every remote entity on the Ethernet side.

   On a remote entity, read the descriptors, change one reversible control, and restore it.

7. While step 6 runs, check the bridge policy on the board side over ssh.

   Positive control first. Run:

   ```sh
   timeout 20 tcpdump -ni usb0 -c 5 'ether proto 0x22f0 and ether[14] = 0xfa'
   ```

   It must show ADP frames.

   Now the policy capture. Run:

   ```sh
   timeout 60 tcpdump -ni usb0 'ether proto 0x88f7 or ether proto 0x22ea or ether proto 0x88f5 or ether proto 0x88f6 or (ether proto 0x22f0 and ether[14] != 0xfa and ether[14] != 0xfb and ether[14] != 0xfc)'
   ```

   It must report 0 packets captured: no gPTP, no SRP/MRP, no AVTP stream, no MAAP.

8. Cap at 50 Mbit/s each way. On the board, start the iperf3 server:

   ```sh
   iperf3 -s
   ```

   The laptop runs the client for 30 seconds. Use any build of iperf3 for Windows:

   ```powershell
   iperf3 -c USB0_ADDRESS -t 30
   ```

   Then the other direction, board to laptop:

   ```powershell
   iperf3 -c USB0_ADDRESS -t 30 -R
   ```

   `USB0_ADDRESS` is the address you pinged in step 5. Stop the server with Ctrl+C afterwards.

   Both directions must stay at most 50 Mbit/s. During the run, the controller keeps the entities and a control change still answers (ATDECC first inside the cap).

9. Back to NCM. Remove the line from /data/etc/avb/local.env on the board and reboot:

   ```sh
   sed -i '/^TDM8_NET_FUNCTION=rndis$/d' /data/etc/avb/local.env
   reboot
   ```

   Device Manager shows the NCM adapter again, UsbNcm Host Device, on hosts that have UsbNcm.

Record the result privately: pass or fail for each step, for each Windows version.

## References

| Source |
|---|
| [Windows laptop acceptance for NCM](../../validation/usb-ncm/WINDOWS.md) |
| [USB control bridge](../control-relay.md) |
| [Traffic priority](../traffic-priority.md) |
| [Invariants](invariants.md) |
| [Microsoft OS 2.0 descriptors specification](https://learn.microsoft.com/en-us/windows-hardware/drivers/usbcon/microsoft-os-2-0-descriptors-specification) |
| Linux `Documentation/ABI/testing/configfs-usb-gadget-rndis` |
