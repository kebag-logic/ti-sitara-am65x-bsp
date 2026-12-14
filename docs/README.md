# Documentation

Commands run from the repository root by default. Code span paths are relative to it.

Historical guides keep prior measurements, limits and procedures. They do not show any connected device's current state.

## Start here

| You are | You want | Read |
|---|---|---|
| Integrator | build, invariants, porting to SK-AM62B-P1 | [Integrator guide](integrator/README.md) |
| Manager | the release page and the live numbers | [Manager guide](manager/README.md) |
| Developer | tracing, classic issues, offline tests | [Developer guide](developer/README.md) |
| Controller user | the USB loopback on a Talker stream | [The USB loopback as a Talker source](usb-loopback-map.md) |
| Developer | the embedded AVB bridge: design, open rulings, remaining work | [Embedded bridge](design/embedded-bridge.md) |
| Developer | the embedded bridge's gPTP on two ports: what is missing, an interface proposal, the order of work | [gPTP relay plan](design/embedded-bridge-gptp.md) |
| Anyone | what went wrong and how it was fixed | [Findings](findings/README.md) |
| Anyone | the projects this BSP builds on | [Related projects](related-projects.md) |

Diagram sources sit in [diagrams](diagrams/render.sh).

## Placeholders

Uppercase names in commands stand for values of your own setup; replace them before running a command.

| Placeholder | Stands for |
|---|---|
| `TARGET`, `BOARD` | an ssh host alias that reaches the board; `BOARD` is the variable the `build-tdm8-uac2*.sh` scripts read for their live-board phases (default `pb2`, `sk` or, for the MYIR board, `board`) |
| `JUMP_HOST` | an ssh jump host on the board's network |
| `ADDRESS` | the board's IPv4 address on the network you reach it through |
| `CONSOLE_HOST` | the machine the board's serial console USB cable is plugged into |
| `CAP_ADDRESS` | the PocketBeagle 2 Ethernet Cap's eth0 address |
| `ETH1_ADDRESS` | the MYIR board's eth1 address |
| `USB0_ADDRESS` | the board's address on the USB gadget network link usb0 |
| `USER1@HOST1` and `USER2@HOST2` | the public keys allowed to log in as root |
| `KERNEL_DIR` | a Linux tree with the BSP's kernel patches applied |
| `FLEXPTP_DIR` | a clone of the flexPTP fork that holds the pinned revision |
| `NEWDIR` | a directory that does not exist yet, for test receipts |
| `X.Y.Z` | the release version from the VERSION file |
| `YOUR_KEY` | your RAUC signing key, a PEM file |
| `LOADER_DIR` | a directory holding the release's three pinned loaders, `tiboot3.bin`, `tispl.bin` and `u-boot.img` |

## Known gaps

| Area | Gap | What to do |
|---|---|---|
| Historical guides | they disagree on kernels, console ports and firmware-update readiness | verify configuration and recovery paths first |
| AVB guide | it describes unsigned GP artifacts; the silicon guide records signed ones | follow the silicon guide's artifact checks |
| Version claims | kept as historical records; no image rebuilt, no hardware revalidated | treat them as history |

| Illustration | Shows | Status |
|---|---|---|
| [SRAM layout](assets/sram_layout_R5.png) | AM64 SDK 08.00 R5 SPL SRAM, with an SDK 08.01 TF-A relocation note | historical; not an AM62x memory map |
