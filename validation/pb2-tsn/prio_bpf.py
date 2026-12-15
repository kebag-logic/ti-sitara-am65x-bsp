#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright (c) 2026 Kebag-Logic
# SPDX-License-Identifier: Apache-2.0

"""The classic BPF programs of the traffic order (docs/traffic-priority.md),
in tc's "bytecode" notation, from their assembly below.

This file is the source of every tc classic BPF program the board runs
(socket filters the C daemons attach themselves are not here):
avb-prio.sh, control-relay.sh and usb-net-priority.sh carry the strings, and
/etc/avb/*.bpf holds the files. test-prio-bpf.py checks that each of them is
the program of PROGRAMS its comment names. Each program returns 1 (match) or
0 (no match), or -1 where the filter's flowid applies. "Untagged" is no VLAN
tag either as metadata (the VLAN_TAG_PRESENT ancillary word) or in the frame
(TPID 0x8100 or 0x88a8 at offset 12).

usage: prio_bpf.py [NAME]             print one program, or every one as NAME=bytecode
       prio_bpf.py --list NAME        its listing: labels, EtherType and subtype names
       prio_bpf.py --list BYTECODE    the listing of a bytecode string, as
                                      `tc filter show` prints it, and its name

In a listing, "-> T / F" are the targets when the test is true and false.
"""

import sys

LD_W_ABS, LD_H_ABS, LD_B_ABS = 0x20, 0x28, 0x30
JEQ, JSET, RET, RSH, AND = 0x15, 0x45, 0x06, 0x74, 0x54
AD_MARK = 0xFFFFF014           # SKF_AD_OFF + SKF_AD_MARK
AD_VLAN_TAG = 0xFFFFF02C       # SKF_AD_OFF + SKF_AD_VLAN_TAG (the TCI)
AD_VLAN_PRESENT = 0xFFFFF030   # SKF_AD_OFF + SKF_AD_VLAN_TAG_PRESENT
AD_VLAN_TPID = 0xFFFFF03C      # SKF_AD_OFF + SKF_AD_VLAN_TPID
# control-relay.sh MARK: "do not mirror this frame again". The relay sets it
# on its copies; milan-ctrld sets it on the board's own ATDECC while its USB
# transport is up (softfab.c), and on its direct USB socket (usb_control.c).
# A set bit says "not to be mirrored", not "a relay copy".
NO_REMIRROR_MARK = 0x40000000

AVTP = 0x22F0
AVDECC_SUBTYPES = (0xFA, 0xFB, 0xFC, 0xFE)     # ADP, AECP, ACMP, MAAP


def resolve(prog, match=1):
    """prog: (code, jt, jf, k) with jt/jf as offsets or labels, and ("label",
    name) entries that name the next instruction; the labels "yes" and "no"
    are the two returns appended, "ret #match" and "ret #0", unless match is
    None (prog ends in its own returns). Returns the instructions with
    relative jumps, and {index: [label, ...]} for the listing."""
    labels, body = {}, []
    for ins in prog:
        if ins[0] == "label":
            labels[ins[1]] = len(body)
        else:
            body.append(ins)
    if match is not None:
        labels["yes"], labels["no"] = len(body), len(body) + 1
    out = []
    for i, (code, jt, jf, k) in enumerate(body):
        # a label -> its offset from the next instruction
        jt, jf = (labels[t] - (i + 1) if isinstance(t, str) else t for t in (jt, jf))
        out.append((code, jt, jf, k))
    if match is not None:
        out += [(RET, 0, 0, match), (RET, 0, 0, 0)]
    for code, jt, jf, k in out:
        assert 0 <= jt < 256 and 0 <= jf < 256, (code, jt, jf, k)
    names = {}
    for name, index in labels.items():
        names.setdefault(index, []).append(name)
    return out, names


def encode(instructions):
    # tc's notation: the count, then "code jt jf k" per instruction
    return f"{len(instructions)}," + ",".join(f"{c} {t} {f} {k}" for c, t, f, k in instructions)


def assemble(prog, match=1):
    return encode(resolve(prog, match)[0])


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


