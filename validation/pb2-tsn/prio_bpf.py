#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

"""The classic BPF programs of the traffic order (docs/traffic-priority.md),
in tc's "bytecode" notation, from their assembly below.

avb-prio.sh (egress on the AVB interface) and control-relay.sh (the relayed
ATDECC) carry these strings; test-prio-netns.py checks that they are these.
Each program returns 1 (match) or 0 (no match). "Untagged" is no VLAN tag
either as metadata (the VLAN_TAG_PRESENT ancillary word) or in the frame
(TPID 0x8100 or 0x88a8 at offset 12).

usage: prio_bpf.py [NAME]   print one program, or every one as NAME=bytecode
"""

import sys

LD_W_ABS, LD_H_ABS, LD_B_ABS = 0x20, 0x28, 0x30
JEQ, JSET, RET, RSH = 0x15, 0x45, 0x06, 0x74
AD_MARK = 0xFFFFF014           # SKF_AD_OFF + SKF_AD_MARK
AD_VLAN_TAG = 0xFFFFF02C       # SKF_AD_OFF + SKF_AD_VLAN_TAG (the TCI)
AD_VLAN_PRESENT = 0xFFFFF030   # SKF_AD_OFF + SKF_AD_VLAN_TAG_PRESENT
RELAY_MARK = 0x40000000        # control-relay.sh MARK

NETCTL_TYPES = (0x88F7, 0x22EA, 0x88F5)        # gPTP, MSRP, MVRP
AVTP = 0x22F0
AVDECC_SUBTYPES = (0xFA, 0xFB, 0xFC, 0xFE)     # ADP, AECP, ACMP, MAAP


def assemble(prog, match=1):
    """prog: (code, jt, jf, k) with jt/jf as offsets or labels, and ("label",
    name) entries that name the next instruction; the labels "yes" and "no"
    are the program's last two instructions."""
    labels, body = {}, []
    for ins in prog:
        if ins[0] == "label":
            labels[ins[1]] = len(body)
        else:
            body.append(ins)
    n = len(body) + 2
    labels["yes"], labels["no"] = n - 2, n - 1
    out = []
    for i, (code, jt, jf, k) in enumerate(body):
        def rel(t):
            return labels[t] - (i + 1) if isinstance(t, str) else t
        out.append((code, rel(jt), rel(jf), k))
    out += [(RET, 0, 0, match), (RET, 0, 0, 0)]
    for code, jt, jf, k in out:
        assert 0 <= jt < 256 and 0 <= jf < 256, (code, jt, jf, k)
    return f"{len(out)}," + ",".join(f"{c} {t} {f} {k}" for c, t, f, k in out)


def untagged():
    # A = the EtherType at offset 12 of an untagged frame, else "no"
    return [
        (LD_W_ABS, 0, 0, AD_VLAN_PRESENT),
        (JEQ, 0, "no", 0),
        (LD_H_ABS, 0, 0, 12),
        (JEQ, "no", 0, 0x8100),
        (JEQ, "no", 0, 0x88A8),
    ]


def any_of(values, then="yes"):
    # A in values -> then, else fall through
    return [(JEQ, then, 0, v) for v in values]


def avdecc_tail():
    # A = the EtherType: AVTP with an ATDECC or MAAP subtype -> "yes"
    return [(JEQ, 0, "no", AVTP), (LD_B_ABS, 0, 0, 14)] + any_of(AVDECC_SUBTYPES) + [(JEQ, "no", "no", 0)]


def tagged_not_sr():
    # a tag (metadata, or TPID 0x8100/0x88a8 in the frame) whose PCP is
    # neither class A's (3) nor class B's (2) -> "yes"
    return [
        (LD_W_ABS, 0, 0, AD_VLAN_PRESENT),
        (JEQ, "data", 0, 0),
        (LD_W_ABS, 0, 0, AD_VLAN_TAG),
        (JEQ, "pcp", "pcp", 0),
        ("label", "data"),
        (LD_H_ABS, 0, 0, 12),
        (JEQ, "intag", 0, 0x8100),
        (JEQ, "intag", "no", 0x88A8),
        ("label", "intag"),
        (LD_H_ABS, 0, 0, 14),
        ("label", "pcp"),
        (RSH, 0, 0, 13),
        (JEQ, "no", 0, 3),
        (JEQ, "no", "yes", 2),
    ]


