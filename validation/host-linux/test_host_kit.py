#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for the Kebag-Logic Bosphorus host kit under host/linux.

PART A/B: evaluate(), a small udev rule evaluator, runs the real
host/linux/70-bosphorus-usb.rules (plus, for the per-board case, the board
rule printed by install.sh --print-board-rule) over synthetic USB devices
and checks the interface name and NetworkManager environment each produces.
install.sh's --print-board-rule input validation is probed with bad names
and serials, and every rule line of the installed rules file is checked to
stay specific to the Kebag gadget (1d6b:0104 + manufacturer "Kebag-Logic").

PART C: the NetworkManager keyfile profile (bosphorus-usb.nmconnection) and
the systemd-networkd profile (70-bosphorus-usb.network) are parsed and
checked for their match patterns, settings and interface-name globs.  When
udevadm and nmcli are available, the rules and the keyfile are verified
with them; otherwise those cases print a skip line and count as ok.

Case udevadm-test-real-devices runs the real udev (udevadm test, a simulation) on this computer's
own interfaces when its udevadm supports it.

Run: python3 validation/host-linux/test_host_kit.py - exit 0 when all cases pass, 1 otherwise.
"""

import configparser
import fnmatch
import ipaddress
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KIT = ROOT / "host/linux"

R = (KIT / "70-bosphorus-usb.rules").read_text()

KEBAG = {"idVendor": "1d6b", "idProduct": "0104",
         "manufacturer": "Kebag-Logic", "serial": "MODEL-0123456789ab",
         "product": "Kebag-logic - Bosphorus bridge"}
HUB = {"idVendor": "05e3", "idProduct": "0610"}
REALTEK = {"idVendor": "0bda", "idProduct": "8153", "manufacturer": "Realtek"}
LINK_LOCAL_ENV = "NM_AUTO_DEFAULT_LINK_LOCAL_ONLY"


class Skip(Exception):
    """A case that cannot run in this environment; counts as ok."""


# ---------------------------------------------------------------- PART A

_KEY_RE = re.compile(
    r"^(?P<key>SUBSYSTEM|ACTION|NAME|ENV|ATTRS)"
    r"(?:\{(?P<inner>[^{}]*)\})?"
    r"\s*(?P<op>==|!=|=)"
    r'\s*"(?P<value>[^"]*)"$')


def _rule_expr_lists(text):
    """Expressions of every rule line of one rule text, in order."""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        out.append([e.strip() for e in line.split(",") if e.strip()])
    return out


def _parse_key(expr):
    """Parse one rule expression into (kind, name, op, value).

    kind is one of: scalar (SUBSYSTEM/ACTION/NAME == or != match), attrs
    (ATTRS{a}== match), set-name (NAME= assignment), set-env (ENV{k}=).
    Anything else, and any glob character in a value, is a ValueError.
    """
    m = _KEY_RE.match(expr)
    if m is None:
        raise ValueError(f"unsupported key {expr!r}")
    key, inner, op = m.group("key"), m.group("inner"), m.group("op")
    value = m.group("value")
    if any(c in value for c in "*?["):
        raise ValueError(f"globs are not supported in {expr!r}")
    if key in ("SUBSYSTEM", "ACTION"):
        if inner is not None or op not in ("==", "!="):
            raise ValueError(f"unsupported key {expr!r}")
        return "scalar", key.lower(), op, value
    if key == "ATTRS":
        if not inner or op != "==":
            raise ValueError(f"unsupported key {expr!r}")
        return "attrs", inner, op, value
    if key == "NAME":
        if inner is not None:
            raise ValueError(f"unsupported key {expr!r}")
        if op == "==":
            return "scalar", "name", op, value
        if op == "=":
            return "set-name", "name", op, value
        raise ValueError(f"unsupported key {expr!r}")
    if not inner or op != "=":  # ENV
        raise ValueError(f"unsupported key {expr!r}")
    return "set-env", inner, op, value


def _scalar_matches(name, op, value, device, state):
    if name == "name":
        current = state["name"] if state["name"] is not None else ""
    else:
        current = device.get(name)
    return current == value if op == "==" else current != value


def _apply_rule(exprs, device, state):
    attrs, sets, matched = [], [], True
    for expr in exprs:
        kind, name, op, value = _parse_key(expr)
        if kind == "set-name":
            sets.append(("name", None, value))
        elif kind == "set-env":
            sets.append(("env", name, value))
        elif kind == "attrs":
            attrs.append((name, value))
        elif not _scalar_matches(name, op, value, device, state):
            matched = False
    if matched and attrs:
        # udev semantics: all ATTRS keys of one rule on the SAME parent.
        matched = any(all(p.get(a) == v for a, v in attrs)
                      for p in device.get("parents", []))
    if matched:
        for target, key, value in sets:
            if target == "name":
                state["name"] = value
            else:
                state["env"][key] = value


def evaluate(rules_text, device):
    """Evaluate rule texts (one text, or a list, first text first).

    Returns {"name": name assigned by an earlier/this rule or None,
             "env": {key: value}}.
    """
    texts = [rules_text] if isinstance(rules_text, str) else list(rules_text)
    state = {"name": None, "env": {}}
    for text in texts:
        for exprs in _rule_expr_lists(text):
            _apply_rule(exprs, device, state)
    return state


# ---------------------------------------------------------------- PART B

def usb_device(action="add", attrs=None, hub=None, subsystem="net",
               parents=None):
    """Synthetic USB net device; parents ordered nearest upward."""
    if parents is None:
        if attrs is None:
            attrs = KEBAG
        if hub is None:
            hub = HUB
        parents = [{"bInterfaceClass": "02"}, dict(attrs), dict(hub)]
    return {"subsystem": subsystem, "action": action, "parents": parents}


def expect(res, name, env):
    assert res["name"] == name, f"name {res['name']!r}, expected {name!r}"
    assert res["env"] == env, f"env {res['env']!r}, expected {env!r}"


def expect_name(res, name):
    assert res["name"] == name, f"name {res['name']!r}, expected {name!r}"


def _board_rule(name="bosphorus-a", serial="MODEL-0123456789ab"):
    """Board rule text that install.sh --print-board-rule prints."""
    done = subprocess.run(["sh", str(KIT / "install.sh"),
                           "--print-board-rule", name, serial],
                          capture_output=True, text=True, check=True)
    return done.stdout


def case_kebag_add():
    expect(evaluate(R, usb_device()), "bosphorus", {LINK_LOCAL_ENV: "1"})


def case_kebag_change():
    expect(evaluate(R, usb_device(action="change")), None, {LINK_LOCAL_ENV: "1"})


def case_kebag_remove():
    expect(evaluate(R, usb_device(action="remove")), None, {})


def case_foreign_manufacturer():
    attrs = dict(KEBAG, manufacturer="Raspberry Pi")
    expect(evaluate(R, usb_device(attrs=attrs)), None, {})


def case_missing_manufacturer():
    attrs = {k: v for k, v in KEBAG.items() if k != "manufacturer"}
    expect(evaluate(R, usb_device(attrs=attrs)), None, {})


def case_realtek_adapter():
    expect(evaluate(R, usb_device(attrs=REALTEK)), None, {})


def case_foreign_vid_pid():
    attrs = dict(KEBAG, idVendor="0bda", idProduct="8153")
    expect(evaluate(R, usb_device(attrs=attrs)), None, {})


def case_split_attrs():
    attrs = {"idVendor": "1d6b", "idProduct": "0104"}
    hub = dict(HUB, manufacturer="Kebag-Logic")
    expect(evaluate(R, usb_device(attrs=attrs, hub=hub)), None, {})


def case_wrong_subsystem():
    expect(evaluate(R, usb_device(subsystem="sound")), None, {})


def case_non_usb_device():
    dev = {"subsystem": "net", "action": "add",
           "parents": [{"vendor": "0x1af4"}]}
    expect(evaluate(R, dev), None, {})


def case_per_board_rule():
    rules = [_board_rule(), R]
    expect_name(evaluate(rules, usb_device()), "bosphorus-a")
    other = dict(KEBAG, serial="MODEL-aaaaaaaaaaaa")
    expect_name(evaluate(rules, usb_device(attrs=other)), "bosphorus")
    realtek = dict(REALTEK, serial="MODEL-0123456789ab")
    expect_name(evaluate(rules, usb_device(attrs=realtek)), None)


def case_board_rule_bad_input():
    script = KIT / "install.sh"
    assert script.is_file(), f"missing {script}"
    serial = "MODEL-0123456789ab"
    bad = [("bosphorus", serial), ("bosphorus-toolong1", serial),
           ("eth0", serial), ("bosphorus-A", serial),
           ("bosphorus-a", 'x",RUN+="/bin/sh'), ("bosphorus-a", "")]
    for name, ser in bad:
        done = subprocess.run(["sh", str(script), "--print-board-rule",
                               name, ser], capture_output=True, text=True)
        assert done.returncode != 0, \
            f"install.sh accepted name {name!r} serial {ser!r}"
        assert done.stdout == "", \
            f"install.sh printed stdout for name {name!r}"


def case_kebag_specific_lines():
    needles = ['ATTRS{idVendor}=="1d6b"', 'ATTRS{idProduct}=="0104"',
               'ATTRS{manufacturer}=="Kebag-Logic"']
    lines = [l.strip() for l in R.splitlines() if l.strip()]
    lines = [l for l in lines if not l.startswith("#")]
    assert lines, "70-bosphorus-usb.rules has no rule lines"
    for line in lines:
        for needle in needles:
            assert needle in line, f"rule line lacks {needle}: {line}"


# ---------------------------------------------------------------- PART C

def _read_profile(name):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.optionxform = str
    cfg.read_string((KIT / name).read_text())
    return cfg


def _section(cfg, name):
    if cfg.has_section(name):
        return cfg[name]
    for sec in cfg.sections():
        if sec.lower() == name.lower():
            return cfg[sec]
    raise AssertionError(f"profile has no [{name}] section")


def _opt(section, key):
    if key in section:
        return section[key]
    for k in section.keys():
        if k.lower() == key.lower():
            return section[k]
    raise AssertionError(f"section is missing key {key!r}")


def _never_default_true(cfg):
    for sec in ("connection", "ipv4", "ipv6"):
        if cfg.has_section(sec):
            val = cfg[sec].get("never-default", "").strip().lower()
            if val in ("true", "yes", "1"):
                return True
    return False


def _check_interface_glob(pattern):
    for good in ("bosphorus", "bosphorus-a"):
        assert fnmatch.fnmatch(good, pattern), \
            f"{pattern!r} should match {good!r}"
    for bad in ("usb0", "usb1", "eth0", "eth1", "wlan0", "br0"):
        assert not fnmatch.fnmatch(bad, pattern), \
            f"{pattern!r} should not match {bad!r}"


def case_nmconnection_profile():
    cfg = _read_profile("bosphorus-usb.nmconnection")
    pattern = _opt(_section(cfg, "match"), "interface-name").strip()
    assert pattern == "bosphorus*", f"[match] interface-name is {pattern!r}"
    assert _opt(_section(cfg, "ipv4"), "method").strip() == "disabled"
    assert _opt(_section(cfg, "ipv6"), "method").strip() == "link-local"
    assert _never_default_true(cfg), "never-default is not true"
    conn = cfg["connection"] if cfg.has_section("connection") else []
    assert not any(k.lower() == "interface-name" for k in conn), \
        "[connection] must not carry an interface-name key"
    _check_interface_glob(pattern)


def case_networkd_profile():
    cfg = _read_profile("70-bosphorus-usb.network")
    pattern = _opt(_section(cfg, "Match"), "Name").strip()
    assert pattern == "bosphorus*", f"[Match] Name is {pattern!r}"
    net = _section(cfg, "Network")
    assert _opt(net, "DHCP").strip().lower() in ("no", "false")
    assert _opt(net, "IPv6AcceptRA").strip().lower() in ("no", "false")
    assert _opt(net, "LinkLocalAddressing").strip().lower() == "ipv6"
    _check_interface_glob(pattern)


def case_udevadm_verify():
    if not shutil.which("udevadm"):
        raise Skip("skip udevadm-verify: not available")
    probe = subprocess.run(["udevadm", "verify", "--help"],
                           capture_output=True)
    if probe.returncode != 0:
        raise Skip("skip udevadm-verify: not available")
    with tempfile.TemporaryDirectory() as tmp:
        board = Path(tmp) / "69-bosphorus-boards.rules"
        board.write_text(_board_rule())
        for target in (KIT / "70-bosphorus-usb.rules", board):
            done = subprocess.run(
                ["udevadm", "verify", "--resolve-names=never", str(target)],
                capture_output=True, text=True)
            assert done.returncode == 0, (
                f"udevadm verify {target.name} failed: {done.stderr.strip()}")
        # Negative control: the same call refuses a broken rule.
        broken = Path(tmp) / "71-broken.rules"
        broken.write_text('SUBSYSTEM=="net", NOSUCHKEY{x}=="y", NAME="x"\n')
        done = subprocess.run(["udevadm", "verify", "--resolve-names=never", str(broken)],
                              capture_output=True, text=True)
        assert done.returncode != 0, "udevadm verify accepted a broken rule: the check proves nothing"


def case_nmcli_keyfile():
    if not shutil.which("nmcli"):
        raise Skip("skip nmcli-keyfile-verify: not available")
    probe = subprocess.run(["nmcli", "--offline", "connection", "modify",
                            "--help"], capture_output=True)
    if probe.returncode != 0:
        raise Skip("skip nmcli-keyfile-verify: not available")
    keyfile = (KIT / "bosphorus-usb.nmconnection").read_text()
    # A neutral property, so the command itself overrides nothing we check.
    cmd = ["nmcli", "--offline", "connection", "modify", "connection.id", "bosphorus-usb"]
    done = subprocess.run(cmd, input=keyfile, capture_output=True, text=True)
    assert done.returncode == 0, (
        f"nmcli rejected the keyfile: {done.stderr.strip() or done.returncode}")
    # nmcli drops keys it does not know: every key we set must come back,
    # with its value; it leaves out only a default it writes implicitly.
    def items(text):
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.optionxform = str
        cfg.read_string(text)
        return {(sec, key, val.rstrip(";")) for sec in cfg.sections() for key, val in cfg[sec].items()}
    lost = items(keyfile) - items(done.stdout) - {("connection", "autoconnect", "true")}
    assert not lost, f"NetworkManager did not keep {sorted(lost)}"
    # Negative control: the same call refuses an invalid value.
    broken = keyfile.replace("method=link-local", "method=no-such-method")
    done = subprocess.run(cmd, input=broken, capture_output=True, text=True)
    assert done.returncode != 0, "nmcli accepted an invalid keyfile: the check proves nothing"


def _sysfs_is_bosphorus(ifname):
    """Whether one USB device above /sys/class/net/IFNAME carries all three
    attributes, read from sysfs independently of the rule."""
    try:
        node = (Path("/sys/class/net") / ifname / "device").resolve(strict=True)
    except OSError:
        return False
    for parent in [node, *node.parents][:4]:
        attrs = {}
        for key in ("idVendor", "idProduct", "manufacturer"):
            try:
                attrs[key] = (parent / key).read_text().strip()
            except OSError:
                pass
        if attrs == {"idVendor": "1d6b", "idProduct": "0104", "manufacturer": "Kebag-Logic"}:
            return True
    return False


def case_udevadm_test_real_devices():
    """The real udev, on this computer's own network interfaces: udevadm
    test (a simulation; nothing is renamed or run) with the rule as an extra
    rules directory. Our gadget gets "bosphorus", every other interface
    keeps a name outside "bosphorus*"."""
    if not shutil.which("udevadm"):
        raise Skip("skip udevadm-test: not available")
    usage = subprocess.run(["udevadm", "test", "--help"], capture_output=True, text=True).stdout
    if "--extra-rules-dir" not in usage or "--json" not in usage:
        raise Skip("skip udevadm-test: this udevadm has no --extra-rules-dir/--json (systemd < 256)")
    names = sorted(p.name for p in Path("/sys/class/net").iterdir())[:16]
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copy(KIT / "70-bosphorus-usb.rules", tmp)
        for ifname in names:
            done = subprocess.run(["udevadm", "test", "--action=add", "--json=short",
                                   f"--extra-rules-dir={tmp}", f"/sys/class/net/{ifname}"],
                                  capture_output=True, text=True, timeout=60)
            if done.returncode != 0:
                raise Skip(f"skip udevadm-test: udevadm test {ifname} exited {done.returncode}")
            got = json.loads(done.stdout).get("networkInterface", {}).get("name", "")
            ours = _sysfs_is_bosphorus(ifname)
            print(f"  udevadm test {ifname}: {'our gadget' if ours else 'other'} -> {got}")
            assert (got == "bosphorus") == ours, f"{ifname}: named {got!r}, our gadget: {ours}"


def case_install_root():
    """install.sh --root: the files and modes, per-board names replaced by
    name, and --uninstall removing ours only."""
    script = ["sh", str(KIT / "install.sh"), "--root"]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        foreign = root / "etc/udev/rules.d/70-other.rules"
        foreign.parent.mkdir(parents=True)
        foreign.write_text("# another adapter's rule\n")
        subprocess.run([*script, tmp, "--board", "bosphorus-a", "MODEL-0123456789ab",
                        "--board", "bosphorus-b", "MODEL-bbbbbbbbbbbb"], check=True, capture_output=True)
        want = {"etc/udev/rules.d/70-bosphorus-usb.rules": 0o644,
                "etc/udev/rules.d/69-bosphorus-boards.rules": 0o644,
                "etc/NetworkManager/system-connections/bosphorus-usb.nmconnection": 0o600,
                "etc/systemd/network/70-bosphorus-usb.network": 0o644}
        for rel, mode in want.items():
            got = (root / rel).stat().st_mode & 0o777
            assert got == mode, f"{rel}: mode {got:o}, want {mode:o}"
        assert (root / "etc/udev/rules.d/70-bosphorus-usb.rules").read_text() == R
        subprocess.run([*script, tmp, "--board", "bosphorus-a", "MODEL-aaaaaaaaaaaa"],
                       check=True, capture_output=True)
        boards = (root / "etc/udev/rules.d/69-bosphorus-boards.rules").read_text()
        rules = [line for line in boards.splitlines() if line and not line.startswith("#")]
        assert len(rules) == 2, f"per-board rules {rules}"
        assert 'ATTRS{serial}=="MODEL-aaaaaaaaaaaa", NAME="bosphorus-a"' in boards, boards
        assert "MODEL-0123456789ab" not in boards and 'NAME="bosphorus-b"' in boards, boards
        subprocess.run([*script, tmp, "--uninstall"], check=True, capture_output=True)
        left = sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())
        assert left == ["etc/udev/rules.d/70-other.rules"], f"after --uninstall: {left}"


def _fake_usb_net(sysfs, ifname, usb, mac):
    """/sys/class/net/IFNAME of a USB network interface, with the USB device's attributes USB."""
    dev = sysfs / "devices/usb1/1-1" / ifname
    intf = dev / f"{ifname}:1.3"
    (intf / "net" / ifname).mkdir(parents=True)
    for key, value in usb.items():
        (dev / key).write_text(value + "\n")
    net = sysfs / "class/net" / ifname
    net.mkdir(parents=True)
    (net / "address").write_text(mac + "\n")
    (net / "carrier").write_text("1\n")
    (net / "device").symlink_to(intf)


