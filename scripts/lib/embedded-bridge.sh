# The embedded AVB bridge's build steps (docs/design/embedded-bridge.md), for
# build-tdm8-uac2-pb2.sh, which defines HERE, KSRC, SK_OUTDIR, M, the kernel's
# make, config_merge and config_require.
#
# Every step runs only with EMBEDDED_BRIDGE=1. Unset, empty or 0, each returns
# at once: the release uses its normal inputs and version identity.

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT

# bridge_enabled: true with EMBEDDED_BRIDGE=1, false with 0, empty or unset.
# Any other value stops the build: no spelling is taken for a yes or a no.
bridge_enabled() {
	case "${EMBEDDED_BRIDGE:-0}" in
	0) return 1 ;;
	1) return 0 ;;
	*) echo "EMBEDDED_BRIDGE=$EMBEDDED_BRIDGE: not 0 or 1" >&2; exit 1 ;;
	esac
}

# Kernel phases and the rootfs post-build hook must select the same variant.
# $1 is the BSP root. An explicit KSRC also gets a private sibling tree.
bridge_paths() {
	BUILD_ROOT=$1
	KERNEL_TREE=${KSRC:-$1/linux}
	ROOTFS_BUILD=$1/../buildroot-pb2
	if bridge_enabled; then
		BUILD_ROOT=$1/.embedded-bridge
		KERNEL_TREE=${KERNEL_TREE%/}-embedded-bridge
		ROOTFS_BUILD=$BUILD_ROOT/buildroot
	fi
}

# The experimental kernel and rootfs have no field-installable identity.
bridge_check_phase() {
	bridge_enabled || return 0
	case "$1" in
	bundle|bootbundle|abcard|sdimage|sdcard|card)
		echo "$1: release images require EMBEDDED_BRIDGE=0" >&2
		exit 1 ;;
	esac
}

# bridge_dts: the SK's bridge tree into the kernel source, after the SK's own.
bridge_dts() {
	bridge_enabled || return 0
	"$HERE/res/tdm8-sk/apply-embedded-bridge-dts.sh" "$KSRC"
}

# bridge_config_merge: the CPSW's switch mode over the release configuration.
bridge_config_merge() {
	bridge_enabled || return 0
	config_merge "$HERE/res/kl-embedded-bridge.config"
}

# bridge_config_check: the switch mode survived olddefconfig.
bridge_config_check() {
	bridge_enabled || return 0
	config_require y 'must be =y (embedded bridge)' CONFIG_TI_K3_AM65_CPSW_SWITCHDEV \
		CONFIG_NET_SWITCHDEV CONFIG_BRIDGE CONFIG_BRIDGE_VLAN_FILTERING
}

# bridge_dtb: the bridge tree, built beside the SK's others and held to its
# policy. No boot menu, slot or card takes it yet.
bridge_dtb() {
	local name
	bridge_enabled || return 0
	name=$(sh "$HERE/tools/board-conf.sh" sk DTB_BRIDGE_NAME)
	M "ti/$name.dtb"
	mkdir -p "$SK_OUTDIR"
	cp "$KSRC/arch/arm64/boot/dts/ti/$name.dtb" "$SK_OUTDIR/$name.dtb"
	sh "$HERE/res/tdm8-sk/check-embedded-bridge-dtb.sh" "$SK_OUTDIR/$name.dtb"
}
