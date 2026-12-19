#!/usr/bin/env python3
# The gadget's configfs tree for each TDM8_NET_FUNCTION, against fake configfs, without device access.
# Usage: BSP_ROOT=/path/to/bsp python3 test-net-function.py --out NEW_DIRECTORY [--write-fixtures]
# Requires Python and sh. Retains each run and its tree dump (tree-<function>.txt) in NEW_DIRECTORY.
# --write-fixtures replaces fixtures/tree-*.txt with the dumps, after an intended change.
# Only scratch files are changed; no root privileges are needed.

"""Unprivileged regression: the gadget-up builder's configfs tree, dumped, for the shipped profile (NCM),
and with TDM8_NET_FUNCTION=rndis or =ecm in the owner's usb-net.env.

Each dump is the end state of the fake configfs (every attribute written, every symlink), the order in
which the functions were linked into the configuration, and what ran after the UDC bind. It is compared
with fixtures/tree-<function>.txt line by line. The NCM and ECM fixtures hold the network settings of the
builder before RNDIS was added, and the audio settings of today's: a difference there is a change of that gadget.

The owner's files, local.env and usb-net.env, are in a scratch data directory that the profile reads in place
of /data/etc/avb. The same directory is also given to the builder and profile from before RNDIS, taken from
git history: a fallback to such an image keeps NCM and its gadget.
"""
import argparse
import difflib
import importlib.util
import io
import os
import subprocess
import sys
import tarfile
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


def owner_files(out, function=None, local="", usb_net="usb-net.env"):
    """A data directory with the owner's local.env (LOCAL) and, unless FUNCTION is None, TDM8_NET_FUNCTION in
    USB_NET."""
    data = out / "data"
    data.mkdir(parents=True)
    (data / "local.env").write_text(local)
    if function is not None:
        with open(data / usb_net, "a") as f:
            f.write(f"TDM8_NET_FUNCTION={function}\n")
    return data


def build(bsp_root, out, data, extra=None, stderr=None):
    """Run gadget-up on BSP_ROOT's profile, reading the owner's files from DATA instead of /data/etc/avb."""
    out.mkdir(parents=True, exist_ok=True)
    profile_text = (bsp_root / test_gadget.PROFILE).read_text()
    assert "/data/etc/avb/local.env" in profile_text
    profile = out / "profile.env"
    profile.write_text(profile_text.replace("/data/etc/avb/", f"{data}/"))
    identity = dict(test_gadget.PROVISIONED, **(extra or {}))
    return test_gadget.run_builder(bsp_root, out / "gadget", identity, profile=profile, stderr=stderr)


def linked(log):
    """The functions linked into the configuration, in order (the fake ln logs its arguments only)."""
    return [line.split()[-2].split("/functions/")[-1] for line in log.splitlines() if line.startswith("-sf ")]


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
    """The shipped profile: NCM, its network settings as before RNDIS existed."""
    gadget_dir, _, log, _ = build(bsp_root, out / "ncm", owner_files(out / "ncm"))
    assert compare(out, "ncm", tree(gadget_dir, log), write), "the default (NCM) gadget changed"
    print("PASS: the default gadget (NCM) has the configfs tree of fixtures/tree-ncm.txt")


def check_ecm(bsp_root, out, write):
    """TDM8_NET_FUNCTION=ecm: its network settings as before RNDIS existed."""
    gadget_dir, _, log, _ = build(bsp_root, out / "ecm", owner_files(out / "ecm", "ecm"))
    assert compare(out, "ecm", tree(gadget_dir, log), write), "the ECM gadget changed"
    print("PASS: TDM8_NET_FUNCTION=ecm has the configfs tree of fixtures/tree-ecm.txt")


