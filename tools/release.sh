#!/bin/bash
# make release's recipe (docs/build/reproducible-build.md). make release starts it under env -i, with only the
# release's inputs: LOADERS, SK_LOADERS, RAUC_KEY, BR_SRC, BR2_DL_DIR, BR_JOBS, KL_RELEASE_ROOT, TZ, HOME and
# BUILD_CONTAINER. Nothing else of the caller's environment reaches the build.
#
# 1. the environment holds nothing else, and PATH is the fixed one below;
# 2. the BSP, Buildroot (buildroot.pin) and kernel (linux.pin) checkouts are clean, ignored files included;
# 3. the Buildroot output folder is a new one this run makes (mktemp), recorded in the receipt;
# 4. kernel, root file system, then the Buildroot tools packaging runs must be this run's (BR_OUT/host/bin);
# 5. bundle, cards, receipt.

# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: MIT
set -euo pipefail
export PATH=/usr/local/bin:/usr/bin:/bin:/usr/local/sbin:/usr/sbin:/sbin LANG=C CCACHE_DISABLE=1
cd "$(dirname "$0")/.."

python3 tools/release_guard.py env
: "${LOADERS:?}" "${BR_SRC:?}" "${KL_RELEASE_ROOT:?}"
state=$(python3 tools/release_guard.py pristine "$BR_SRC" "$KL_RELEASE_ROOT")
mkdir -p "$KL_RELEASE_ROOT"
# its path as Buildroot sees it (realpath), symbolic links followed, for every step and the receipt
BR_OUT=$(realpath -e "$(mktemp -d "$KL_RELEASE_ROOT/buildroot-XXXXXXXX")")
BR_SRC=$(realpath -e "$BR_SRC")
printf '%s\n' "$state" > "$BR_OUT/kl-release-checkouts.json"
echo "make release: output folder $BR_OUT"

out=(BR_SRC="$BR_SRC" BR_OUT="$BR_OUT" BR_HOST="$BR_OUT/host")
make --no-print-directory kernel
python3 tools/release_guard.py kernel
make --no-print-directory rootfs "${out[@]}" ${BR_JOBS:+BR_JOBS="$BR_JOBS"}
python3 tools/release_guard.py tools "$BR_OUT"
make --no-print-directory bundle sd LOADERS="$LOADERS" "${out[@]}"
[ -z "${SK_LOADERS:-}" ] || make --no-print-directory sd-sk LOADERS="$SK_LOADERS" "${out[@]}"
make --no-print-directory receipt LOADERS="$LOADERS${SK_LOADERS:+ $SK_LOADERS}" KL_RELEASE_OUT="$BR_OUT" "${out[@]}"
