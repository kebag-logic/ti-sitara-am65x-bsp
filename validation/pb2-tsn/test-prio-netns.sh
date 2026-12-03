#!/bin/sh

# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic

# Host test of the traffic order (test-prio-netns.py), in a private user and
# network and mount namespace (unshare -rnm): no root, no real interface. It needs ip, tc
# with the mqprio, clsact, bpf, matchall, skbedit and gact modules, and python3.
#
# usage: test-prio-netns.sh [receipt directory]
# Exit 0 = pass, 1 = fail.

HERE=$(cd "$(dirname "$0")" && pwd)
exec unshare -rnm python3 -I "$HERE/test-prio-netns.py" ${1:+--output "$1"}
