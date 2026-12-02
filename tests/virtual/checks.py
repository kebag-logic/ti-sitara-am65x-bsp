# SPDX-License-Identifier: Apache-2.0
"""The control-plane smoke set, run against one booted guest.

Each check returns PASS, FAIL or SKIP with one line saying why. A check SKIPs
when the image does not carry what it tests (the AVDECC entity daemon, the USB
control relay, the gadget script), and the line names the missing piece. A
check that needs an earlier one's result (the entity ADP discovered, the
configuration AECP read) SKIPs when that check could not give it: the line then
repeats the earlier SKIP's missing piece, or names the earlier check that
FAILed. Requirements VT-2 and VT-3 of docs/virtual-testing.md.
"""

from __future__ import annotations

import os
import re
import struct
from dataclasses import dataclass, field

import avdecc as av
from image import ETH_MAC
from machine import Machine

ENTITY_MAC = bytes.fromhex(ETH_MAC.replace(":", ""))
# The host's own MACs on each link: a controller on the Ethernet side, and the
# USB host's end of the gadget network on the other.
CONTROLLER_MAC = bytes.fromhex("025654000002")
USB_HOST_MAC = bytes.fromhex("025654000102")
CONTROLLER_ID = av.entity_id_from_mac(CONTROLLER_MAC)
AECP_WAIT_S = 2.0  # TCG answers well past 1722.1's 250 ms command timeout
AECP_TRIES = 3
DISCOVERY_S = 30.0
# The CONTROL descriptors scanned for IDENTIFY: an entity has a handful, and
# each read costs a round trip under TCG, so a count past this is a defect.
MAX_CONTROLS = 64
NO_UDC = "virtual-test-no-udc"
# What configfs-gadget's guest script prints, one KEY=value line each; a
# missing key means the script stopped early.
GADGET_KEYS = ("profile", "up_rc", "up_err", "udc_refused", "functions", "links", "udc",
               "down_rc", "after")
# configfs-gadget's guest program, one step per line; Console.run runs it in a
# subshell, as one line. Each step says why it is there.
GADGET_SCRIPT = "; ".join((
    # The gadget profile S99usb_gadgets would use: the bridge's (AVB_GADGET_ENV in
    # avb.env) when the image has one, else tdm8.env.
    "env=/etc/tdm8/tdm8.env",
    "if [ -r /etc/avb/avb.env ]; then . /etc/avb/avb.env; "
    "[ -n \"${AVB_GADGET_ENV:-}\" ] && [ -r \"$AVB_GADGET_ENV\" ] && env=$AVB_GADGET_ENV; fi",
    "echo profile=$env",
    # tdm8-uac2.sh reads its environment, then that profile: the absent UDC's name
    # goes at the end of a copy, where it overrides the profile's own.
    f"{{ cat $env; echo TDM8_UDC={NO_UDC}; }} > /tmp/vt-gadget.env",
    "export TDM8_ENV=/tmp/vt-gadget.env",
    # Start from no gadget: rcS may have built one, and the check must see this run's.
    "/usr/sbin/tdm8-uac2.sh gadget-down >/dev/null 2>&1",
    # The kernel's refusal is a dmesg line: count the lines first, to read only
    # what gadget-up adds.
    "logged=$(dmesg | wc -l)",
    "/usr/sbin/tdm8-uac2.sh gadget-up 2>/tmp/vt-gadget.err; echo up_rc=$?",
    # The error output, joined with | so it stays on its KEY=value line.
    "echo up_err=$(tr '\\n' '|' < /tmp/vt-gadget.err)",
    "echo udc_refused=$(dmesg | tail -n +$((logged + 1)) | grep -c \"couldn't find an available UDC\")",
    "g=/sys/kernel/config/usb_gadget/g",
    # A configuration's links are named function.instance, so grep '\\.' keeps
    # them and drops its attributes (MaxPower, bmAttributes, strings).
    "echo functions=$(ls $g/functions); echo links=$(ls $g/configs/*/ | grep '\\.')",
    "echo udc=$(cat $g/UDC)",
    "for f in $g/functions/ncm.*; do [ -d $f ] && echo ncm_id=$(cat $f/os_desc/interface.ncm/compatible_id); done",
    # The teardown must succeed and remove the gadget directory.
    "/usr/sbin/tdm8-uac2.sh gadget-down >/dev/null 2>&1; echo down_rc=$?",
    "[ -d $g ] && echo after=left || echo after=removed",
))