def control(types, avdecc=False, subtypes=AVDECC_SUBTYPES):
    # Inspect at most two VLAN tags (metadata counts as one). Preserve the
    # SR boundary: no tag at PCP2/3 may be promoted as control. Wire PCP is
    # unchanged; Q8 FIFO selection uses the resulting DMA channel.
    out = [(LD_W_ABS, 0, 0, AD_VLAN_PRESENT), (JEQ, "inline", 0, 0),
           (LD_W_ABS, 0, 0, AD_VLAN_TAG), (RSH, 0, 0, 13),
           (JEQ, "no", 0, 3), (JEQ, "no", 0, 2)]
    for branch, depth in (("metadata", 1), ("inline", 2)):
        out.append(("label", branch))
        for n in range(depth + 1):
            tag = f"{branch}_tag{n}"
            offset = 12 + 4*n
            out += [(LD_H_ABS, 0, 0, offset),
                    (JEQ, tag if n < depth else "no", 0, 0x8100),
                    (JEQ, tag if n < depth else "no", 0, 0x88A8)]
            if avdecc:
                out += [(JEQ, 0, "no", AVTP), (LD_B_ABS, 0, 0, offset+2)]
                out += any_of(subtypes)
            else:
                out += any_of(types)
            out += [(JEQ, "no", "no", 0)]
            if n < depth:
                out += [("label", tag), (LD_H_ABS, 0, 0, offset+2),
                        (RSH, 0, 0, 13), (JEQ, "no", 0, 3), (JEQ, "no", 0, 2)]
    return out


def relay_control(include_data=False):
    """Match ADP/AECP/ACMP at any PCP. Ordinary data keeps its PCP gate."""
    out = []
    for depth in range(3):
        offset = 12 + depth * 4
        out.append(("label", f"ether{depth}"))
        if depth == 2:
            # Two inline tags already consume the entire tag budget.
            out += [(LD_W_ABS, 0, 0, AD_VLAN_PRESENT), (JEQ, 0, "no", 0)]
        out.append((LD_H_ABS, 0, 0, offset))
        if depth < 2:
            out += any_of((0x8100, 0x88a8), f"ether{depth + 1}")
        out += [(JEQ, 0, f"data{depth}" if include_data else "no", AVTP),
                (LD_B_ABS, 0, 0, offset + 2)]
        out += any_of((0xfa, 0xfb, 0xfc))
        out.append((JEQ, "no", "no", 0))
        if include_data:
            out.append(("label", f"data{depth}"))
            out += any_of((0x0800, 0x0806, 0x86dd), f"pcp{depth}")
            out += [(JEQ, "no", "no", 0), ("label", f"pcp{depth}"),
                    (LD_W_ABS, 0, 0, AD_VLAN_PRESENT), (JEQ, f"inline{depth}", 0, 0),
                    (LD_W_ABS, 0, 0, AD_VLAN_TAG), (RSH, 0, 0, 13)]
            out += any_of((2, 3), "no")
            out.append(("label", f"inline{depth}"))
            for n in range(depth):
                out += [(LD_H_ABS, 0, 0, 14 + 4*n), (RSH, 0, 0, 13)]
                out += any_of((2, 3), "no")
            out.append((JEQ, "yes", "yes", 0))
    return out


def usb_vlan_ready():
    # Let cr-u.0 consume an outer priority tag before the USB redirect.
    return [(LD_W_ABS, 0, 0, AD_VLAN_PRESENT), (JEQ, "usb_ready", 0, 0),
            (LD_W_ABS, 0, 0, 0xFFFFF03C), (JEQ, 0, "usb_ready", 0x8100),
            (LD_W_ABS, 0, 0, AD_VLAN_TAG), (0x54, 0, 0, 0x0fff),
            (JEQ, "no", 0, 0), ("label", "usb_ready")]


def relay_marked():
    # the relay's copies only: "no" unless the reserved mark is set
    return [(LD_W_ABS, 0, 0, AD_MARK), (JSET, 0, "no", RELAY_MARK)]


def unmarked():
    return [(LD_W_ABS, 0, 0, AD_MARK), (JSET, "no", "yes", RELAY_MARK)]


PROGRAMS = {
    # cls_bpf uses the configured flowid when a classic filter returns -1.
    "USB_CONTROL": assemble(relay_control(), 0xffffffff),
    "USB_DATA": assemble(control((0x0800, 0x0806, 0x86dd)), 0xffffffff),
    # every untagged frame: the best effort's priority first
    "UNTAGGED": assemble(untagged() + [(JEQ, "yes", "yes", 0)]),
    # every tagged frame but the SR classes' (PCP 3 and 2)
    "TAGGED_NOT_SR": assemble(tagged_not_sr()),
    # gPTP, MSRP and MVRP, up to two non-SR VLAN tags
    "NETCTL": assemble(control((0x88F7,))),
    # MSRP, MVRP and MMRP
    "MRP": assemble(control((0x22EA, 0x88F5, 0x88F6))),
    # ADP, AECP, ACMP and MAAP, up to two non-SR VLAN tags
    "AVDECC": assemble(control((), avdecc=True)),
    "RELAY_CONTROL": assemble(relay_control()),
    "USB_AVDECC": assemble(usb_vlan_ready() + relay_control()),
    # the same, of the relay's copies only
    "RELAY_AVDECC": assemble(relay_marked() + relay_control()),
    # every frame that is not a relay copy
    "UNMARKED": assemble(unmarked()),
}


def main(argv):
    if len(argv) > 1:
        print(PROGRAMS[argv[1]])
    else:
        for name, code in PROGRAMS.items():
            print(f"{name}={code}")


if __name__ == "__main__":
    main(sys.argv)
