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
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pb2-tsn"))
from prio_bpf import AD_MARK, JSET, LD_W_ABS, RELAY_MARK, assemble, relay_control

if __name__ == "__main__":
    if sys.argv[1:] not in ([], ["avdecc"]):
        sys.exit("usage: gen_filter.py [avdecc]")
    # Keep marked relay copies out of both mirror budgets.
    guard = [(LD_W_ABS, 0, 0, AD_MARK), (JSET, "no", 0, RELAY_MARK)]
    print(assemble(guard + relay_control(include_data=not sys.argv[1:])))
