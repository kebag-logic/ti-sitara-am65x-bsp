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

PART C: the NetworkManager profile (bosphorus-usb.nmconnection.in, filled
as install.sh enrols a board) and the systemd-networkd profile
(70-bosphorus-usb.network) are parsed, their settings checked, and a model
of each manager's matching decides which links they apply to: the board
only, never a link merely named like it.  When udevadm and nmcli are
available, the rules and the profile are verified with them; otherwise
those cases print a skip line, counted in the summary.

Case udevadm-test-real-devices runs the real udev (udevadm test, a simulation) on this computer's
own interfaces when its udevadm supports it.

Run: python3 validation/host-linux/test_host_kit.py - exit 0 when all cases pass, 1 otherwise.
"""

import configparser
import fnmatch
import hashlib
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
# What the rule sets on our gadget, and on nothing else.
OUR_ENV = {"BOSPHORUS_USB": "1", LINK_LOCAL_ENV: "1"}
SAMPLE_MAC = "02:11:22:33:44:01"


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
    expect(evaluate(R, usb_device()), "bosphorus", OUR_ENV)


def case_kebag_change():
    expect(evaluate(R, usb_device(action="change")), None, OUR_ENV)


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


def render_profile(mac=SAMPLE_MAC):
    """The NetworkManager profile install.sh writes for a board with MAC: the
    template with its fields filled, as install.sh's sed does it."""
    text = (KIT / "bosphorus-usb.nmconnection.in").read_text()
    out = []
    for line in text.splitlines(keepends=True):
        if not line.startswith("#"):
            line = (line.replace("@MACHEX@", mac.replace(":", "")).replace("@MAC@", mac)
                    .replace("@UUID@", "12345678-1234-3234-8234-123456789abc"))
        out.append(line)
    return "".join(out)


def _ini(text):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.optionxform = str
    cfg.read_string(text)
    return cfg


def nm_profile_applies(cfg, device):
    """NetworkManager's choice, for the keys a profile here may carry: every
    present restriction must hold (connection.interface-name, match
    interface-name and driver, ethernet mac-address). Any other [match] key
    is an error, so the model cannot silently ignore one."""
    conn = cfg["connection"] if cfg.has_section("connection") else {}
    if "interface-name" in conn and conn["interface-name"] != device["name"]:
        return False
    if cfg.has_section("match"):
        for key, value in cfg["match"].items():
            values = [v for v in value.split(";") if v]
            if key == "interface-name":
                if not any(fnmatch.fnmatch(device["name"], v) for v in values):
                    return False
            elif key == "driver":
                if device["driver"] not in values:
                    return False
            else:
                raise ValueError(f"[match] {key}: not in this model")
    if cfg.has_section("ethernet") and "mac-address" in cfg["ethernet"]:
        if cfg["ethernet"]["mac-address"].lower() != device["mac"].lower():
            return False
    return True


def networkd_applies(cfg, device):
    """systemd-networkd's [Match], for Name (globs, any), Property (KEY=VALUE,
    all) and Driver (any): every present key must hold. Other keys are an
    error."""
    for key, value in cfg["Match"].items():
        words = value.split()
        if key == "Name":
            ok = any(fnmatch.fnmatch(device["name"], w) for w in words)
        elif key == "Property":
            ok = all(device["env"].get(w.split("=", 1)[0]) == w.split("=", 1)[1] for w in words)
        elif key == "Driver":
            ok = device["driver"] in words
        else:
            raise ValueError(f"[Match] {key}: not in this model")
        if not ok:
            return False
    return True


