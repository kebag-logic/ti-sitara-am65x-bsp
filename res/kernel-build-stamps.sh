# Sourced by build-tdm8-uac2.sh and build-tdm8-uac2-pb2.sh, which set KSRC and
# CROSS.

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT

# The kernel's build stamps are the commit's, not the build machine's, and the
# tree's path stays out of the objects' debug information, which the kernel's
# and the modules' GNU build IDs hash: any checkout of a commit builds the
# same kernel.
. "$(dirname "${BASH_SOURCE[0]}")/build-date.sh"
export KBUILD_BUILD_USER=builder KBUILD_BUILD_HOST=kebag-logic KBUILD_BUILD_VERSION=1
if [ -n "${SOURCE_DATE_EPOCH:-}" ]; then
	KBUILD_BUILD_TIMESTAMP=$(LC_ALL=C date -u -R -d "@$SOURCE_DATE_EPOCH")
	export KBUILD_BUILD_TIMESTAMP
else
	unset KBUILD_BUILD_TIMESTAMP
fi
KPREFIXMAP="-ffile-prefix-map=$KSRC=."
# LOCALVERSION= (set but empty) stops setlocalversion appending "+" for an
# out-of-tag tree, so the release name is the same on every rebuild.
M() { make -C "$KSRC" ARCH=arm64 CROSS_COMPILE="$CROSS" LOCALVERSION= \
	KCFLAGS="$KPREFIXMAP" KAFLAGS="$KPREFIXMAP" "$@"; }
