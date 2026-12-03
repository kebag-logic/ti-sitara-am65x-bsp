#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Usage: python3 gen_filter.py [avdecc] > OUTPUT.bpf
# No input or privilege required. Stdout is tc-compatible classic BPF bytecode.
# The generated filter selects control traffic for a separate nft policy:
# every class the relay copies (control-relay.bpf), or with "avdecc" ADP,
# AECP and ACMP alone (control-relay-avdecc.bpf), the class with a budget of
# its own.

"""Generate cls_bpf classic bytecode; no compiler/libbpf needed on the image.
Return 0 means no match: the original physical-interface packet is untouched.
The bridge nft policy is a separately expressed, second boundary.
"""
import sys

IP_TYPES = () if sys.argv[1:] == ["avdecc"] else (0x0800, 0x0806, 0x86dd)
assert sys.argv[1:] in ([], ["avdecc"]), "usage: gen_filter.py [avdecc]"
# Classic BPF instruction encodings and Linux ancillary pseudo-offsets.
BPF_LD_WORD_ABS = 0x20
BPF_LD_HALF_ABS = 0x28
BPF_LD_BYTE_ABS = 0x30
BPF_JUMP_EQUAL = 0x15
BPF_JUMP_BITS_SET = 0x45
BPF_AND_IMMEDIATE = 0x54
BPF_JUMP_ALWAYS = 0x05
BPF_RETURN = 0x06
ANCILLARY_MARK = 0xfffff014  # SKF_AD_OFF + SKF_AD_MARK
ANCILLARY_VLAN_PRESENT = 0xfffff030
ANCILLARY_VLAN_TCI = 0xfffff02c

instructions, labels = [], {}
def label(name):
    labels[name] = len(instructions)
def emit(opcode, operand, yes=0, no=0):
    instructions.append([opcode, yes, no, operand])
def jeq(value, yes, no=0):
    emit(BPF_JUMP_EQUAL, value, yes, no)
def pcp():
    emit(BPF_AND_IMMEDIATE, 0xc000)
    jeq(0x4000, "drop")  # PCP 2 and 3

# Reserved mark bit denotes a relay copy: never mirror it back.
emit(BPF_LD_WORD_ABS, ANCILLARY_MARK)
emit(BPF_JUMP_BITS_SET, 0x40000000, "drop")
# A stripped outer VLAN tag is metadata, including a zero-valued TCI.
emit(BPF_LD_WORD_ABS, ANCILLARY_VLAN_PRESENT)
jeq(0, "ether0")
emit(BPF_LD_WORD_ABS, ANCILLARY_VLAN_TCI)
pcp()
# With metadata present permit only one inline tag (two tags total).
emit(BPF_LD_HALF_ABS, 12)
jeq(0x8100, "metadata_inline")
jeq(0x88a8, "metadata_inline", "type0")
label("metadata_inline")
emit(BPF_LD_HALF_ABS, 14)
pcp()
emit(BPF_LD_HALF_ABS, 16)
emit(BPF_JUMP_ALWAYS, "type1")
for depth in range(3):
    label(f"ether{depth}")
    emit(BPF_LD_HALF_ABS, 12 + depth * 4)
    if depth < 2:
        jeq(0x8100, f"tag{depth}")
        jeq(0x88a8, f"tag{depth}")
    label(f"type{depth}")
    for ether_type in IP_TYPES:
        jeq(ether_type, "pass")
    jeq(0x22f0, f"avdecc{depth}", "drop")
    label(f"avdecc{depth}")
    emit(BPF_LD_BYTE_ABS, 14 + depth * 4)
    for subtype in (0xfa, 0xfb, 0xfc):
        jeq(subtype, "pass")
    emit(BPF_JUMP_ALWAYS, "drop")
    if depth < 2:
        label(f"tag{depth}")
        emit(BPF_LD_HALF_ABS, 14 + depth * 4)
        pcp()
        emit(BPF_JUMP_ALWAYS, f"ether{depth + 1}")
label("pass")
emit(BPF_RETURN, 1)
label("drop")
emit(BPF_RETURN, 0)
for instruction_index, row in enumerate(instructions):
    for field_index in (1, 2, 3):
        if isinstance(row[field_index], str):
            row[field_index] = labels[row[field_index]] - instruction_index - 1
            assert row[field_index] >= 0, (instruction_index, row)
            if field_index != 3:
                assert row[field_index] < 256
out = str(len(instructions)) + "," + ",".join(" ".join(map(str, row)) for row in instructions) + "\n"
if __name__ == "__main__":
    print(out, end="")
