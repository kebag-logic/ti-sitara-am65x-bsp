#!/bin/sh

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

# Every ALSA call of milan-mediad goes through the glue (src/alsa_port.h): no
# other source names an alsa-lib function or includes its header.
#
# usage: check-alsa-glue.sh [source dir]

SRC=${1:-$(dirname "$0")/../src}
outside=$(grep -lE '\bsnd_[a-z]+_[a-z_]+\(|alsa/asoundlib\.h' "$SRC"/*.c "$SRC"/*.h | grep -v '/alsa_port\.c$')
if [ -n "$outside" ]; then
	echo "[FAIL] ALSA calls outside src/alsa_port.c:"
	grep -nE '\bsnd_[a-z]+_[a-z_]+\(|alsa/asoundlib\.h' $outside
	exit 1
fi
echo "[PASS] no ALSA call outside src/alsa_port.c"
