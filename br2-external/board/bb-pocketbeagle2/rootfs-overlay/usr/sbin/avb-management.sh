#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# CPU 0 manageability under a best-effort flood: the boot's policy again, its
# read-back, and the way into the bulk cgroup.
# Usage: avb-management.sh setup | check | exec COMMAND...
#
# The boot applies the policy (the 12-06 board A/B's arm B): S95avb's
# avb-irq.sh napi puts eth0's best-effort NAPI threads (every RX flow and TX
# channel that carries no protocol: the bulk and the spares) at SCHED_OTHER
# nice 19 (avb.env AVB_NAPI_BE_PRIO=0, AVB_NAPI_BE_NICE), each thread known by
# its queue (milan-napi), never by its name; S51cgroups' avb-cgroup.sh setup
# puts sessions at cpu.weight 100 and makes bulk at 10 on every CPU. usb0's
# relay threads stay at SCHED_FIFO AVB_RELAY_PRIO, and every protocol's NAPI
# at its priority.
#
# setup  the same again, after eth0's NAPI threads were made anew (threaded
#        NAPI off and on, ethtool -L): avb-irq.sh napi, which fails closed and
#        changes no thread when the layout does not hold or one cannot be
#        named, then avb-cgroup.sh groups. Exit 1 when either fails, or with
#        AVB_CGROUPS other than yes (no sessions or bulk group: not arm B).
# check  avb-irq.sh napi-verify (each NAPI and relay thread's policy,
#        priority, nice, CPU and cgroup against the policy) and avb-cgroup.sh
#        check (the groups and their weights). Exit 0 = the policy holds.
# exec   COMMAND in bulk at SCHED_OTHER nice 19: load, stress, iperf. Exit 1,
#        said, when there is no bulk group.
set -eu
ENV_FILE=${AVB_ENV:-/etc/avb/avb.env}
[ ! -r "$ENV_FILE" ] || . "$ENV_FILE"
CG=${AVB_CGROUPFS:-/sys/fs/cgroup}
CHRT=${AVB_CHRT:-chrt}
RENICE=${AVB_RENICE:-renice}
IRQ_SH=${AVB_IRQ_SH:-/usr/sbin/avb-irq.sh}
CGROUP_SH=${AVB_CGROUP_SH:-/usr/sbin/avb-cgroup.sh}

case "${1:-}" in
setup)
    $IRQ_SH napi || { echo "avb-management: setup: eth0's NAPI threads not placed (above); groups left as they are" >&2; exit 1; }
    $CGROUP_SH groups ||
        { echo "avb-management: setup: best-effort NAPI time-shared, but sessions and bulk not weighted (above)" >&2; exit 1; }
    echo 'avb-management: best-effort NAPI time-shared, sessions and bulk weighted; protocol priorities unchanged'
    ;;
check)
    rc=0
    $IRQ_SH napi-verify || rc=1
    $CGROUP_SH check || rc=1
    exit $rc
    ;;
exec)
    shift
    test "$#" -gt 0
    [ -d "$CG/bulk" ] || { echo "avb-management: no bulk group ($CG/bulk; AVB_CGROUPS=${AVB_CGROUPS:-yes}): $1 not run" >&2; exit 1; }
    echo "$$" > "$CG/bulk/cgroup.procs"
    $CHRT -o -p 0 "$$"
    # absolute: "-n" is an increment to BusyBox's renice and POSIX's
    $RENICE 19 -p "$$" >/dev/null
    exec "$@"
    ;;
*) echo "usage: $0 setup | check | exec COMMAND..." >&2; exit 2;;
esac
