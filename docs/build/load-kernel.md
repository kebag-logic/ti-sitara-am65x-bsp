# Load the kernel from the command line

Historical guide: versions, deployment state, and validation claims below describe the original setup. Recheck them against your checkout and hardware before use.

Run repository commands from the repository root. Replace [uppercase placeholders](../README.md#placeholders) with your own configuration; recorded observations are not new validation.

```text
fatload mmc 1:1 0x88000000 uImage
fatload mmc 1:1 0x89000000 k3-am62-pocketbeagle2.dtb

setenv bootargs ....
bootm 0x88000000 - 0x89000000
```
