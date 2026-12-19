#!/bin/bash
# SPDX-License-Identifier: Apache-2.0
#
# Run a command in the release build's container (tools/Containerfile), from
# the repository root, as yourself.
#
# Usage: tools/in-container.sh COMMAND...
#   e.g. RAUC_KEY=/abs/key.pem CONTAINER_MOUNTS=/abs/loaders \
#        tools/in-container.sh make release LOADERS=/abs/loaders
# Env:   CONTAINER         podman (default) or docker
#        CONTAINER_MOUNTS  more folders the command reads or writes, such as
#                          the LOADERS folder, separated by spaces
#        BR_SRC, BR_OUT    the Buildroot tree and output folder, by default
#                          ../buildroot and ../buildroot-pb2 as in the Makefile
#        KL_RELEASE_ROOT   where make release makes its own output folder, by
#                          default ../release as in the Makefile
#        RAUC_KEY (mounted read-only), BR2_DL_DIR and BR2_CCACHE_DIR (mounted),
#        SOURCE_DATE_EPOCH, JOBS, BR_JOBS, BR2_JLEVEL, BR_PER_PACKAGE,
#        KL_DEVELOPER, TZ: passed on when set
# Every path is absolute.
#
# The command runs on this script's CPUs (taskset in the container): the
# engine does not pass the caller's affinity on, so nproc, which sets the
# build's jobs, would count every CPU of the host.
#
# The image is built first when missing; its tag carries the Containerfile's
# hash, so an edited file gives a new image. Each folder is mounted at its own
# path, so every path a build records is the one a host build records. The
# command sees BUILD_CONTAINER, the image's tag, for the receipt.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
ENGINE=${CONTAINER:-podman}
FILE=$ROOT/tools/Containerfile
IMAGE=localhost/bsp-build:$(sha256sum "$FILE" | cut -c1-12)
export BR_SRC=${BR_SRC:-$(dirname "$ROOT")/buildroot}
export BR_OUT=${BR_OUT:-$(dirname "$ROOT")/buildroot-pb2}
export KL_RELEASE_ROOT=${KL_RELEASE_ROOT:-$(dirname "$ROOT")/release}

[ $# -gt 0 ] || { echo "usage: tools/in-container.sh COMMAND..." >&2; exit 2; }

read -ra extra <<<"${CONTAINER_MOUNTS:-}"
mounts=("$ROOT" "$BR_SRC" "$BR_OUT" "$KL_RELEASE_ROOT" ${BR2_DL_DIR:+"$BR2_DL_DIR"} ${BR2_CCACHE_DIR:+"$BR2_CCACHE_DIR"} "${extra[@]}")
for path in "${mounts[@]}" ${RAUC_KEY:+"$RAUC_KEY"}; do
	[[ $path == /* ]] || { echo "in-container.sh: not an absolute path: $path" >&2; exit 2; }
done
mkdir -p "$BR_OUT" "$KL_RELEASE_ROOT" ${BR2_CCACHE_DIR:+"$BR2_CCACHE_DIR"}
cpus=$(sed -n 's/^Cpus_allowed_list:[[:space:]]*//p' /proc/self/status)

"$ENGINE" image inspect "$IMAGE" >/dev/null 2>&1 || "$ENGINE" build -t "$IMAGE" - <"$FILE"

args=(--rm --env HOME=/tmp --env "BUILD_CONTAINER=$IMAGE" -w "$ROOT")
case $ENGINE in
podman) args+=(--userns=keep-id) ;;
*) args+=(--user "$(id -u):$(id -g)") ;;
esac
for dir in "${mounts[@]}"; do
	args+=(-v "$dir:$dir")
done
[ -z "${RAUC_KEY:-}" ] || args+=(-v "$RAUC_KEY:$RAUC_KEY:ro")
[ ! -e /etc/localtime ] || args+=(-v /etc/localtime:/etc/localtime:ro)
# --env NAME passes NAME only when it is set.
for var in BR_SRC BR_OUT KL_RELEASE_ROOT RAUC_KEY BR2_DL_DIR BR2_CCACHE_DIR SOURCE_DATE_EPOCH JOBS BR_JOBS BR2_JLEVEL \
	BR_PER_PACKAGE KL_DEVELOPER TZ; do
	args+=(--env "$var")
done
exec "$ENGINE" run "${args[@]}" "$IMAGE" taskset -c "$cpus" "$@"