@dataclass
class Result:
    """One check's outcome: verdict is PASS, FAIL or SKIP; detail's first line says why."""

    name: str
    verdict: str
    detail: str
    data: dict = field(default_factory=dict)


class SmokeSet:
    """The checks against one machine, in the order run() runs them."""

    # Each name is a method below, with "-" for "_"; run.py's --require reads this list.
    CHECKS = ("guest", "configfs-gadget", "adp-discovery", "aecp-descriptors", "identify", "relay-untag")

    def __init__(self, machine: Machine):
        self.machine = machine
        self.results: dict[str, Result] = {}
        self.entity: av.Adpdu | None = None
        self.configuration: int | None = None
        self.counts: dict[int, int] = {}
        self.sequence = 0

    def run(self) -> list[Result]:
        """Every check in order; a check that raises is a FAIL that names the exception."""
        for name in self.CHECKS:
            try:
                result = getattr(self, name.replace("-", "_"))()
            except Exception as error:  # a broken check is a FAIL, never a crash of the set
                result = Result(name, "FAIL", f"{type(error).__name__}: {error}")
            self.results[name] = result
        return list(self.results.values())

    # -- helpers ---------------------------------------------------------------------------------

    def _has(self, path: str) -> bool:
        """Whether the guest has an executable file at path."""
        return self.machine.run(f"[ -x {path} ]")[0] == 0

    def _blocked(self, name: str, earlier: str, lacking: str) -> Result:
        """The SKIP of a check that needs what the earlier check did not give.

        It repeats the earlier SKIP's missing piece, or names the earlier FAIL.
        """
        before = self.results[earlier]
        if before.verdict == "SKIP":
            return Result(name, "SKIP", before.detail)
        return Result(name, "SKIP", f"not run: {earlier} FAILed, so there is {lacking}")

    def _rejected(self, response: av.AemResponse, command_type: int) -> str | None:
        """Why a response to this controller's current command is not the entity's answer."""
        if response.destination != CONTROLLER_MAC:
            return f"sent to {response.destination.hex(':')}, not the controller"
        if response.source != self.entity.source:
            return f"sent from {response.source.hex(':')}, not the entity's {self.entity.source.hex(':')}"
        if response.target_entity_id != self.entity.entity_id:
            return f"target_entity_id 0x{response.target_entity_id:016x} is not the entity"
        if response.command_type != command_type or response.unsolicited:
            unsolicited = " (unsolicited)" if response.unsolicited else ""
            return (f"command_type 0x{response.command_type:04x}{unsolicited} is not the response "
                    f"to 0x{command_type:04x}")
        return None

    def _aem(self, command_type: int, payload: bytes) -> av.AemResponse:
        """One AEM command to the discovered entity, retried; the entity's response.

        A response counts only when it is addressed to this controller (controller
        ID and sequence ID), comes from the entity, and names the command.
        """
        self.sequence = (self.sequence + 1) & 0xFFFF
        frame = av.aem_command(self.entity.source, CONTROLLER_MAC, self.entity.entity_id,
                               CONTROLLER_ID, self.sequence, command_type, payload)
        rejected = []

        def answers(raw: bytes) -> bool:
            """Whether a frame is the entity's valid answer; a rejected one is kept for the error."""
            response = av.parse_aem_response(raw)
            if (response is None or response.controller_entity_id != CONTROLLER_ID
                    or response.sequence_id != self.sequence):
                return False  # another controller's traffic, or another command's
            why = self._rejected(response, command_type)
            if why:
                rejected.append(why)
            return why is None

        for _ in range(AECP_TRIES):
            self.machine.eth.send(frame)
            raw = self.machine.eth.wait_for(AECP_WAIT_S, answers)
            if raw is not None:
                return av.parse_aem_response(raw)
        why = f"; a response was rejected: {rejected[-1]}" if rejected else ""
        raise TimeoutError(f"no valid AEM response to command 0x{command_type:04x}{why}")

    def _descriptor(self, descriptor_type: int, index: int, configuration: int = 0) -> bytes:
        """The descriptor READ_DESCRIPTOR returns, checked to be the one requested."""
        response = self._aem(av.CMD_READ_DESCRIPTOR,
                             av.read_descriptor(descriptor_type, index, configuration))
        if response.status != av.STATUS_SUCCESS:
            raise ValueError(f"READ_DESCRIPTOR 0x{descriptor_type:04x}/{index}: status {response.status}")
        return av.descriptor_of(response.payload, descriptor_type, index, configuration)

    # -- the checks ------------------------------------------------------------------------------

    def guest(self) -> Result:
        """The guest is the board's software on the virt machine: aarch64, 4 CPUs, both ports."""
        rc, out = self.machine.run("uname -m; uname -r; uname -v; "
                                   "grep -c ^processor /proc/cpuinfo; ls /sys/class/net")
        lines = out.split("\n")
        if rc or len(lines) < 4:
            return Result("guest", "FAIL", f"identity commands failed: {out.strip()}")
        arch, release, version, cpus = lines[:4]
        nets = set(lines[4:])
        data = {"release": release, "preempt_rt": "PREEMPT_RT" in version, "cpus": cpus}
        problems = [text for bad, text in ((arch != "aarch64", f"machine {arch}"),
                                           (cpus != "4", f"{cpus} CPUs"),
                                           (not {"eth0", "usb0"} <= nets, "eth0/usb0 missing"))
                    if bad]
        if problems:
            return Result("guest", "FAIL", "; ".join(problems), data)
        kind = "PREEMPT_RT" if data["preempt_rt"] else "non-RT"
        return Result("guest", "PASS", f"{release} ({kind}), 4 CPUs, eth0 and usb0", data)

    def configfs_gadget(self) -> Result:
        """The image's gadget script builds its whole gadget in configfs; only binding fails.

        The binding must fail because no UDC has the name given: the kernel then
        logs that it found no available UDC. Any other gadget-up error, a missing
        status line or a failed teardown is a FAIL.
        """
        name = "configfs-gadget"
        if not self._has("/usr/sbin/tdm8-uac2.sh"):
            return Result(name, "SKIP", "the image has no USB gadget script (tdm8-uac2.sh)")
        _, out = self.machine.run(GADGET_SCRIPT, 120)
        found = dict(re.findall(r"^(\w+)=(.*)$", out, re.M))
        missing = [key for key in GADGET_KEYS if key not in found]
        if missing:
            return Result(name, "FAIL", f"the gadget script stopped early: no {', '.join(missing)}"
                                        f"\n{out.strip()}")
        functions = found["functions"].split()
        links = found["links"].split()
        net = [f for f in functions if f.startswith(("ncm.", "ecm."))]
        problems = []
        if found["up_rc"] == "0":
            problems.append(f"binding to the absent UDC {NO_UDC} succeeded")
        elif found["udc_refused"] in ("", "0"):
            problems.append(f"gadget-up failed (status {found['up_rc']}) without the kernel refusing "
                            f"the absent UDC: {found['up_err'] or 'no error output'}")
        if not any(f.startswith("uac2.") for f in functions) or not net:
            problems.append(f"functions {functions or 'none'}: want uac2 and ncm or ecm")
        if sorted(links) != sorted(functions):
            problems.append(f"configuration links {links} differ from functions {functions}")
        if found["udc"]:
            problems.append(f"UDC attribute is {found['udc']!r}")
        if any(f.startswith("ncm.") for f in net) and not found.get("ncm_id", "").startswith("WINNCM"):
            problems.append("NCM has no WINNCM compatible ID")
        if found["down_rc"] != "0":
            problems.append(f"gadget-down failed (status {found['down_rc']})")
        if found["after"] != "removed":
            problems.append("gadget-down left the gadget behind")
        data = {"profile": found["profile"], "functions": functions, "up_err": found["up_err"]}
        if problems:
            return Result(name, "FAIL", "; ".join(problems) + f"\n{out.strip()}", data)
        return Result(name, "PASS", f"{' + '.join(functions)} linked, the kernel refused the absent UDC, "
                                    "torn down", data)

    def adp_discovery(self) -> Result:
        """The entity answers ENTITY_DISCOVER on eth0 with ENTITY_AVAILABLE (1722.1 clause 6.2.4)."""
        name = "adp-discovery"
        if not self._has("/usr/sbin/milan-ctrld"):
            return Result(name, "SKIP", "the image has no AVDECC entity daemon (milan-ctrld)")
        if self.machine.run("pidof milan-ctrld")[0]:
            _, log = self.machine.run("/etc/init.d/S95avb status 2>&1 | tail -20")
            return Result(name, "FAIL", f"milan-ctrld is installed but not running:\n{log.strip()}")

        def available(raw: bytes) -> bool:
            """Whether a frame is the entity's ENTITY_AVAILABLE to the ADP multicast."""
            adp = av.parse_adp(raw)
            return (adp is not None and adp.source == ENTITY_MAC and adp.destination == av.ADP_MULTICAST
                    and adp.message_type == av.ADP_ENTITY_AVAILABLE)

        self.machine.eth.drain()
        for _ in range(int(DISCOVERY_S)):
            self.machine.eth.send(av.adp_discover(CONTROLLER_MAC))
            raw = self.machine.eth.wait_for(1.0, available)
            if raw is not None:
                self.entity = av.parse_adp(raw)
                data = {"entity_id": f"0x{self.entity.entity_id:016x}",
                        "entity_model_id": f"0x{self.entity.entity_model_id:016x}"}
                return Result(name, "PASS", f"entity {data['entity_id']}, model {data['entity_model_id']}", data)
        return Result(name, "FAIL", f"no ENTITY_AVAILABLE from {ETH_MAC} to the ADP multicast "
                                    f"in {DISCOVERY_S:.0f} s")

    def aecp_descriptors(self) -> Result:
        """READ_DESCRIPTOR returns the ENTITY and its current CONFIGURATION (clause 7.4.5)."""
        name = "aecp-descriptors"
        if self.entity is None:
            return self._blocked(name, "adp-discovery", "no entity to address")
        entity = av.parse_entity_descriptor(self._descriptor(av.DESCRIPTOR_ENTITY, 0))
        if entity["entity_id"] != self.entity.entity_id:
            return Result(name, "FAIL", f"ENTITY descriptor names 0x{entity['entity_id']:016x}, "
                                        f"ADP 0x{self.entity.entity_id:016x}")
        current = entity["current_configuration"]
        self.counts = av.descriptor_counts(self._descriptor(av.DESCRIPTOR_CONFIGURATION, current))
        self.configuration = current
        data = {"entity_name": entity["entity_name"], "firmware_version": entity["firmware_version"],
                "current_configuration": current,
                "descriptor_counts": {f"0x{k:04x}": v for k, v in sorted(self.counts.items())}}
        return Result(name, "PASS", f"\"{entity['entity_name']}\", configuration "
                                    f"{current} with {len(self.counts)} descriptor types", data)

    def identify(self) -> Result:
        """The IDENTIFY control follows SET_CONTROL and reads back through GET_CONTROL (clause 7.4.25-26).

        The CONTROL descriptors are read from the current configuration. When
        ADP says identify_control_index is valid, it must name one of its
        IDENTIFY controls, and that one is tested. Without it, the configuration
        must have exactly one, as nothing says which of several to test.
        """
        name = "identify"
        if self.configuration is None:
            return self._blocked(name, "aecp-descriptors", "no configuration to read")
        controls = self.counts.get(av.DESCRIPTOR_CONTROL, 0)
        if controls > MAX_CONTROLS:
            return Result(name, "FAIL", f"{controls} CONTROL descriptors, more than the {MAX_CONTROLS} scanned")
        identify = [i for i in range(controls)
                    if av.control_type(self._descriptor(av.DESCRIPTOR_CONTROL, i, self.configuration))
                    == av.CONTROL_TYPE_IDENTIFY]
        if not identify:
            return Result(name, "FAIL", f"configuration {self.configuration} has no IDENTIFY control")
        named = self.entity.identify_control_index
        index = named if named in identify else identify[0]
        if (self.entity.entity_capabilities & av.AEM_IDENTIFY_CONTROL_INDEX_VALID
                and self.entity.identify_control_index != index):
            return Result(name, "FAIL", f"ADP names IDENTIFY control {self.entity.identify_control_index}, "
                                        f"the descriptors control {', '.join(map(str, identify))}")
        if not self.entity.entity_capabilities & av.AEM_IDENTIFY_CONTROL_INDEX_VALID and len(identify) > 1:
            return Result(name, "FAIL", f"IDENTIFY controls {identify}, and ADP marks no "
                                        "identify_control_index valid to choose one")
        seen = []
        for command, value in ((av.CMD_SET_CONTROL, 255), (av.CMD_GET_CONTROL, None),
                               (av.CMD_SET_CONTROL, 0), (av.CMD_GET_CONTROL, None)):
            response = self._aem(command, av.control_payload(index, None if value is None else bytes([value])))
            if response.status != av.STATUS_SUCCESS:
                return Result(name, "FAIL", f"command 0x{command:04x} status {response.status}")
            seen.append(av.identify_value(response.payload, index))
        if seen != [255, 255, 0, 0]:
            return Result(name, "FAIL", f"IDENTIFY values {seen}, want [255, 255, 0, 0]")
        return Result(name, "PASS", f"CONTROL {index} set and read back 255, then 0", {"control_index": index})

    def relay_untag(self) -> Result:
        """The USB control relay copies AVDECC both ways, untags toward usb0, and blocks media."""
        name = "relay-untag"
        if not self._has("/usr/sbin/control-relay.sh"):
            return Result(name, "SKIP", "the image has no USB control relay (control-relay.sh)")
        rc, status = self.machine.run("/usr/sbin/control-relay.sh status")
        if rc:
            return Result(name, "FAIL", f"control-relay.sh status failed:\n{status.strip()}")
        eth, usb = self.machine.eth, self.machine.usb
        problems = []

        def probe(port_in, port_out, frame, expect):
            """Send frame in at port_in; the frame seen at port_out, or None after 2 s."""
            port_out.drain()
            port_in.send(frame)
            return port_out.wait_for(2.0, lambda raw: av.untagged(raw)[0][:len(expect)] == expect)

        # A remote controller's discovery, priority-tagged (VID 0) as switches leave it.
        tagged = av.adp_discover(CONTROLLER_MAC, _nonce(), vlan=(0, 0))
        plain, _ = av.untagged(tagged)
        seen = probe(eth, usb, tagged, plain)
        if seen is None:
            problems.append("a priority-tagged ADP frame from eth0 never reached usb0")
        elif av.untagged(seen)[1] is not None:
            problems.append("the ADP frame reached usb0 still tagged")
        # The USB host's discovery goes out to the network unchanged.
        from_usb = av.adp_discover(USB_HOST_MAC, _nonce())
        if probe(usb, eth, from_usb, from_usb) is None:
            problems.append("an ADP frame from usb0 never reached eth0")
        # A stream frame (AAF, subtype 0x02) must stay off the USB link.
        aaf = av.ethernet(bytes.fromhex("91e0f000fe00"), CONTROLLER_MAC, av.ETHERTYPE_AVTP,
                          struct.pack(">BBHQ", 0x02, 0x80, 0, _nonce()) + bytes(32))
        if probe(eth, usb, aaf, aaf[:30]) is not None:
            problems.append("an AAF stream frame from eth0 reached usb0")
        if problems:
            return Result(name, "FAIL", "; ".join(problems))
        return Result(name, "PASS", "tagged ADP untagged to usb0, ADP from usb0 to eth0, AAF blocked")


def _nonce() -> int:
    """A random 64-bit ID, so a probe frame cannot be mistaken for another frame."""
    return int.from_bytes(os.urandom(8), "big") | 1
