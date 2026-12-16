#!/usr/bin/env python3
# The gadget's configfs tree for each TDM8_NET_FUNCTION, against fake configfs, without device access.
# Usage: BSP_ROOT=/path/to/bsp python3 test-net-function.py --out NEW_DIRECTORY [--write-fixtures]
# Requires Python and sh. Retains each run and its tree dump (tree-<function>.txt) in NEW_DIRECTORY.
# --write-fixtures replaces fixtures/tree-*.txt with the dumps, after an intended change.
# Only scratch files are changed; no root privileges are needed.

"""Unprivileged regression: the gadget-up builder's configfs tree, dumped, for the shipped profile (NCM),
the same profile with TDM8_NET_FUNCTION=rndis and with TDM8_NET_FUNCTION=ecm.

Each dump is the end state of the fake configfs (every attribute written, every symlink), the order in
which the functions were linked into the configuration, and what ran after the UDC bind. It is compared
with fixtures/tree-<function>.txt line by line: the NCM and ECM fixtures were taken from the builder
before RNDIS was added, so a difference there is a change of the default gadget.
"""
import argparse
import difflib
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"

spec = importlib.util.spec_from_file_location("test_gadget", HERE / "test-gadget.py")
test_gadget = importlib.util.module_from_spec(spec)
spec.loader.exec_module(test_gadget)

# Values that differ per board or per release, replaced in the dump.
NORMALIZED = {"dev_addr": "<provisioned>", "host_addr": "<provisioned>", "serialnumber": "<provisioned>",
              "bcdDevice": "<VERSION>"}


def tree(gadget_dir, log):
    """The fake configfs below the gadget and the builder's operations log, one line each, paths relative."""
    lines = []
    for top, dirs, files in os.walk(gadget_dir):
        for name in sorted(dirs + files):
            path = Path(top) / name
            rel = path.relative_to(gadget_dir).as_posix()
            if path.is_symlink():
                lines.append(f"{rel} -> {Path(os.path.realpath(path)).relative_to(gadget_dir).as_posix()}")
            elif path.is_file():
                value = NORMALIZED.get(name, path.read_text().rstrip("\n"))
                lines.append(f"{rel} = {value!r}")
    lines.sort()
    lines.append("# operations, in order")
    for line in log.splitlines():
        line = line.replace(str(gadget_dir) + "/", "")
        if line.startswith("bcdDevice before UDC bind:"):
            line = "bcdDevice before UDC bind: <VERSION>"
        if line.startswith("-s"):  # the fake ln logs its arguments only
            line = "ln " + line
        if line.startswith("ip addr add "):
            line = "ip addr add <provisioned> dev usb0"
        lines.append(line)
    return "\n".join(lines) + "\n"


def build(bsp_root, out, function, local="", extra=None, stderr=None):
    """Run gadget-up on the shipped profile, TDM8_NET_FUNCTION=<function> and LOCAL set as local.env sets them."""
    profile_text = (bsp_root / test_gadget.PROFILE).read_text()
    if function != "ncm":
        profile_text += f"TDM8_NET_FUNCTION={function}\n"
    profile_text += local
    out.mkdir(parents=True)
    profile = out / "profile.env"
    profile.write_text(profile_text)
    identity = dict(test_gadget.PROVISIONED, **(extra or {}))
    return test_gadget.run_builder(bsp_root, out / "gadget", identity, profile=profile, stderr=stderr)


def compare(out, function, dump, write):
    """The dump against its fixture; True when they match (or the fixture was written)."""
    (out / f"tree-{function}.txt").write_text(dump)
    fixture = FIXTURES / f"tree-{function}.txt"
    if write:
        fixture.write_text(dump)
        print(f"WROTE: {fixture.relative_to(HERE)}")
        return True
    want = fixture.read_text()
    if dump == want:
        return True
    sys.stdout.writelines(difflib.unified_diff(want.splitlines(True), dump.splitlines(True),
                                               f"fixtures/tree-{function}.txt", f"{out.name}/tree-{function}.txt"))
    return False


def check_default(bsp_root, out, write):
    """The shipped profile: NCM, its configfs tree as before RNDIS existed."""
    gadget_dir, _, log, _ = build(bsp_root, out / "ncm", "ncm")
    assert compare(out, "ncm", tree(gadget_dir, log), write), "the default (NCM) gadget changed"
    print("PASS: the default gadget (NCM) has the configfs tree of fixtures/tree-ncm.txt")