def managed_devices():
    """The cases both managers face: our board under its name, under a
    kernel name, and links that only look like it."""
    ours = evaluate(R, usb_device())["env"]
    return [
        ("our board", dict(name="bosphorus", driver="cdc_ncm", mac=SAMPLE_MAC, env=ours), True),
        ("our second board, kernel name", dict(name="usb3", driver="cdc_ncm", mac=SAMPLE_MAC, env=ours), True),
        ("veth bosphorus-old", dict(name="bosphorus-old", driver="veth", mac="02:00:00:00:aa:01",
                                    env=evaluate(R, usb_device(parents=[{"vendor": "0x1af4"}]))["env"]), False),
        ("non-USB link named exactly bosphorus", dict(name="bosphorus", driver="veth", mac="02:00:00:00:aa:02",
                                                       env={}), False),
        ("USB Ethernet named bosphorus-x", dict(name="bosphorus-x", driver="r8152", mac="02:00:00:00:aa:03",
                                                env=evaluate(R, usb_device(attrs=REALTEK))["env"]), False),
        ("veth with our board's MAC", dict(name="bosphorus", driver="veth", mac=SAMPLE_MAC, env={}), False),
    ]


def case_nmconnection_profile():
    """The enrolled profile: link-local only, and bound to the enrolled board
    (its MAC and the USB network drivers), never to a name."""
    cfg = _ini(render_profile())
    assert _opt(_section(cfg, "ipv4"), "method").strip() == "disabled"
    assert _opt(_section(cfg, "ipv6"), "method").strip() == "link-local"
    assert _never_default_true(cfg), "never-default is not true"
    assert "interface-name" not in cfg["connection"], "[connection] interface-name binds to a name"
    # The profile follows the enrolled board's MAC, whatever its name.
    for what, device, want in managed_devices():
        got = nm_profile_applies(cfg, device)
        assert got == want, f"NetworkManager profile on {what}: applies {got}, want {want}"


def case_networkd_profile():
    """The networkd file: link-local only, for every device our rule marked
    (BOSPHORUS_USB=1), never for a device only named like ours."""
    cfg = _read_profile("70-bosphorus-usb.network")
    net = _section(cfg, "Network")
    assert _opt(net, "DHCP").strip().lower() in ("no", "false")
    assert _opt(net, "IPv6AcceptRA").strip().lower() in ("no", "false")
    assert _opt(net, "LinkLocalAddressing").strip().lower() == "ipv6"
    for what, device, want in managed_devices():
        got = networkd_applies(cfg, device)
        assert got == want, f"networkd file on {what}: applies {got}, want {want}"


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
    keyfile = render_profile()
    # A neutral property, so the command itself overrides nothing we check.
    name = "bosphorus-usb-" + SAMPLE_MAC.replace(":", "")
    cmd = ["nmcli", "--offline", "connection", "modify", "connection.id", name]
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


def _stub_bin(tmp):
    """A PATH on which install.sh believes it runs as root (id -u prints 0)
    and whose udevadm, nmcli, networkctl, systemctl, install and rm only
    record their call: what install.sh would have changed on the system."""
    stub = Path(tmp) / "bin"
    stub.mkdir()
    calls = Path(tmp) / "calls"
    for name in ("udevadm", "nmcli", "networkctl", "systemctl", "install", "rm"):
        (stub / name).write_text(f'#!/bin/sh\necho "{name} $*" >> "{calls}"\n')
        (stub / name).chmod(0o755)
    (stub / "id").write_text("#!/bin/sh\necho 0\n")
    (stub / "id").chmod(0o755)
    return f"{stub}:/usr/bin:/bin", calls


def _fake_sysfs(tmp):
    """Our board, a non-USB link named bosphorus-old, a USB Ethernet adapter."""
    sysfs = Path(tmp) / "sys"
    _fake_usb_net(sysfs, "bosphorus", KEBAG, SAMPLE_MAC)
    _fake_usb_net(sysfs, "eth7", REALTEK, "02:00:00:00:00:55")
    old = sysfs / "class/net/bosphorus-old"
    old.mkdir(parents=True)
    (old / "address").write_text("02:00:00:00:aa:01\n")
    return sysfs


