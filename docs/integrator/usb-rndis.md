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
| Priority | ATDECC band first ([`usb-net-priority.sh`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/usb-net-priority.sh)), usb0 with `tso_max_segs 1` | the same |
| Ethernet control bridge | [`control-relay.sh`](../../br2-external/board/bb-pocketbeagle2/rootfs-overlay/usr/sbin/control-relay.sh) on usb0: never gPTP, SRP, AVTP or MAAP | the same |

Both functions get the same Microsoft OS descriptors: the OS 1.0 string and the OS 2.0 set in the BOS, vendor code `0xbc`, USB version 2.10.

The OS 2.0 set names the only configuration by its index, 0, as Windows reads it: [patch `0006`](../../res/tdm8-pb2/ncm-patches/0006-usb-gadget-ms-os-20-configuration-index.patch). Before it, Windows could skip the set and miss the compatible ID.

RNDIS goes first in the configuration, interfaces 0 and 1, the order Windows expects of a composite device with RNDIS. NCM keeps the audio first.

The cap is the kernel's: [patch `0005`](../../res/tdm8-pb2/ncm-patches/0005-usb-gadget-f_rndis-pace-bulk-requests.patch) gives RNDIS the `bulk_mbps` attribute NCM has. `u_ether` then paces both alike, one request in flight each way.

The same patch registers usb0 with `tso_max_segs 1`, as NCM's does. `sch_prio` then splits a GSO train into its band at enqueue, so ATDECC never waits behind one.

The bridge's policy is its own, unchanged: the [USB control bridge](../control-relay.md) page lists what crosses. It works on usb0 whichever function makes it.

The kernel fragment [`kl-pb2-am62.config`](../../res/kl-pb2-am62.config) pins `CONFIG_USB_CONFIGFS_RNDIS=y` beside NCM. `build-tdm8-uac2-pb2.sh config` merges it over the board's configuration or arm64 defconfig.

## Select RNDIS

Write the selection to `/data/etc/avb/usb-net.env` and reboot. The gadget is built once per boot, from [`tdm8-uac2.sh`](../../br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh).

```sh
ssh TARGET
echo TDM8_NET_FUNCTION=rndis > /data/etc/avb/usb-net.env
reboot
```

Back to NCM: remove the file and reboot.

```sh
ssh TARGET
rm /data/etc/avb/usb-net.env
reboot
```

Use that file, never `local.env`. Both slots read `local.env`, and an image from before RNDIS refuses the value: after a fallback to it, the board would have no USB gadget, audio included.

An image from before RNDIS never reads `usb-net.env`, so a fallback to it keeps NCM and its gadget.

Check the spelling. An empty value, or any value other than `ecm`, `ncm` or `rndis`, stops the whole gadget at boot, audio included. The serial console shows `unsupported TDM8_NET_FUNCTION`.

Reach the board over Ethernet to correct it. There, `/run/rcS.failures` names the gadget script that failed, and this shows the value it read:

```sh
sh -c '. /data/etc/avb/usb-net.env; echo "[$TDM8_NET_FUNCTION]"'
```

Never select `ecm` on this board: ECM has no cap, no priority bands and no Microsoft OS descriptors.

`TDM8_NCM_BULK_MBPS` in `local.env`, 1 to 50, sets the cap for either function. [Owner provisioning](../owner-provisioning.md) describes `local.env`.

## Host test

[`test-net-function.py`](../../validation/usb-ncm/test-net-function.py) runs the gadget builder against a fake configfs, without a board. It dumps the tree for NCM, RNDIS and ECM.

```sh
python3 validation/usb-ncm/test-net-function.py --out NEWDIR
```

Each dump must match its fixture in [`validation/usb-ncm/fixtures`](../../validation/usb-ncm/fixtures). The NCM and ECM fixtures were taken from the builder before RNDIS existed.

A change to the default gadget's tree fails the test. So does an empty value that binds a gadget.

The test also runs the builder from before RNDIS, taken from git history, on the same owner files. It must keep NCM.

[`test-paced-functions.py`](../../validation/usb-ncm/test-paced-functions.py) reads the patched kernel. Each paced function must register usb0 with `tso_max_segs 1`. `validation/usb-ncm/selftest.sh` runs both, and local CI runs that.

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

- Have the board's Ethernet network active: a gPTP peer, an SRP talker and listener with a running stream, a remote AVDECC entity.

   A class with no traffic there stays untested in step 8.

