# PocketBeagle 2 + Kebag-Logic Ethernet Cap (rev B)

Use the [PB2 release card](../FLASH.md). Its [boot script](../../res/ab/pb2-boot.cmd.in) selects the Ethernet Cap tree.

The cap shares P1.02, P1.04, P2.01 and P2.03 with [McASP0](../audio/tdm8-pb2.md). Remove the cap before wiring TDM8.

## Header pins

Read from the cap's PCB pad nets (`U1` pad *k* = P1.*k*, pad 36+*k* = P2.*k*)
and checked against the PocketBeagle 2 SRM §4.2 tables:

| Header | Cap net | Ball | Pad | Mux | Function | Partner ball (parked) |
|---|---|---|---|---|---|---|
| P1.02 | `RGMII_TX_CTRL` | AA19 | `0x164` | 0 | `RGMII2_TX_CTL` | E18 `0x1a0` GPIO1_10 |
| P1.04 | `RGMII_TD0` | Y18 | `0x16c` | 0 | `RGMII2_TD0` | D20 `0x1a8` GPIO1_12 |
| P2.31 | `RGMII_TD1` | AA18 | `0x170` | 0 | `RGMII2_TD1` | A13 `0x1b4` GPIO1_15 |
| P2.10 | `RGMII_TD2` | AD21 | `0x174` | 0 | `RGMII2_TD2` | — |
| P2.19 | `RGMII_TD3` | AC20 | `0x178` | 0 | `RGMII2_TD3` | — |
| P1.35 | `RGMII_TX_CLK` | AE21 | `0x168` | 0 | `RGMII2_TXC` | — |
| P1.19 | `RGMII_RX_CTRL` | AD22 | `0x17c` | 0 | `RGMII2_RX_CTL` | (AIN0) |
| P1.27 | `RGMII_RD0` | AE23 | `0x184` | 0 | `RGMII2_RD0` | (AIN4) |
| P1.25 | `RGMII_RD1` | AB20 | `0x188` | 0 | `RGMII2_RD1` | (AIN3) |
| P1.23 | `RGMII_RD2` | AC21 | `0x18c` | 0 | `RGMII2_RD2` | (AIN2) |
| P1.21 | `RGMII_RD3` | AE22 | `0x190` | 0 | `RGMII2_RD3` | (AIN1) |
| P1.34 | `RGMII_RX_CLK` | AD23 | `0x180` | 0 | `RGMII2_RXC` | — |
| P2.01 | `MDIO_MDC` | AD24 | `0x160` | 0 | `MDIO0_MDC` | B20 `0x1a4` GPIO1_11 |
| P2.03 | `MDIO_DIO` | AB22 | `0x15c` | 0 | `MDIO0_MDIO` | B18 `0x19c` GPIO1_9 |
| P1.08 | `RESET_N` | A20 | `0x1b0` | 7 | `GPIO1_14`, PHY reset | — |
| P1.06 | `INT_PWDN_N` | E19 | `0x1ac` | 7 | `GPIO1_13`, input | AD18 `0x140` GPIO0_78 |
| P1.14, P2.23 | `VDD_3V3` | | | | feeds the cap | |

RGMII2 is in the PocketBeagle 2's 3.3 V `VDDSHV2` domain, which matches the PHY's 3.3 V VDDIO.

Every other P1/P2 pin passes straight through to the cap's stacking headers (J2/J3) and is left exactly as the stock tree has it.

See the [Ethernet Cap DTS](../../res/tdm8-pb2/k3-am62-pocketbeagle2-ethcap.dts) for PHY timing, reset and pin configuration. Check [link policy](../link-policy.md) after startup.

## Bring-up and fault isolation

Check `cat /proc/device-tree/model` for the cap and `dmesg | grep -iE 'cpsw|mdio|dp83867|eth0'` for the DP83867 at address 0. Check `ethtool eth0` for 1000 Mb/s full duplex.

On an isolated bench with audio stopped, record `ethtool -S eth0` before and after each load. Start `iperf3 -s` on the board. Stop the server after both tests.

On the peer, substitute the board address for `HOST`. Run `iperf3 -c HOST -t 30` and then `iperf3 -c HOST -t 30 -R`. Compare CRC, alignment, error and drop counts.

| Symptom | Check |
|---|---|
| No `eth0` | Confirm the loaded DT selects the cap and enables CPSW port 2. |
| No PHY attachment or MDIO response | Check P2.01 and P2.03 seating, reset on P1.08 and address straps. A declared PHY ID can precede a successful bus read. |
| Link but no traffic, or CRC errors rising at gigabit | Check RGMII timing and wiring. The rev B DTS sets `ti,rx-internal-delay` to 1.75 ns. Compare adjacent 0.25 ns steps only on a bench build. |
| Only 100 Mb/s | Check all four cable pairs and peer advertisements. Check [link policy](../link-policy.md) before expecting AVB startup. |
| `Use random MAC address` | Check the eFuse read and the address supplied to `cpsw_port2` by the loader and DT. Confirm stable identity across boots. |
| `ethtool -T eth0` lacks a PTP hardware clock | Check `CONFIG_TI_K3_AM65_CPTS` in the running kernel and CPTS probe messages. |