def control(types, avdecc=False):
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
                out += any_of(AVDECC_SUBTYPES)
            else:
                out += any_of(types)
            out += [(JEQ, "no", "no", 0)]
            if n < depth:
                out += [("label", tag), (LD_H_ABS, 0, 0, offset+2),
                        (RSH, 0, 0, 13), (JEQ, "no", 0, 3), (JEQ, "no", 0, 2)]
    return out


def relay_control(include_data=False):
    """Match ADP/AECP/ACMP at any PCP. Ordinary data keeps its PCP gate.
    The frame's own EtherType is at 12 ("ether0"), past one tag in the frame
    at 16 ("ether1"), past two at 20 ("ether2", only with no tag in metadata).
    include_data: IPv4, ARP and IPv6 too ("data<n>"), unless the metadata tag
    ("pcp<n>") or a tag in the frame ("inline<n>") has PCP 3 or 2."""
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
            (LD_W_ABS, 0, 0, AD_VLAN_TPID), (JEQ, 0, "usb_ready", 0x8100),
            (LD_W_ABS, 0, 0, AD_VLAN_TAG), (AND, 0, 0, 0x0fff),
            (JEQ, "no", 0, 0), ("label", "usb_ready")]


def mark_set():
    # "no" unless the no-remirror bit is set, else fall through
    return [(LD_W_ABS, 0, 0, AD_MARK), (JSET, 0, "no", NO_REMIRROR_MARK)]


def mark_clear():
    # "no" if the no-remirror bit is set, else fall through
    return [(LD_W_ABS, 0, 0, AD_MARK), (JSET, "no", 0, NO_REMIRROR_MARK)]


def unmarked():
    # "yes" if the no-remirror bit is clear, else "no"
    return [(LD_W_ABS, 0, 0, AD_MARK), (JSET, "no", "yes", NO_REMIRROR_MARK)]


# name: (assembly, return value on a match; None: the assembly has its returns)
SOURCES = {
    # cls_bpf uses the configured flowid when a classic filter returns -1.
    # usb-net-control.bpf, usb0's first IN band (usb-net-priority.sh):
    # ADP, AECP and ACMP at any PCP, so ATDECC goes to the USB host before IP
    "USB_CONTROL": (relay_control(), 0xffffffff),
    # usb-net-data.bpf, usb0's second IN band: IPv4, ARP and IPv6, up to two
    # VLAN tags, none of them at an SR class's PCP (3 or 2)
    "USB_DATA": (control((0x0800, 0x0806, 0x86dd)), 0xffffffff),
    # every untagged frame: the best effort's priority first
    "UNTAGGED": (untagged() + [(JEQ, "yes", "yes", 0)], 1),
    # every tagged frame but the SR classes' (PCP 3 and 2)
    "TAGGED_NOT_SR": (tagged_not_sr(), 1),
    # gPTP, up to two non-SR VLAN tags
    "NETCTL": (control((0x88F7,)), 1),
    # MSRP, MVRP and MMRP
    "MRP": (control((0x22EA, 0x88F5, 0x88F6)), 1),
    # ADP, AECP, ACMP and MAAP, up to two non-SR VLAN tags
    "AVDECC": (control((), avdecc=True), 1),
    # control-relay.sh AVDECC_BPF_PROG, cr-u.0 ingress: ADP, AECP and ACMP
    # at any PCP, copied to usb0 at the ATDECC priority
    "RELAY_CONTROL": (relay_control(), 1),
    # the same on cr-u, once an 802.1Q tag with VLAN ID 0 (a priority tag)
    # is left to cr-u.0
    "USB_AVDECC": (usb_vlan_ready() + relay_control(), 1),
    # control-relay.sh, cr-u ingress after USB_AVDECC: every other frame
    # with no tag as metadata, or another TPID or VID than an 802.1Q
    # priority tag's (VID 0), copied to usb0 at priority 0
    "NOT_PRIORITY_TAGGED": (usb_vlan_ready(), 1),
    # the same as RELAY_CONTROL, with the no-remirror bit set (relay copies,
    # and the board's own ATDECC while milan-ctrld's USB transport is up):
    # eth0 egress, in eth0's ATDECC traffic class
    "MARKED_AVDECC": (mark_set() + relay_control(), 1),
    # every frame with the no-remirror bit clear: usb0 egress, at priority 0
    # whatever its socket priority
    "UNMARKED": (unmarked(), 1),
    # control-relay-avdecc.bpf, control-relay.sh mirror() at pref 49152 on
    # eth0 ingress and egress and usb0 ingress: ADP, AECP and ACMP at any
    # PCP, up to two VLAN tags, never with the no-remirror bit set (no loop).
    # ATDECC's half of the copy budget, which IP cannot spend.
    "MIRROR_AVDECC": (mark_clear() + relay_control(), 1),
    # control-relay.bpf, mirror() at pref 49153, the shared half of the
    # budget: the same ATDECC, and IPv4, ARP and IPv6 with no tag at an SR
    # class's PCP (3 or 2), so IP at class A's or B's PCP is never copied;
    # up to two VLAN tags, never with the no-remirror bit set.
    "MIRROR_SHARED": (mark_clear() + relay_control(include_data=True), 1),
    # usb-net-priority.sh: every frame, a single "ret #-1" (the filter's
    # flowid or its actions): the egress priority reset, and the drop of
    # what neither band took
    "MATCH_ALL": ([(RET, 0, 0, 0xffffffff)], None),
}

