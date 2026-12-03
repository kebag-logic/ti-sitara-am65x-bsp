#!/bin/sh
# Builds flexPTP's peer delay requester against stubs and runs its checks, so a
# change to Milan's loss count or late-response rule fails before a board run.
# usage: run.sh FLEXPTP OUTPUT_BINARY [PROFILE]
set -eu
src=$(realpath "$1")
out=$(realpath -m "$2")
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
cc -std=c11 -D_GNU_SOURCE -ffunction-sections -fdata-sections -I"$src/linux" -I"$src/src" -I"$src/src/flexptp" "$here/test_pdelay.c" "$src/src/flexptp/msg_utils.c" "$src/src/flexptp/timeutils.c" "$src/src/flexptp/format_utils.c" "$src/src/flexptp/gptp_settings.c" -Wl,--gc-sections -lm -o "$out"
if [ "$#" -gt 2 ]; then
    "$out" "$3"
else
    "$out"
fi
