#!/bin/sh
# SPDX-License-Identifier: MIT
# Apply or verify the NCM series on a clean or previously patched kernel tree.
# Usage: apply-ncm-kernel.sh KERNEL_SOURCE
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
exec "$here/apply-ethcap-kernel.sh" "${1:?kernel source required}" ncm