PROGRAMS = {name: assemble(prog, match) for name, (prog, match) in SOURCES.items()}


# Names for the listing
ETHERTYPES = {0x8100: "802.1Q tag", 0x88A8: "802.1ad tag", AVTP: "AVTP", 0x88F7: "gPTP",
              0x22EA: "MSRP", 0x88F5: "MVRP", 0x88F6: "MMRP",
              0x0800: "IPv4", 0x0806: "ARP", 0x86DD: "IPv6"}
SUBTYPES = {0xFA: "ADP", 0xFB: "AECP", 0xFC: "ACMP", 0xFE: "MAAP"}
ANCILLARY = {AD_MARK: "mark", AD_VLAN_TAG: "vlan_tci", AD_VLAN_PRESENT: "vlan_tag_present",
             AD_VLAN_TPID: "vlan_tpid"}
# what A holds after a load from ANCILLARY
ANCILLARY_KIND = {"mark": "mark", "vlan_tci": "tci", "vlan_tag_present": "present", "vlan_tpid": "ether"}


def decode(code):
    """tc's bytecode string -> [(code, jt, jf, k), ...]"""
    count, *groups = code.split(",")
    if int(count) != len(groups):
        raise ValueError(f"count {count} for {len(groups)} instructions")
    out = []
    for group in groups:
        fields = group.split()
        if len(fields) != 4:
            raise ValueError(f"not 'code jt jf k': {group!r}")
        out.append(tuple(int(x) for x in fields))
    return out


def jeq_name(kind, k):
    # what a compared value means, after the last load or ALU step ("kind")
    if kind == "ether":
        return ETHERTYPES.get(k)
    if kind == "subtype":
        return SUBTYPES.get(k)
    return {("pcp", 3): "class A", ("pcp", 2): "class B", ("vid", 0): "priority tag",
            ("present", 0): "no VLAN tag in metadata"}.get((kind, k))