1. Select RNDIS on the board, over ssh on Ethernet:

   ```sh
   ssh TARGET
   echo TDM8_NET_FUNCTION=rndis > /data/etc/avb/usb-net.env
   reboot
   ```

   The gadget is built once per boot. A misspelled value stops it: see [Select RNDIS](#select-rndis).

2. After the board boots, check the board side over ssh on Ethernet.

   Check the gadget functions:

   ```sh
   ls /sys/kernel/config/usb_gadget/g/functions
   ```

   The list must show rndis.usb0 and uac2.0. There must be no ncm.usb0.

   Check the cap and the GSO limit:

   ```sh
   cat /sys/kernel/config/usb_gadget/g/functions/rndis.usb0/bulk_mbps
   ip -d link show usb0 | grep -o 'tso_max_segs [0-9]*'
   ```

   They must print 50, then `tso_max_segs 1`, as with NCM.

   Check the compatible ID Windows reads. configfs pads each value with NUL bytes:

   ```sh
   cd /sys/kernel/config/usb_gadget/g/functions/rndis.usb0/os_desc/interface.rndis
   tr -s '\0' '\n' < compatible_id
   tr -s '\0' '\n' < sub_compatible_id
   ```

   They must print RNDIS, then 5162001.

   Check the qdisc:

   ```sh
   tc qdisc show dev usb0
   ```

   It must show `qdisc prio 51:` with `bands 2`, as with NCM.

3. Plug the laptop.

   Device Manager under Network adapters must show Remote NDIS Compatible Device. Localized names may differ. There must be no warning sign.

   Open Properties, then Details. Compatible Ids must contain `USB\MS_COMP_RNDIS&MS_SUBCOMP_5162001`.

   The Inf name must be rndiscmp.inf. On the Driver tab, the provider must be Microsoft.

   Save screenshots and the matching part of `C:\Windows\INF\setupapi.dev.log`.

   A laptop that saw the board with NCM may keep the old binding: a warning sign, Code 10, or the adapter under Other devices.

   Then, once: choose View, Devices by connection, show hidden devices. Uninstall the board's USB Composite Device, unplug, plug again. Record that this was needed.

   Still no driver after that is a failure: save the Compatible Ids and stop.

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

7. Check the board's entity without an Ethernet link.

   Unplug the board's RJ45 cable; keep USB plugged. Restart discovery in the controller, or close and reopen it, so no cached entity remains.

   The board's own entity must appear over USB, and its descriptors must read.

   Plug the RJ45 cable back and reopen ssh. The controller must find the remote entities again, and a remote control change must work.

8. Check what crosses the bridge, both ways, while the controller works as in step 6. On the board, capture 60 s in four files, each with its log:

   ```sh
   ssh TARGET
   for c in "eth0 in" "eth0 out" "usb0 in" "usb0 out"; do
       set -- $c
       avb-management.sh exec timeout 60 tcpdump -ni "$1" -Q "$2" -s 96 -w "/tmp/$1-$2.pcap" 2> "/tmp/$1-$2.log" &
   done
   wait
   ```

   Check that each capture is whole:

   ```sh
   for f in eth0-in eth0-out usb0-in usb0-out; do
       if grep -q '^0 packets dropped by kernel' "/tmp/$f.log" && ! grep -q 'dropped by interface' "/tmp/$f.log" &&
           tcpdump -r "/tmp/$f.pcap" -c 1 > /dev/null 2>&1; then echo "$f: whole"; else echo "$f: capture again"; fi
   done
   ```

   Every line must say whole. Otherwise capture all four again: a capture that dropped packets proves nothing.

   Then count each class the bridge must never carry, untagged and behind one or two VLAN tags, 0x8100 or 0x88a8 each:

   ```sh
   cls() { # <class> <tags>: a filter for one class behind 0, 1 or 2 VLAN tags
       t=$((12 + 4 * $2)) s=$((14 + 4 * $2))
       case $2 in
       0) tags= ;;
       1) tags='(ether[12:2] = 0x8100 or ether[12:2] = 0x88a8) and ' ;;
       2) tags='(ether[12:2] = 0x8100 or ether[12:2] = 0x88a8) and (ether[16:2] = 0x8100 or ether[16:2] = 0x88a8) and ' ;;
       esac
       case $1 in
       gptp) echo "${tags}ether[$t:2] = 0x88f7" ;;
       msrp) echo "${tags}ether[$t:2] = 0x22ea" ;;
       mvrp) echo "${tags}ether[$t:2] = 0x88f5" ;;
       mmrp) echo "${tags}ether[$t:2] = 0x88f6" ;;
       maap) echo "${tags}ether[$t:2] = 0x22f0 and ether[$s] = 0xfe" ;;
       avtp) echo "${tags}ether[$t:2] = 0x22f0 and ether[$s] != 0xfa and ether[$s] != 0xfb and ether[$s] != 0xfc and ether[$s] != 0xfe" ;;
       esac
   }
   n() { # <capture> <filter>: the packets that match, one timestamped line each
       tcpdump -ttnr "/tmp/$1.pcap" "$2" > /tmp/match.txt 2> /dev/null || { echo unreadable; return; }
       grep -c '^[0-9]' /tmp/match.txt
   }
   host=$(cat /sys/kernel/config/usb_gadget/g/functions/rndis.usb0/host_addr)
   for c in gptp msrp mvrp mmrp maap avtp; do
       for d in 0 1 2; do
           f=$(cls $c $d)
           echo "$c tags $d: eth0-in $(n eth0-in "$f") usb0-out $(n usb0-out "$f")" \
                "usb0-in $(n usb0-in "$f") eth0-out $(n eth0-out "ether src $host and ($f)")"
       done
   done
   ```

   `avtp` is every AVTP subtype but ATDECC's three and MAAP. `n` counts packets, not lines: tcpdump prints an unknown frame over several lines.

   `usb0-out` must be 0 on every line: nothing of these classes reaches the laptop. `eth0-in` is the source: a line where it is 0 is untested toward the laptop.

   The `avtp` lines may read 0 on `eth0-in`. The streams the board listens to reach its listeners over AF_XDP (`AVB_XSK` in `avb.env`), before tcpdump and the bridge.

   Only other streams count there. With none, record those lines as untested.

   `eth0-out` counts only frames with the laptop's source address, the bridge's copies. It must be 0 on every line.

   `usb0-in` is that direction's source. The laptop rarely sends these classes, so record such lines as untested.

   A line that says unreadable fails: capture again.

   Then the ATDECC that must cross, each way:

   ```sh
   own="not ether src $(cat /sys/class/net/usb0/address) and not ether src $(cat /sys/class/net/eth0/address)"
   atdecc='ether[12:2] = 0x22f0 and ether[14] >= 0xfa and ether[14] <= 0xfc'
   echo "remote entities to the laptop: $(n usb0-out "$atdecc and $own")"
   echo "laptop to Ethernet: $(n eth0-out "$atdecc and ether src $host")"
   ```

   Both must be above 0. Keep the four captures, their logs and the printed lines with the result.

9. Check the cap and the priority under load. On the board, start the iperf3 server in the bulk group:

   ```sh
   ssh TARGET
   avb-management.sh exec iperf3 -s
   ```

   On the laptop, run the client for 30 seconds each way:

   ```powershell
   iperf3 -c USB0_ADDRESS -t 30
   iperf3 -c USB0_ADDRESS -t 30 -R
   ```

   `USB0_ADDRESS` is the address you pinged in step 5. For an `fe80::` address, add `%<ifIndex>`. A build that refuses the scope needs a provisioned IPv4 address, `TDM8_USB0_IP` in `local.env`.

   With an IPv4 address, `Find-NetRoute -RemoteIPAddress USB0_ADDRESS` must name this adapter.

   Both directions must stay at most 50 Mbit/s.

   In a second ssh session, read the band counters just before the board to laptop run:

   ```sh
   tc -s qdisc show dev usb0
   ```

   During that run, change a control in the controller: it must answer at once. Read the counters again, then restore the control.

   Between the two reads, the sent packets of `qdisc pfifo 511:`, the ATDECC band, must grow, with `dropped 0`. Those of `qdisc pfifo 512:`, the bulk band, must grow too. Stop the server with Ctrl+C afterwards.

10. Back to NCM. Remove the file on the board and reboot:

    ```sh
    rm /data/etc/avb/usb-net.env
    reboot
    ```

    Device Manager shows the NCM adapter again, UsbNcm Host Device, on hosts that have UsbNcm. A stale binding is cleared as in step 3.

Record the result privately: pass, fail or untested for each step, for each Windows version.

## References

| Source |
|---|
| [Windows laptop acceptance for NCM](../../validation/usb-ncm/WINDOWS.md) |
| [USB control bridge](../control-relay.md) |
| [Traffic priority](../traffic-priority.md) |
| [Invariants](invariants.md) |
| [Microsoft OS 2.0 descriptors specification](https://learn.microsoft.com/en-us/windows-hardware/drivers/usbcon/microsoft-os-2-0-descriptors-specification) |
| Linux `Documentation/ABI/testing/configfs-usb-gadget-rndis` |