def case_install_root():
    """install.sh --root: the files and modes; no NetworkManager profile
    without --enroll (a package has no board), with it one per board found
    (our board only); per-board names replaced by name; --uninstall removing
    ours only."""
    script = ["sh", str(KIT / "install.sh"), "--root"]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "root"
        env = dict(PATH="/usr/bin:/bin", BOSPHORUS_SYSFS=str(_fake_sysfs(tmp)))
        foreign = root / "etc/udev/rules.d/70-other.rules"
        foreign.parent.mkdir(parents=True)
        foreign.write_text("# another adapter's rule\n")
        subprocess.run([*script, str(root), "--board", "bosphorus-a", "MODEL-0123456789ab",
                        "--board", "bosphorus-b", "MODEL-bbbbbbbbbbbb"], check=True, capture_output=True, env=env)
        profiles = "etc/NetworkManager/system-connections"
        assert not (root / profiles).exists(), "--root without --enroll enrolled the build computer's boards"
        subprocess.run([*script, str(root), "--enroll"], check=True, capture_output=True, env=env)
        want = {"etc/udev/rules.d/70-bosphorus-usb.rules": 0o644,
                "etc/udev/rules.d/69-bosphorus-boards.rules": 0o644,
                f"{profiles}/bosphorus-usb-{SAMPLE_MAC.replace(':', '')}.nmconnection": 0o600,
                "etc/systemd/network/70-bosphorus-usb.network": 0o644}
        for rel, mode in want.items():
            got = (root / rel).stat().st_mode & 0o777
            assert got == mode, f"{rel}: mode {got:o}, want {mode:o}"
        written = sorted(p.name for p in (root / profiles).iterdir())
        assert written == [f"bosphorus-usb-{SAMPLE_MAC.replace(':', '')}.nmconnection"], written
        profile = (root / profiles / written[0]).read_text()
        assert profile == render_profile().replace("12345678-1234-3234-8234-123456789abc",
                                                   _opt(_ini(profile)["connection"], "uuid")), profile
        assert (root / "etc/udev/rules.d/70-bosphorus-usb.rules").read_text() == R
        subprocess.run([*script, str(root), "--board", "bosphorus-a", "MODEL-aaaaaaaaaaaa"],
                       check=True, capture_output=True, env=env)
        boards = (root / "etc/udev/rules.d/69-bosphorus-boards.rules").read_text()
        rules = [line for line in boards.splitlines() if line and not line.startswith("#")]
        assert len(rules) == 2, f"per-board rules {rules}"
        assert 'ATTRS{serial}=="MODEL-aaaaaaaaaaaa", NAME="bosphorus-a"' in boards, boards
        assert "MODEL-0123456789ab" not in boards and 'NAME="bosphorus-b"' in boards, boards
        subprocess.run([*script, str(root), "--uninstall"], check=True, capture_output=True, env=env)
        left = sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())
        assert left == ["etc/udev/rules.d/70-other.rules"], f"after --uninstall: {left}"


def case_uninstall_keeps_other_profiles():
    """--uninstall removes a profile only when enrolment wrote it (its file
    name and the uuid enrolment gives that MAC): a hand-made profile with a
    similar name, or one with a MAC-like name and another uuid, stays."""
    script = ["sh", str(KIT / "install.sh"), "--root"]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "root"
        root.mkdir()
        env = dict(PATH="/usr/bin:/bin", BOSPHORUS_SYSFS=str(_fake_sysfs(tmp)))
        subprocess.run([*script, str(root), "--enroll"], check=True, capture_output=True, env=env)
        profiles = root / "etc/NetworkManager/system-connections"
        hand = "[connection]\nid=lab\nuuid=0b0b0b0b-0000-4000-8000-000000000001\ntype=ethernet\n"
        kept = ["bosphorus-usb-lab.nmconnection", "bosphorus-usb-0211223344aa.nmconnection",
                "bosphorus-usb.nmconnection"]
        for name in kept:
            (profiles / name).write_text(hand)
        done = subprocess.run([*script, str(root), "--uninstall"], capture_output=True, text=True, env=env)
        assert done.returncode == 0, done.stderr
        left = sorted(p.name for p in profiles.iterdir())
        assert left == sorted(kept), f"after --uninstall: {left}"