def disassemble(code, labels=None):
    """One line per instruction, "L<n>"; labels: {index: [name, ...]}, the
    source's labels, printed before their instruction and after each jump
    target. The names follow what A holds along every path into an
    instruction (classic BPF jumps only forward); where paths disagree, no
    name. A reading aid only."""
    labels = labels or {}

    def target(n):
        return f"L{n}" + (f" ({', '.join(labels[n])})" if n in labels else "")

    lines, kind, falls, arriving = [], None, True, {}
    for i, (op, jt, jf, k) in enumerate(decode(code)):
        # what A holds here: by the jumps to i, and from i - 1 unless it
        # returned or jumped elsewhere
        kinds = arriving.pop(i, set()) | ({kind} if falls else set())
        kind = kinds.pop() if len(kinds) == 1 else None
        lines += [f"{name}:" for name in labels.get(i, [])]
        comment, jump = None, False
        if op == LD_W_ABS:
            name = ANCILLARY.get(k)
            mnemonic, operand, kind = "ld", f"[{name or k}]", ANCILLARY_KIND.get(name)
        elif op == LD_H_ABS:
            mnemonic, operand = "ldh", f"[{k}]"
            # 12, 16, 20: an EtherType or TPID; 14, 18: a tag's TCI
            if (k - 12) % 4 == 0:
                kind, comment = "ether", "EtherType or TPID"
            else:
                kind, comment = "tci", "TCI of a tag in the frame"
        elif op == LD_B_ABS:
            mnemonic, operand, kind, comment = "ldb", f"[{k}]", "subtype", "AVTP subtype"
        elif op == RSH:
            mnemonic, operand = "rsh", f"#{k}"
            if k == 13 and kind == "tci":
                kind, comment = "pcp", "PCP"
        elif op == AND:
            mnemonic, operand = "and", f"#{k:#x}"
            if k == 0xFFF and kind == "tci":
                kind, comment = "vid", "VLAN ID"
        elif op in (JEQ, JSET):
            mnemonic, operand, jump = "jeq" if op == JEQ else "jset", f"#{k:#x}", True
            if op == JEQ:
                comment = "always" if jt == jf else jeq_name(kind, k)
            elif kind == "mark" and k == NO_REMIRROR_MARK:
                comment = "no-remirror mark"
        elif op == RET:
            mnemonic, operand = "ret", "#-1" if k == 0xFFFFFFFF else f"#{k}"
            comment = {0: "no match", 0xFFFFFFFF: "match: the filter's flowid"}.get(k, "match")
        else:
            mnemonic, operand, comment = ".insn", f"{op} {jt} {jf} {k}", "unknown opcode"
        line = f"  L{i:<3} {mnemonic:<4} {operand:<10}"
        falls = op != RET
        if jump:
            line += f" -> {target(i + 1 + jt)} / {target(i + 1 + jf)}"
            for t in {i + 1 + jt, i + 1 + jf} - {i + 1}:
                arriving.setdefault(t, set()).add(kind)
            falls = i + 1 in (i + 1 + jt, i + 1 + jf)
        if comment:
            line += f"  ; {comment}"
        lines.append(line.rstrip())
    return lines


def name_of(code):
    return next((name for name, c in PROGRAMS.items() if c == code), None)


def listing(code, name=None):
    """The listing of a bytecode string, with the labels of the program
    name, by default of the program it is"""
    name = name or name_of(code)
    return disassemble(code, resolve(*SOURCES[name])[1] if name in SOURCES else None)


def usage(problem):
    print(f"prio_bpf.py: {problem}", file=sys.stderr)
    print("usage: " + __doc__.split("usage: ", 1)[1].split("\n\n", 1)[0], file=sys.stderr)
    print("programs:", " ".join(PROGRAMS), file=sys.stderr)
    return 2


def list_program(arg):
    # NAME, or a bytecode string as `tc filter show` prints it: quoted, with
    # or without the "bytecode" before it
    code = arg.strip()
    code = code.removeprefix("bytecode").strip().strip("'\"")
    code = PROGRAMS.get(code, code)
    if not code[:1].isdigit():
        return usage(f"no program {arg!r}")
    name = name_of(code)
    try:
        lines = listing(code)
    except ValueError as e:
        return usage(f"not a bytecode string: {e}")
    print(f"{name}: prio_bpf.py SOURCES[{name!r}]" if name else "no program of prio_bpf.py")
    print("\n".join(lines))
    return 0


def main(argv):
    if argv[1:2] == ["--list"]:
        return list_program(argv[2]) if len(argv) == 3 else usage("--list takes one NAME or BYTECODE")
    if len(argv) > 2:
        return usage("one NAME at most")
    if len(argv) == 2:
        if argv[1] not in PROGRAMS:
            return usage(f"no program {argv[1]!r}")
        print(PROGRAMS[argv[1]])
    else:
        for name, code in PROGRAMS.items():
            print(f"{name}={code}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