def check_ecm(bsp_root, out, write):
    """TDM8_NET_FUNCTION=ecm: its configfs tree as before RNDIS existed."""
    gadget_dir, _, log, _ = build(bsp_root, out / "ecm", "ecm")
    assert compare(out, "ecm", tree(gadget_dir, log), write), "the ECM gadget changed"
    print("PASS: TDM8_NET_FUNCTION=ecm has the configfs tree of fixtures/tree-ecm.txt")


def check_rndis(bsp_root, out, write):
    """TDM8_NET_FUNCTION=rndis: RNDIS first with Windows' compatible ID, paced and prioritised as NCM is."""
    gadget_dir, files, log, _ = build(bsp_root, out / "rndis", "rndis")
    assert compare(out, "rndis", tree(gadget_dir, log), write), "the RNDIS gadget differs from its fixture"
    rndis = "functions/rndis.usb0/"
    ops = log.splitlines()
    links = [line.split()[-2].split("/functions/")[-1] for line in ops if line.startswith("-sf ")]  # ln -sf
    assert links == ["rndis.usb0", "uac2.0"], links
    assert files[rndis + "os_desc/interface.rndis/compatible_id"] == "RNDIS"
    assert files[rndis + "os_desc/interface.rndis/sub_compatible_id"] == "5162001"
    assert files["os_desc/use"] == "1" and files["os_desc/qw_sign"] == "MSFT100"
    assert int(files["os_desc/b_vendor_code"], 0) == 0xbc
    assert (gadget_dir / "os_desc/c.1").resolve() == (gadget_dir / "configs/c.1").resolve()
    # the IAD: Miscellaneous / RNDIS over Ethernet
    assert [int(files[rndis + a], 16) for a in ("class", "subclass", "protocol")] == [0xef, 0x04, 0x01]
    # the cap and the queue NCM has; TDM8_NCM_NAME is NCM's own string and stays out
    assert files[rndis + "ifname"] == "usb0"
    assert files[rndis + "bulk_mbps"] == "50" and files[rndis + "qmult"] == "1"
    assert rndis + "if_ctrl_name" not in files
    assert not (gadget_dir / "functions/ncm.usb0").exists()
    assert ops.index("priority usb0") < ops.index("ip link set usb0 up")
    print("PASS: TDM8_NET_FUNCTION=rndis: RNDIS linked first, compatible ID RNDIS 5162001, class EF/04/01,"
          " usb0 capped at 50 Mbit/s with its priority bands before it comes up")
    _, files, _, _ = build(bsp_root, out / "rndis-7", "rndis", "TDM8_NCM_BULK_MBPS=7\n")
    assert files[rndis + "bulk_mbps"] == "7", files[rndis + "bulk_mbps"]
    print("PASS: TDM8_NCM_BULK_MBPS caps RNDIS too")


def check_refusals(bsp_root, out):
    """An RNDIS kernel without bulk_mbps, or an unknown function: the builder stops before it binds."""
    for label, function, extra, needle in (("rndis-no-cap", "rndis", dict(FAKE_NO_BULK_MBPS="1"), "bulk_mbps"),
                                           ("unknown", "eem", {}, "TDM8_NET_FUNCTION=eem")):
        try:
            build(bsp_root, out / label, function, extra=extra, stderr=subprocess.PIPE)
        except subprocess.CalledProcessError as error:
            assert needle in error.stderr, error.stderr
            assert not (out / label / "gadget/sys/kernel/config/usb_gadget/g/UDC").exists()
        else:
            raise AssertionError(f"{label}: the gadget was bound")
    print("PASS: an RNDIS kernel without bulk_mbps, or an unknown TDM8_NET_FUNCTION, stops the builder before it"
          " binds")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--write-fixtures", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir()
    bsp_root = Path(os.environ.get("BSP_ROOT", str(HERE.parents[1])))
    check_default(bsp_root, out, args.write_fixtures)
    check_ecm(bsp_root, out, args.write_fixtures)
    check_rndis(bsp_root, out, args.write_fixtures)
    check_refusals(bsp_root, out)


if __name__ == "__main__":
    main()
