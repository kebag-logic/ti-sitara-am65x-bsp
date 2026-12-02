# SPDX-License-Identifier: Apache-2.0
"""The control-plane smoke set, run against one booted guest.

Each check returns PASS, FAIL or SKIP with one line saying why. A check
SKIPs only when the image does not carry what it tests (the AVDECC entity
daemon, the USB control relay, the gadget script), and the line names the
missing piece. Checks run in order and later ones read what earlier ones
found (the entity ADP discovered, the descriptors AECP read).
"""

from __future__ import annotations

import os
import re
import struct
from dataclasses import dataclass, field

import avdecc as av
from image import ETH_MAC, USB_MAC
from machine import Machine

ETH = bytes.fromhex(ETH_MAC.replace(":", ""))
# The host's own MACs on each link: a controller on the Ethernet side, and the
# USB host's end of the gadget network on the other.
CONTROLLER_MAC = bytes.fromhex("025654000002")
USB_HOST_MAC = bytes.fromhex("025654000102")
CONTROLLER_ID = av.entity_id_from_mac(CONTROLLER_MAC)
AECP_WAIT_S = 2.0  # TCG answers well past 1722.1's 250 ms command timeout
AECP_TRIES = 3
DISCOVERY_S = 30.0
NO_UDC = "virtual-test-no-udc"


@dataclass
class Result:
    name: str
    verdict: str
    detail: str
    data: dict = field(default_factory=dict)


