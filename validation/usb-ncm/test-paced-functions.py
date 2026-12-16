#!/usr/bin/env python3
# Every paced USB network function registers its network device with tso_max_segs 1.
# Usage: python3 test-paced-functions.py PATCHED_KERNEL
# Requires Python and a kernel tree with ncm-patches/ applied. Reads sources only; exits nonzero on failure.

"""Static check of the patched kernel sources, without building or running them.

u_ether paces a link whose function sets port.bulk_mbps (ncm-patches/0004 for NCM, 0005 for RNDIS): one
frame per USB request each way. sch_prio then puts each segment of a GSO skb into its class FIFO at enqueue,
but only on a device with tso_max_segs 1. On any other device the skb is split after dequeue, and the tail
of a low-priority GSO train waits on the qdisc's requeue list, ahead of the first band (ATDECC).

So each function that sets port.bulk_mbps must call netif_set_tso_max_segs(<net>, 1) before it registers
the device with gether_register_netdev(), in the same function.
"""
import re
import sys
from pathlib import Path

# the functions tdm8-uac2.sh paces: TDM8_NET_FUNCTION=ncm and =rndis
PACED = ["f_ncm.c", "f_rndis.c"]


def code(path):
    """The C source with its comments blanked: a commented-out call does not count."""
    return re.sub(r"/\*.*?\*/|//[^\n]*", lambda m: re.sub(r"[^\n]", " ", m.group()), path.read_text(), flags=re.S)


def main():
    kernel = Path(sys.argv[1])
    prio = code(kernel / "net/sched/sch_prio.c")
    assert re.search(r"skb_is_gso\(skb\) && READ_ONCE\(qdisc_dev\(sch\)->tso_max_segs\) == 1", prio), \
        "sch_prio.c does not split GSO skbs at enqueue (ncm-patches/0004)"
    functions = kernel / "drivers/usb/gadget/function"
    paced = sorted(p.name for p in functions.glob("f_*.c") if re.search(r"->port\.bulk_mbps\s*=", code(p)))
    assert paced == PACED, f"functions that set port.bulk_mbps: {paced}, want {PACED}"
    for name in paced:
        source = code(functions / name)
        register = source.find("gether_register_netdev(")
        assert register >= 0, f"{name}: no gether_register_netdev()"
        calls = list(re.finditer(r"netif_set_tso_max_segs\(\w+->net, 1\);", source[:register]))
        assert calls, f"{name}: registers its paced network device without tso_max_segs 1"
        # the call is in the function that registers: no function ends between the two
        assert "\n}\n" not in source[calls[-1].end():register], \
            f"{name}: tso_max_segs 1 is set in another function than the registration"
        print(f"PASS: {name} sets port.bulk_mbps and registers its network device with tso_max_segs 1")
    print("PASS: sch_prio splits GSO skbs at enqueue on a tso_max_segs 1 device")


if __name__ == "__main__":
    main()
