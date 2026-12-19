# Documentation

[Start by role](../README.md#where-do-i-start). Run commands from the repository root unless a guide says otherwise.

[Findings](findings/README.md) explain past failures. [Linux hosts](linux-hosts.md) sets up the USB host. [Related projects](related-projects.md) lists dependencies. [Diagram sources](diagrams/render.sh) accompany the guides.

## Placeholders

Uppercase names in commands stand for values of your own setup; replace them before running a command.

| Placeholder | Stands for |
|---|---|
| `BOARD` | an ssh host alias that reaches the board; `BOARD` is the variable the `build-tdm8-uac2*.sh` scripts read for their live-board phases (default `pb2`, `sk` or, for the MYIR board, `board`) |
| `TARGET` | another ssh host alias for the board, in a command that names it directly |
| `USB0_ADDRESS` | the board's address on the USB gadget network link usb0 |
| `KERNEL_DIR` | a Linux tree with the BSP's kernel patches applied |
| `FLEXPTP_DIR` | a clone of the flexPTP fork that holds the pinned revision |
| `USB_SERIAL` | the board's USB serial number, as `host/linux/check.sh` prints it |
| `NEWDIR` | a directory that does not exist yet, for test receipts |
| `X.Y.Z` | the release version from the VERSION file |
| `YOUR_KEY` | your RAUC signing key, a PEM file |
| `PR_NUMBER` | the number of the pull request under test |
| `LOADER_DIR` | a directory holding the release's three pinned loaders, `tiboot3.bin`, `tispl.bin` and `u-boot.img` |
