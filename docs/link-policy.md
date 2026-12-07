# Ethernet link policy

The bridge neither sends nor honors PAUSE frames. EEE is disabled. Advertise the supported link speeds without flow control.

The device tree contains `eee-broken-100tx` and `eee-broken-1000t` on the DP83867 PHY. The build checks these properties in the compiled device tree.

`res/tdm8-pb2/check-ethcap-dtb.sh` rejects a missing property or wrong PHY. `validation/pb2-tsn/test-linkpol-dt.py` includes negative fixtures.

On the ethcap boot, S05avb-link installs the strict TX layout, opens eth0 held, and programs RX rules while the PHY trains.

With an automatic static IPv4 or DHCP profile, S40 adds the IP configuration to the prepared port.

Profiles with custom pre-up commands or MAC settings retain their ifup order.

The shaper programs the attached PHY.

At attach the PHY can briefly advertise PAUSE.

Its steady-state advertisement must have both PAUSE bits clear and EEE disabled.

S95avb checks the local PHY registers before starting the stack.

A failed read or a failed policy check takes eth0 down.

If the check fails after an early start, S95 stops the bridge and gPTP before S99bootgood checks the slot.

With no carrier the local checks still run, and the USB gadget and controller endpoint can start.

Run `avb-link.sh check` with carrier to collect the partner registers as well.

`milan-phyreg` reads Clause 22 and indirect MMD registers. It checks for interference with PHY-driver accesses and rejects inconsistent reads.

Do not change link settings while collecting register evidence. Capture PAUSE counters before and after traffic when validating a peer.

PAUSE uses EtherType `0x8808`, opcode `0x0001`. Priority flow control uses opcode `0x0101`; neither is enabled by this release.
