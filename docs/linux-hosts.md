# Linux hosts

The board's USB network is CDC-NCM. Linux binds the in-box `cdc_ncm` driver.

Without the kit, a NetworkManager computer handles it like a wired port, and ping to the board stops after a few minutes (troubleshooting, cause 1).

The kit is in `host/linux/`. It changes nothing on the board.

## The host kit

| File | Installed as | Does |
|---|---|---|
| `70-bosphorus-usb.rules` | `/etc/udev/rules.d/` | names our gadget's interface "bosphorus"; tells NetworkManager its automatic profile is link-local only |
| `bosphorus-usb.nmconnection` | `/etc/NetworkManager/system-connections/` (mode 0600) | IPv4 off, IPv6 link-local only, no DHCP, no router advertisements, never a default route |
| `70-bosphorus-usb.network` | `/etc/systemd/network/` | the same for systemd-networkd |
| `install.sh` | - | installs the above for the managers that run; `--board`, `--uninstall`, `--root DIR` for a package |
| `check.sh` | - | read-only: lists each board, its interface, its address and the computer's state |

Only a USB device with vendor `1d6b`, product `0104` and manufacturer `Kebag-Logic` matches.

Other boards use `1d6b:0104` too; without our manufacturer string, they never match. Every other network adapter is untouched.

## Install

Run from a checkout of this repository:

```sh
sudo host/linux/install.sh
```

Then unplug and replug the board's USB cable, or reboot the board. The interface comes back as `bosphorus`.

Then run `host/linux/check.sh`; add `--ping` to send one echo request.

Several boards: the generic name fits one board; a second board keeps its kernel name. Name each board by its USB serial number, which `check.sh` prints:

```sh
sudo host/linux/install.sh --board bosphorus-a USB_SERIAL
```

Names are `bosphorus-` plus 1 to 5 lowercase letters or digits. Replug the board after naming it. `USB_SERIAL` is a placeholder; see [README placeholders](README.md#placeholders).

Remove: `sudo host/linux/install.sh --uninstall`

## The board's address

- The board's USB MAC ends in `:00`, the computer's in `:01`. Both derive from the SoC identifier and survive updates.
- The board's link-local address is a modified EUI-64 of its MAC: `fe80::xxxx:xxff:fexx:xx00`; the computer's is `fe80::xxxx:xxff:fexx:xx01`. `check.sh` prints the board's.
- Only this address answers over USB. The board's `eth0` address also appears on the USB link (the relay copies `eth0` traffic) but never answers there.

A link-local address needs the interface:

```sh
ping -6 fe80::xxxx:xxff:fexx:xx00%bosphorus
```

No IPv4 unless the owner sets one (see [owner provisioning](owner-provisioning.md)). No mDNS name: the board runs no responder.

## An ssh alias

```text
Host bosphorus
    HostName fe80::xxxx:xxff:fexx:xx00%%bosphorus
    User root
```

`ssh_config` expands % tokens, so the zone separator is written `%%`. Then `ssh bosphorus` needs no address.

## Troubleshooting

When ping fails, check these causes in this order. The commands use the name `bosphorus`; use the name `check.sh` prints, such as `bosphorus-a` or a kernel name.

### 1. NetworkManager removed the link-local address

Without the kit, NetworkManager asks DHCP, gets no answer, and removes every address, including the IPv6 link-local.

It retries four times in about three minutes, then waits five minutes. Ping works, then fails, repeatedly.

Errors "Network is unreachable" or "Cannot assign requested address" point here; silent timeouts do not.

Confirm (at a moment ping fails):

```sh
ip -6 addr show dev bosphorus
nmcli device status
journalctl -u NetworkManager -b | grep -E 'bosphorus|ip-config-unavailable'
```

No `fe80::` address on the interface means this cause. Fix: the kit.

### 2. A new interface after each board reboot

Every board reboot, update included, removes the computer's interface and makes a new one. Manual settings are lost.

Without the kit, the name follows the USB port and can change. A ping started before keeps the old interface: start a fresh one.

Confirm:

```sh
ip -br link
udevadm info /sys/class/net/bosphorus
```

Run both before and after a board reboot; `ID_NET_NAME` in the output shows the port-derived name.

### 3. The address pinged is the board's eth0 address

The neighbour entry for the `eth0` address shows `FAILED`. Use the address `check.sh` prints.

Confirm:

```sh
ip -6 neigh show dev bosphorus
```

### 4. Settings from the Ethernet network through the relay

Router advertisements and DHCP from the board's Ethernet network reach the computer through the [control relay](control-relay.md).

Without the kit, the computer can take an address and a default route over USB.

Confirm:

```sh
ip -6 route show dev bosphorus
ip -4 addr show dev bosphorus
```

### 5. Address still tentative, duplicate, or no neighbour answer

The address may stay `tentative` or `dadfailed`; the neighbour may stay `INCOMPLETE` or `FAILED`.

Confirm:

```sh
ip -6 addr show dev bosphorus
ip -6 neigh show dev bosphorus
```

### 6. Heavy USB traffic

Ping shares the USB link's second band with file copies. Under load it can be late or lost, and recovers when the load ends.

Confirm, on the board:

```sh
tc -s qdisc show dev usb0
```

### 7. The board side

On the board, read-only:

```sh
cat /sys/class/net/usb0/ifindex
ip -6 addr show dev usb0
logread | grep control-relay
```

Expect one "attached to it again" line per USB reconnect.

## Other computers

Windows: see [Windows hosts](windows-hosts.md).
