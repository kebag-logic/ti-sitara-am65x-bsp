# Linux hosts

The board's USB network is CDC-NCM. Linux binds the in-box `cdc_ncm` driver.

Without the kit, a NetworkManager computer handles it like a wired port, and ping to the board stops after a few minutes (troubleshooting, cause 1).

The kit is in `host/linux/`. It changes nothing on the board.

## The host kit

| File | Installed as | Does |
|---|---|---|
| `70-bosphorus-usb.rules` | `/etc/udev/rules.d/` | names our gadget's interface "bosphorus"; sets `BOSPHORUS_USB=1`; tells NetworkManager its automatic profile is link-local only |
| `bosphorus-usb.nmconnection.in` | `/etc/NetworkManager/system-connections/` as `bosphorus-usb-<MAC>.nmconnection` (mode 0600) | one profile per enrolled board, tied to its MAC and the USB network drivers: IPv4 off, IPv6 link-local only, no DHCP, no router advertisements, never a default route |
| `70-bosphorus-usb.network` | `/etc/systemd/network/` | the same for systemd-networkd, for every device with `BOSPHORUS_USB=1`; installed only when NetworkManager is not running |
| `install.sh` | - | installs the above for the manager that runs; `--board`, `--enroll`, `--uninstall`, `--root DIR` for a package (profiles only with `--enroll`) |
| `check.sh` | - | read-only: lists each board, its interface, its address and the computer's state; `--list` for scripts |

Only a USB device with vendor `1d6b`, product `0104` and manufacturer `Kebag-Logic` matches. The rule sets `BOSPHORUS_USB=1` on it.

Profiles are tied to the verified board (by its MAC or `BOSPHORUS_USB`), never by name, so an interface merely named `bosphorus` is not configured. Other adapters keep their existing handling.

## Install

Run from a checkout of this repository, with the board plugged in: `install.sh` enrols every board plugged in at install time.

```sh
sudo host/linux/install.sh
```

A board plugged in later: run `sudo host/linux/install.sh --enroll`.

Enrolment warns when the computer changed the board's MAC (a cloned or random address): the profile follows the MAC it saw.

Until then, NetworkManager's automatic profile serves it, link-local only: IPv6 and also IPv4 (`169.254.x.x`). The enrolled profile gives IPv6 only.

Then unplug and replug the board's USB cable, or reboot the board. The interface comes back as `bosphorus`.

Then run `host/linux/check.sh`; add `--ping` to send one echo request.

Several boards: the generic name fits one board; a second board keeps its kernel name. Each `--board` line takes that board's own serial, which `check.sh` prints:

```sh
sudo host/linux/install.sh --board bosphorus-a USB_SERIAL
sudo host/linux/install.sh --board bosphorus-b USB_SERIAL
```

Names are `bosphorus-` plus 1 to 5 lowercase letters or digits. Replug the board after naming it. `USB_SERIAL` is a placeholder; see [README placeholders](README.md#placeholders).

Remove: `sudo host/linux/install.sh --uninstall`

It removes only the profiles enrolment wrote, recognised by file name and uuid. Hand-made profiles stay, even with a similar name.

## Which profile is active

NetworkManager picks one profile per device. Check which one:

```sh
nmcli -f name,device,autoconnect-priority connection show
nmcli -g general.connection device show bosphorus
```

Competing older hand-made profiles for the same board, bound to its MAC or name, should be deleted or given lower priority.

On systemd-networkd, `networkctl status bosphorus` shows the `.network` file in use; an earlier-sorting file for the same device wins.

## The board's address

- The board's USB MAC ends in `:00`, the computer's in `:01`. Both derive from the SoC identifier and survive updates.
- The board's link-local address is a modified EUI-64 of its MAC: `fe80::xxxx:xxff:fexx:xx00`; the computer's is `fe80::xxxx:xxff:fexx:xx01`.
- `check.sh` prints the board's address, inferred from the default MAC pair; an owner can set the MACs apart.
- Confirm with `ip -6 neigh show dev bosphorus` after a ping, or on the board `ip -6 addr show dev usb0`.
- Only the board's `usb0` IPv6 link-local address answers over USB; its `eth0` link-local address appears on the USB link (the relay copies `eth0` traffic) but never answers there.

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

Observed on a test computer (NetworkManager 1.58): it retried four times in about three minutes, then waited five minutes. Ping worked, then failed, repeatedly.

Errors "Network is unreachable" or "Cannot assign requested address" point here; silent timeouts do not.

Confirm (at a moment ping fails):

```sh
ip -6 addr show dev bosphorus
nmcli device status
journalctl -u NetworkManager -b | grep -E 'bosphorus|ip-config-unavailable'
```

No `fe80::` address on the interface means this cause. Fix: the kit.

The fixes are host-side; a 10-minute idle ping and reconnect measurements on boards are still pending.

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

Windows 10 and 11: see the Windows notes, coming.