class SmokeSet:
    """The checks against one machine, in the order run() runs them."""

    def __init__(self, machine: Machine):
        self.machine = machine
        self.entity: av.Adpdu | None = None
        self.counts: dict[int, int] = {}
        self.sequence = 0

    def run(self) -> list[Result]:
        results = []
        for check in (self.guest, self.configfs_gadget, self.adp_discovery,
                      self.aecp_descriptors, self.identify, self.relay_untag):
            try:
                results.append(check())
            except Exception as error:  # a broken check is a FAIL, never a crash of the set
                results.append(Result(check.__name__.replace("_", "-"), "FAIL",
                                      f"{type(error).__name__}: {error}"))
        return results

    # -- helpers ---------------------------------------------------------------------------------

    def _has(self, path: str) -> bool:
        return self.machine.run(f"[ -x {path} ]")[0] == 0

    def _aem(self, command_type: int, payload: bytes) -> av.AemResponse:
        """One AEM command to the discovered entity, retried; the matching response."""
        self.sequence = (self.sequence + 1) & 0xFFFF
        frame = av.aem_command(self.entity.source, CONTROLLER_MAC, self.entity.entity_id,
                               CONTROLLER_ID, self.sequence, command_type, payload)

        def answers(raw: bytes) -> bool:
            response = av.parse_aem_response(raw)
            return (response is not None and not response.unsolicited
                    and response.sequence_id == self.sequence
                    and response.command_type == command_type
                    and response.controller_entity_id == CONTROLLER_ID)

        for _ in range(AECP_TRIES):
            self.machine.eth.send(frame)
            raw = self.machine.eth.wait_for(AECP_WAIT_S, answers)
            if raw is not None:
                return av.parse_aem_response(raw)
        raise TimeoutError(f"no AEM response to command 0x{command_type:04x}")

    def _descriptor(self, descriptor_type: int, index: int) -> bytes:
        response = self._aem(av.CMD_READ_DESCRIPTOR, av.read_descriptor(descriptor_type, index))
        if response.status != av.STATUS_SUCCESS:
            raise ValueError(f"READ_DESCRIPTOR 0x{descriptor_type:04x}/{index}: status {response.status}")
        return av.descriptor_of(response.payload)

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
        """The image's gadget script builds its whole gadget in configfs; only binding fails."""
        name = "configfs-gadget"
        if not self._has("/usr/sbin/tdm8-uac2.sh"):
            return Result(name, "SKIP", "the image has no USB gadget script (tdm8-uac2.sh)")
        # The profile S99usb_gadgets would use: the bridge's, when the image has one.
        # The script sources it after reading its environment, so the absent UDC's
        # name goes at the end of a copy, where it overrides the profile's own.
        script = ("env=/etc/tdm8/tdm8.env; "
                  "if [ -r /etc/avb/avb.env ]; then . /etc/avb/avb.env; "
                  "[ -n \"${AVB_GADGET_ENV:-}\" ] && [ -r \"$AVB_GADGET_ENV\" ] && env=$AVB_GADGET_ENV; fi; "
                  "echo profile=$env; "
                  f"{{ cat $env; echo TDM8_UDC={NO_UDC}; }} > /tmp/vt-gadget.env; "
                  "export TDM8_ENV=/tmp/vt-gadget.env; "
                  "/usr/sbin/tdm8-uac2.sh gadget-down >/dev/null 2>&1; "
                  "/usr/sbin/tdm8-uac2.sh gadget-up; echo up_rc=$?; "
                  "g=/sys/kernel/config/usb_gadget/g; "
                  "echo functions=$(ls $g/functions); echo links=$(ls $g/configs/*/ | grep '\\.'); "
                  "echo udc=$(cat $g/UDC); "
                  "for f in $g/functions/ncm.*; do [ -d $f ] && "
                  "echo ncm_id=$(cat $f/os_desc/interface.ncm/compatible_id); done; "
                  "/usr/sbin/tdm8-uac2.sh gadget-down >/dev/null 2>&1; echo down_rc=$?; "
                  "[ -d $g ] && echo after=left || echo after=removed")
        _, out = self.machine.run(script, 120)
        found = dict(re.findall(r"^(\w+)=(.*)$", out, re.M))
        functions = found.get("functions", "").split()
        links = found.get("links", "").split()
        net = [f for f in functions if f.startswith(("ncm.", "ecm."))]
        problems = []
        if found.get("up_rc") == "0":
            problems.append(f"binding to the absent UDC {NO_UDC} succeeded")
        if not any(f.startswith("uac2.") for f in functions) or not net:
            problems.append(f"functions {functions or 'none'}: want uac2 and ncm or ecm")
        if sorted(links) != sorted(functions):
            problems.append(f"configuration links {links} differ from functions {functions}")
        if found.get("udc"):
            problems.append(f"UDC attribute is {found['udc']!r}")
        if any(f.startswith("ncm.") for f in net) and not found.get("ncm_id", "").startswith("WINNCM"):
            problems.append("NCM has no WINNCM compatible ID")
        if found.get("after") != "removed":
            problems.append("gadget-down left the gadget behind")
        data = {"profile": found.get("profile"), "functions": functions}
        if problems:
            return Result(name, "FAIL", "; ".join(problems) + f"\n{out.strip()}", data)
        return Result(name, "PASS", f"{' + '.join(functions)} linked, binding refused, torn down", data)

    def adp_discovery(self) -> Result:
        """The entity answers ENTITY_DISCOVER on eth0 with ENTITY_AVAILABLE (1722.1 clause 6.2.4)."""
        name = "adp-discovery"
        if not self._has("/usr/sbin/milan-ctrld"):
            return Result(name, "SKIP", "the image has no AVDECC entity daemon (milan-ctrld)")
        if self.machine.run("pidof milan-ctrld")[0]:
            _, log = self.machine.run("/etc/init.d/S95avb status 2>&1 | tail -20")
            return Result(name, "FAIL", f"milan-ctrld is installed but not running:\n{log.strip()}")

        def available(raw: bytes) -> bool:
            adp = av.parse_adp(raw)
            return adp is not None and adp.source == ETH and adp.message_type == av.ADP_ENTITY_AVAILABLE

        self.machine.eth.drain()
        for _ in range(int(DISCOVERY_S)):
            self.machine.eth.send(av.adp_discover(CONTROLLER_MAC))
            raw = self.machine.eth.wait_for(1.0, available)
            if raw is not None:
                self.entity = av.parse_adp(raw)
                data = {"entity_id": f"0x{self.entity.entity_id:016x}",
                        "entity_model_id": f"0x{self.entity.entity_model_id:016x}"}
                return Result(name, "PASS", f"entity {data['entity_id']}, model {data['entity_model_id']}", data)
        return Result(name, "FAIL", f"no ENTITY_AVAILABLE from {ETH_MAC} in {DISCOVERY_S:.0f} s")

    def aecp_descriptors(self) -> Result:
        """READ_DESCRIPTOR returns the ENTITY and its current CONFIGURATION (clause 7.4.5)."""
        name = "aecp-descriptors"
        if self.entity is None:
            return Result(name, "SKIP", "no entity was discovered")
        entity = av.parse_entity_descriptor(self._descriptor(av.DESCRIPTOR_ENTITY, 0))
        if entity["entity_id"] != self.entity.entity_id:
            return Result(name, "FAIL", f"ENTITY descriptor names 0x{entity['entity_id']:016x}, "
                                        f"ADP 0x{self.entity.entity_id:016x}")
        configuration = self._descriptor(av.DESCRIPTOR_CONFIGURATION, entity["current_configuration"])
        self.counts = av.descriptor_counts(configuration)
        data = {"entity_name": entity["entity_name"], "firmware_version": entity["firmware_version"],
                "descriptor_counts": {f"0x{k:04x}": v for k, v in sorted(self.counts.items())}}
        return Result(name, "PASS", f"\"{entity['entity_name']}\", configuration "
                                    f"{entity['current_configuration']} with {len(self.counts)} descriptor types", data)

    def identify(self) -> Result:
        """The IDENTIFY control follows SET_CONTROL and reads back through GET_CONTROL (clause 7.4.25-26)."""
        name = "identify"
        if self.entity is None or not self.counts:
            return Result(name, "SKIP", "no entity descriptors were read")
        index = next((i for i in range(min(self.counts.get(av.DESCRIPTOR_CONTROL, 0), 64))
                      if av.control_type(self._descriptor(av.DESCRIPTOR_CONTROL, i)) == av.CONTROL_TYPE_IDENTIFY),
                     None)
        if index is None:
            return Result(name, "FAIL", "the configuration has no IDENTIFY control")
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
