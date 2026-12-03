# Owner provisioning

Persistent owner configuration lives under `/data`. It survives A/B updates. Public images contain no deployed configuration or keys.

## Identity

At boot, `/data/etc/avb/local.env` overrides generated defaults. Missing identity fields derive deterministically from the SoC's immutable Ethernet MAC eFuse.

The source is `linux/arch/arm64/boot/dts/ti/k3-am62-wakeup.dtsi:11-17,30-32`: registers `0x43000200` and `0x43000204`.

`linux/drivers/net/ethernet/ti/am65-cpsw-nuss.c:3731-3753` reads the same registers. These hardware values are read at runtime and never shipped.

A SHA-256 hash supplies a short serial and two distinct, locally administered unicast USB MACs. The journal path contains the derived identifier.

First boot writes a missing local.env once. Existing owner files remain unchanged. Unwritable persistent storage uses derived runtime values and temporary SSH keys.

Supported identity overrides are `TDM8_SERIAL`, `TDM8_ECM_DEV_ADDR`, `TDM8_ECM_HOST_ADDR`, and `AVB_JOURNAL`.

For optional USB SSH access, add `TDM8_USB0_IP='198.51.100.2/24'` to local.env and configure the host in that subnet. Choose addresses appropriate to your network.

AVDECC uses Ethernet frames directly and does not require IP. Ethernet DHCP is the default administration route.

## SSH and network

SSH host keys are generated under `/data/etc/ssh` and linked into the active root filesystem. Password login remains available.

Using the console or mounted SD data partition, create `/data/etc/ssh/authorized_keys` with your public key. Set directory permissions to 0700 and file permissions to 0600.

The image contains no authorized_keys file. Existing private host keys can be provisioned into the same directory before an update.

Put a complete interfaces configuration in `/data/etc/network/interfaces.d/local` to override networking. Put a hostname such as `bosphorus-studio` in `/data/etc/hostname`.

Provision each board separately. Never distribute a populated persistent partition as a public release asset.