def case_install_root_is_live():
    """A staging directory that is the live root by another path (a symlink
    to /, "//") is refused, for install, --uninstall and --enroll, before
    anything is written or reloaded."""
    with tempfile.TemporaryDirectory() as tmp:
        path, calls = _stub_bin(tmp)
        link = Path(tmp) / "stage"
        link.symlink_to("/")
        for root in (str(link), "//", str(link) + "/."):
            for extra in ([], ["--uninstall"], ["--enroll"]):
                done = subprocess.run(["sh", str(KIT / "install.sh"), "--root", root, *extra],
                                      capture_output=True, text=True,
                                      env={"PATH": path, "BOSPHORUS_SYSFS": str(Path(tmp) / "nosys")})
                assert not calls.exists(), f"--root {root} {extra} went to the live system: {calls.read_text()}"
                assert done.returncode != 0, f"--root {root} {extra}: exit 0"
                assert "live system" in done.stderr, f"--root {root} {extra}: {done.stderr!r}"


def case_install_option_conflicts():
    """--enroll writes profiles only: given with --board or --uninstall it is
    refused, before anything is written, rather than one of them ignored."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "root"
        root.mkdir()
        env = dict(PATH="/usr/bin:/bin", BOSPHORUS_SYSFS=str(_fake_sysfs(tmp)))
        for args in (["--enroll", "--board", "bosphorus-a", "S1"], ["--board", "bosphorus-a", "S1", "--enroll"],
                     ["--enroll", "--uninstall"], ["--uninstall", "--enroll"]):
            done = subprocess.run(["sh", str(KIT / "install.sh"), "--root", str(root), *args],
                                  capture_output=True, text=True, env=env)
            assert done.returncode != 0 and "separately" in done.stderr, f"{args}: {done.returncode} {done.stderr!r}"
            assert not any(root.iterdir()), f"{args} wrote {sorted(root.rglob('*'))}"


def case_enroll_set_mac():
    """Enrolment warns when the board's MAC was set on this computer (cloned
    or random, addr_assign_type not 0): the profile follows that MAC."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "root"
        root.mkdir()
        sysfs = _fake_sysfs(tmp)
        env = dict(PATH="/usr/bin:/bin", BOSPHORUS_SYSFS=str(sysfs))
        assign = sysfs / "class/net/bosphorus/addr_assign_type"
        for value, warned in (("0", False), ("3", True)):
            assign.write_text(value + "\n")
            done = subprocess.run(["sh", str(KIT / "install.sh"), "--root", str(root), "--enroll"],
                                  capture_output=True, text=True, env=env)
            assert done.returncode == 0, done.stderr
            assert ("set on this computer" in done.stderr) == warned, f"addr_assign_type {value}: {done.stderr!r}"


def case_install_empty_root():
    """--root "" is refused, installing and uninstalling: an empty staging
    directory never means the live system."""
    with tempfile.TemporaryDirectory() as tmp:
        path, calls = _stub_bin(tmp)
        for extra in ([], ["--uninstall"], ["--enroll"]):
            done = subprocess.run(["sh", str(KIT / "install.sh"), "--root", "", *extra],
                                  capture_output=True, text=True, env={"PATH": path})
            assert not calls.exists(), f"--root '' {extra} went to the live system: {calls.read_text()}"
            assert done.returncode != 0, f"--root '' {extra}: exit 0"
            assert "--root needs a directory" in done.stderr, f"--root '' {extra}: {done.stderr!r}"