def check_rndis(bsp_root, out, write):
    """TDM8_NET_FUNCTION=rndis: RNDIS first with Windows' compatible ID, paced and prioritised as NCM is."""
    gadget_dir, files, log, _ = build(bsp_root, out / "rndis", owner_files(out / "rndis", "rndis"))
    assert compare(out, "rndis", tree(gadget_dir, log), write), "the RNDIS gadget differs from its fixture"
    rndis = "functions/rndis.usb0/"
    ops = log.splitlines()
    assert linked(log) == ["rndis.usb0", "uac2.0"], linked(log)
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
    _, files, _, _ = build(bsp_root, out / "rndis-7", owner_files(out / "rndis-7", "rndis", "TDM8_NCM_BULK_MBPS=7\n"))
    assert files[rndis + "bulk_mbps"] == "7", files[rndis + "bulk_mbps"]
    print("PASS: TDM8_NCM_BULK_MBPS caps RNDIS too")


def check_refusals(bsp_root, out):
    """An RNDIS kernel without bulk_mbps, an unknown function or an empty one: the builder stops before it binds.
    An empty value is not taken for ECM, which would bind usb0 without its cap, its bands or Windows' driver."""
    for label, function, extra, needle in (("rndis-no-cap", "rndis", dict(FAKE_NO_BULK_MBPS="1"), "bulk_mbps"),
                                           ("unknown", "eem", {}, "unsupported TDM8_NET_FUNCTION=eem\n"),
                                           ("empty", "", {}, "unsupported TDM8_NET_FUNCTION=\n")):
        try:
            build(bsp_root, out / label, owner_files(out / label, function), extra=extra, stderr=subprocess.PIPE)
        except subprocess.CalledProcessError as error:
            assert needle in error.stderr, error.stderr
            assert not (out / label / "gadget/sys/kernel/config/usb_gadget/g/UDC").exists()
        else:
            raise AssertionError(f"{label}: the gadget was bound")
    print("PASS: an RNDIS kernel without bulk_mbps, or an unknown or empty TDM8_NET_FUNCTION, stops the builder"
          " before it binds")


def pre_rndis_tree(bsp_root, out):
    """The builder, profile and their inputs from the parent of the first commit whose builder accepts rndis."""
    builder = "br2-external/board/common/rootfs-overlay/usr/sbin/tdm8-uac2.sh"
    git = ["git", "-C", str(bsp_root)]
    first = subprocess.run(git + ["log", "--reverse", "--format=%H", "-S", "ecm|ncm|rndis) ;;", "--", builder],
                           capture_output=True, text=True, check=True).stdout.split()
    assert first, "no commit adds rndis to the builder: this check needs the repository's history"
    paths = ["VERSION", "milan-linux/config/entity.conf", "br2-external/board/common/rootfs-overlay",
             test_gadget.PROFILE]
    archive = subprocess.run(git + ["archive", first[0] + "^", "--"] + paths, capture_output=True, check=True).stdout
    root = out / "pre-rndis-tree"
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(root, filter="data")
    assert "rndis" not in (root / builder).read_text(), "the tree taken has RNDIS"
    return root


def check_fallback(bsp_root, out):
    """One data partition, two slots: usb-net.env selects RNDIS on this image, and an image from before RNDIS
    never reads it, so it builds its NCM gadget. The same line in local.env would stop that image's gadget."""
    old = pre_rndis_tree(bsp_root, out)
    data = owner_files(out / "ab", "rndis")
    _, _, log, _ = build(bsp_root, out / "ab" / "this", data)
    assert linked(log) == ["rndis.usb0", "uac2.0"], linked(log)
    gadget_dir, _, log, _ = build(old, out / "ab" / "pre-rndis", data)
    assert linked(log) == ["uac2.0", "ncm.usb0"], linked(log)
    assert (gadget_dir / "UDC").read_text().strip() == "fixture-udc"
    hazard = owner_files(out / "local-env", "rndis", usb_net="local.env")
    try:
        build(old, out / "local-env", hazard, stderr=subprocess.PIPE)
    except subprocess.CalledProcessError as error:
        assert "unsupported TDM8_NET_FUNCTION=rndis" in error.stderr, error.stderr
    else:
        raise AssertionError("an image from before RNDIS took TDM8_NET_FUNCTION=rndis from local.env")
    print("PASS: usb-net.env selects RNDIS here; the image from before RNDIS keeps NCM with the same data partition"
          " (and refuses the selection from local.env)")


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
    check_fallback(bsp_root, out)


if __name__ == "__main__":
    main()