def eui64_link_local(mac):
    """The modified EUI-64 link-local address of MAC (RFC 4291 appendix A),
    computed here independently of check.sh."""
    octets = bytes.fromhex(mac.replace(":", ""))
    iid = bytes([octets[0] ^ 2]) + octets[1:3] + b"\xff\xfe" + octets[3:]
    return str(ipaddress.IPv6Address(b"\xfe\x80" + bytes(6) + iid))


def case_check_script():
    """check.sh on a fake sysfs: it lists our gadget with the board's
    derived link-local address, and not another USB adapter."""
    with tempfile.TemporaryDirectory() as tmp:
        sysfs = Path(tmp)
        _fake_usb_net(sysfs, "bosphorus", KEBAG, "02:11:22:33:44:01")
        _fake_usb_net(sysfs, "eth7", REALTEK, "02:00:00:00:00:55")
        _fake_usb_net(sysfs, "usb9", dict(KEBAG, manufacturer="Raspberry Pi"), "02:aa:bb:cc:dd:01")
        done = subprocess.run(["sh", str(KIT / "check.sh")], capture_output=True, text=True,
                              env={"PATH": "/usr/bin:/bin", "BOSPHORUS_SYSFS": tmp})
        assert done.returncode == 0, f"check.sh exited {done.returncode}: {done.stderr}"
        out = done.stdout
        assert "Board 1" in out and "Board 2" not in out, out
        assert "interface:        bosphorus " in out, out
        assert f"{eui64_link_local('02:11:22:33:44:00')}%bosphorus" in out, out
        assert "eth7" not in out and "usb9" not in out, out
        (sysfs / "class/net/bosphorus").rename(sysfs / "class/net/gone")
        (sysfs / "class/net/gone/device").unlink()
        done = subprocess.run(["sh", str(KIT / "check.sh")], capture_output=True, text=True,
                              env={"PATH": "/usr/bin:/bin", "BOSPHORUS_SYSFS": tmp})
        assert done.returncode == 1 and "No Bosphorus board" in done.stdout, done.stdout


