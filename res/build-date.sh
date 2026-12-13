# Sourced by build.sh and the build-tdm8-uac2*.sh scripts (bash).

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT

# Every date a build writes is the BSP commit's (tools/version.py epoch), so
# one commit builds the same bytes; a SOURCE_DATE_EPOCH already set wins.
# Without git metadata it stays unset, not empty: gcc refuses an empty value.
if [ -z "${SOURCE_DATE_EPOCH:-}" ]; then
	if SOURCE_DATE_EPOCH=$(python3 "$(dirname "${BASH_SOURCE[0]}")/../tools/version.py" epoch); then
		export SOURCE_DATE_EPOCH
	else
		unset SOURCE_DATE_EPOCH
		echo "$(basename "$0"): no git commit date: this build carries the build time" >&2
	fi
fi
