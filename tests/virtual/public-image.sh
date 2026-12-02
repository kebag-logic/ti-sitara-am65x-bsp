#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Fetch the public release image the CI smoke run boots, and verify it.
# Usage: public-image.sh DIR
# Downloads into DIR unless a copy with the pinned sha256 is already there,
# then prints the image's path. Exits 1 when the download fails or its sha256
# differs from the pin: the CI never boots an image it did not pin.
# The pin is the pb2-ethcap-2026.10.07-r2 release (README.pb2-ethcap.md). Its
# kernel is not PREEMPT_RT and it has no AVB services, so the AVDECC and relay
# checks SKIP. Requirement VT-7 of docs/virtual-testing.md.

set -eu

[ $# = 1 ] || { echo "usage: $0 DIR" >&2; exit 2; }
release=pb2-ethcap-2026.10.07-r2
name=pocketbeagle2-ethcap-2026.10.07-r2.img.xz
sha256=09b268fbc71c09e9afb0b4cf233531dc33219b9c954937a416c1162316d13882
url=https://github.com/kebag-logic/ti-sitara-am65x-bsp/releases/download/$release/$name

mkdir -p "$1"
image=$1/$name
if ! echo "$sha256  $image" | sha256sum -c --status 2>/dev/null; then
	curl -fsSL --retry 3 -o "$image.part" "$url"
	if ! echo "$sha256  $image.part" | sha256sum -c --status; then
		echo "public-image: $url does not have the pinned sha256 $sha256" >&2
		exit 1
	fi
	mv "$image.part" "$image"
fi
echo "$image"