CASES = [
    ("kebag-gadget-add", case_kebag_add),
    ("kebag-gadget-change", case_kebag_change),
    ("kebag-gadget-remove", case_kebag_remove),
    ("foreign-manufacturer", case_foreign_manufacturer),
    ("missing-manufacturer", case_missing_manufacturer),
    ("realtek-adapter", case_realtek_adapter),
    ("foreign-vid-pid", case_foreign_vid_pid),
    ("split-attrs-not-same-parent", case_split_attrs),
    ("wrong-subsystem", case_wrong_subsystem),
    ("non-usb-device", case_non_usb_device),
    ("per-board-rule", case_per_board_rule),
    ("board-rule-bad-input", case_board_rule_bad_input),
    ("kebag-specific-rule-lines", case_kebag_specific_lines),
    ("nmconnection-profile", case_nmconnection_profile),
    ("networkd-profile", case_networkd_profile),
    ("udevadm-verify", case_udevadm_verify),
    ("nmcli-keyfile-verify", case_nmcli_keyfile),
    ("udevadm-test-real-devices", case_udevadm_test_real_devices),
    ("install-root", case_install_root),
    ("check-script", case_check_script),
]


def _run_case(name, fn):
    try:
        fn()
    except Skip as exc:
        print(str(exc))
        return True
    except Exception as exc:  # noqa: BLE001 - reported as a case failure
        print(f"FAIL {name}: {exc}")
        return False
    print(f"ok {name}")
    return True


def main():
    failures = sum(0 if _run_case(name, fn) else 1
                   for name, fn in CASES)
    print(f"host kit: {len(CASES)} cases, {failures} failures")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())