def case_board_fields():
    """Per-board names are replaced by serial or name, compared field by
    field: a serial such as "0104", which every rule's text contains, keeps
    the other boards. Two names for one serial, or one name for two serials,
    in one call are refused before anything is written."""
    script = ["sh", str(KIT / "install.sh"), "--root"]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "root"
        root.mkdir()
        env = dict(PATH="/usr/bin:/bin", BOSPHORUS_SYSFS=str(Path(tmp) / "nosys"))
        subprocess.run([*script, str(root), "--board", "bosphorus-a", "MODEL-0123456789ab",
                        "--board", "bosphorus-b", "MODEL-bbbbbbbbbbbb"], check=True, capture_output=True, env=env)
        subprocess.run([*script, str(root), "--board", "bosphorus-c", "0104"],
                       check=True, capture_output=True, env=env)
        boards = (root / "etc/udev/rules.d/69-bosphorus-boards.rules").read_text()
        for name in ("bosphorus-a", "bosphorus-b", "bosphorus-c"):
            assert f'NAME="{name}"' in boards, f"{name} lost: {boards}"
        before = boards
        for args in (["--board", "bosphorus-d", "S1", "--board", "bosphorus-d", "S2"],
                     ["--board", "bosphorus-d", "S1", "--board", "bosphorus-e", "S1"]):
            done = subprocess.run([*script, str(root), *args], capture_output=True, text=True, env=env)
            assert done.returncode != 0 and "conflicts" in done.stderr, f"{args}: {done.returncode} {done.stderr!r}"
            assert (root / "etc/udev/rules.d/69-bosphorus-boards.rules").read_text() == before, args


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
        assert "inferred" in out, out
        done = subprocess.run(["sh", str(KIT / "check.sh"), "--list"], capture_output=True, text=True,
                              env={"PATH": "/usr/bin:/bin", "BOSPHORUS_SYSFS": tmp})
        assert done.stdout == f"bosphorus 02:11:22:33:44:01 {KEBAG['serial']}\n", done.stdout
        (sysfs / "class/net/bosphorus").rename(sysfs / "class/net/gone")
        (sysfs / "class/net/gone/device").unlink()
        done = subprocess.run(["sh", str(KIT / "check.sh")], capture_output=True, text=True,
                              env={"PATH": "/usr/bin:/bin", "BOSPHORUS_SYSFS": tmp})
        assert done.returncode == 1 and "No Bosphorus board" in done.stdout, done.stdout


# sha256 of internal tool and reviewer names that public material never
# carries; kept as digests so this file does not name them either.
INTERNAL_NAME_DIGESTS = {
    "693b286515bd1dd00865e7b60e4e53556537bbe4b1cc90ab608d94eb7c56fdc6",
    "e12ce8285efc67c6d93d3a122e2589ed95089bcbb775ba5634d94e2b8385db07",
    "09cf980b5ff304ac11b7f6d2c5c263da2a867425798ef5cc5d2ebcf55c4fcd23",
    "8cfde6efdfc4ed5ab1f6acbbd1ba49bf31932f84d0a4c090eb41c7d151e8b180",
}


def case_public_wording():
    """The kit, its guide and this test cite no internal reviewer or tool
    name and no review-round citation: a public reader cannot follow
    them."""
    files = sorted(KIT.iterdir()) + [KIT.parents[1] / "docs/linux-hosts.md", Path(__file__)]
    for path in files:
        text = path.read_text()
        for word in set(re.findall(r"[A-Za-z]+", text)):
            digest = hashlib.sha256(word.lower().encode()).hexdigest()
            assert digest not in INTERNAL_NAME_DIGESTS, f"{path.name}: an internal name ({digest[:8]})"
        cite = re.search(r"PR #\d+ R\d", text)
        assert not cite, f"{path.name}: a review-round citation {cite.group(0)!r}"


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
    ("public-wording", case_public_wording),
    ("install-empty-root", case_install_empty_root),
    ("install-root-is-live", case_install_root_is_live),
    ("uninstall-keeps-other-profiles", case_uninstall_keeps_other_profiles),
    ("install-option-conflicts", case_install_option_conflicts),
    ("enroll-set-mac", case_enroll_set_mac),
    ("board-names-by-field", case_board_fields),
    ("check-script", case_check_script),
]


def _run_case(name, fn):
    """ok, skip or fail, printed; returns that word."""
    try:
        fn()
    except Skip as exc:
        print(str(exc))
        return "skip"
    except Exception as exc:  # noqa: BLE001 - reported as a case failure
        print(f"FAIL {name}: {exc}")
        return "fail"
    print(f"ok {name}")
    return "ok"


def main():
    results = [_run_case(name, fn) for name, fn in CASES]
    failures, skipped = results.count("fail"), results.count("skip")
    # A skip is a tool this computer lacks: the summary says how many did not run.
    print(f"host kit: {len(CASES)} cases, {failures} failures, {skipped} skipped")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())