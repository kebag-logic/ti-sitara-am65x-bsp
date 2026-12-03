# SPDX-License-Identifier: Apache-2.0
"""AVDECC frames for the virtual smoke set: ADP discovery and AECP AEM commands.

Builds and parses raw Ethernet frames carrying IEEE 1722.1-2021 ADPDUs
(clause 6.2) and AECP AEM PDUs (clauses 9.2 and 7.4). Every function is pure:
no sockets, no clock, so the self-tests exercise the same code the smoke set
puts on the wire. A parser returns None, or raises ValueError, for any frame or
descriptor whose fixed fields do not fit the layout: the checks then report
what was wrong instead of reading past it (docs/virtual-testing.md, VT-3).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

ETHERTYPE_AVTP = 0x22F0
ETHERTYPE_VLAN = 0x8100
ADP_MULTICAST = bytes.fromhex("91e0f0010000")
ETHERNET_MIN_FRAME = 60  # octets without the FCS, which the frame ports never carry

SUBTYPE_ADP = 0xFA
SUBTYPE_AECP = 0xFB
ADP_ENTITY_AVAILABLE = 0
ADP_ENTITY_DISCOVER = 2
ADP_CONTROL_DATA_LENGTH = 56  # clause 6.2.1.7: the octets after entity_id
AECP_AEM_COMMAND = 0
AECP_AEM_RESPONSE = 1
AECP_HEADER_AFTER_TARGET = 12  # controller_entity_id, sequence_id, u + command_type
UNSOLICITED = 0x8000  # the u bit above command_type (clause 9.2)
# The octet after the subtype holds sv (1 bit), version (3 bits) and
# message_type (4 bits). 1722.1 PDUs are sent with sv and version 0.
HEADER_SV_VERSION = 0xF0
# The next 16 bits: status or valid_time (5 bits), then control_data_length.
CONTROL_DATA_LENGTH_MASK = 0x07FF
# Octet offsets in an AVTPDU. Every ADPDU and AECPDU starts with a 12-octet
# common header: subtype, sv/version/message_type, status/length, then the
# entity_id (ADP) or target_entity_id (AECP) at offset 4 (clauses 6.2 and 9.2).
COMMON_HEADER = 12
ADP_IDENTIFY_CONTROL_INDEX = 52  # after current_configuration_index (clause 6.2)
AEM_PAYLOAD = 24  # an AEM PDU's command-specific data, after command_type (clause 9.2)

# The ADPDU entity_capabilities bit saying identify_control_index names the
# entity's IDENTIFY control (clause 6.2).
AEM_IDENTIFY_CONTROL_INDEX_VALID = 0x00004000

CMD_READ_DESCRIPTOR = 0x0004
CMD_SET_CONTROL = 0x0018
CMD_GET_CONTROL = 0x0019

DESCRIPTOR_ENTITY = 0x0000
DESCRIPTOR_CONFIGURATION = 0x0001
DESCRIPTOR_CONTROL = 0x001A

# The fixed part of each descriptor the smoke set reads, in octets: ENTITY is
# fixed-size (clause 7.2.1); CONFIGURATION's descriptor_counts and CONTROL's
# values follow their fixed fields (clauses 7.2.2 and 7.2.22).
ENTITY_LENGTH = 312
CONFIGURATION_FIXED = 74
CONTROL_FIXED = 104
# Field offsets within those descriptors, from their clauses.
ENTITY_NAME = 48  # entity_name, 64 octets (clause 7.2.1)
ENTITY_FIRMWARE_VERSION = 116  # firmware_version, 64 octets
ENTITY_CONFIGURATIONS = 308  # configurations_count, then current_configuration
CONFIGURATION_COUNTS = 70  # descriptor_counts_count, then descriptor_counts_offset (clause 7.2.2)
CONTROL_TYPE = 82  # control_type, an EUI-64 (clause 7.2.22)
CONTROL_VALUES_OFFSET = 94  # values_offset, after control_type and reset_time
STRING_LENGTH = 64  # every AVDECC string field

CONTROL_TYPE_IDENTIFY = 0x90E0F00000000001  # clause 7.3.5.2
STATUS_SUCCESS = 0


@dataclass(frozen=True)
class Adpdu:
    """The ADPDU fields the smoke set reads, plus the frame's addresses."""

    destination: bytes
    source: bytes
    message_type: int
    entity_id: int
    entity_model_id: int
    entity_capabilities: int
    identify_control_index: int


@dataclass(frozen=True)
class AemResponse:
    """One AECP AEM response; command_type has the unsolicited bit removed."""

    destination: bytes
    source: bytes
    target_entity_id: int
    controller_entity_id: int
    sequence_id: int
    command_type: int
    unsolicited: bool
    status: int
    payload: bytes


def entity_id_from_mac(mac: bytes) -> int:
    """The EUI-64 a MAC maps to by inserting FF-FE, the form controllers use as their ID."""
    if len(mac) != 6:
        raise ValueError("a MAC address has 6 octets")
    return int.from_bytes(mac[:3] + b"\xff\xfe" + mac[3:], "big")


def ethernet(destination: bytes, source: bytes, ethertype: int, payload: bytes,
             vlan: tuple[int, int] | None = None) -> bytes:
    """One Ethernet frame, padded to the minimum size; vlan=(pcp, vid) adds an 802.1Q tag."""
    tag = b""
    if vlan is not None:
        pcp, vid = vlan
        tag = struct.pack(">HH", ETHERTYPE_VLAN, (pcp << 13) | vid)
    frame = destination + source + tag + struct.pack(">H", ethertype) + payload
    return frame.ljust(ETHERNET_MIN_FRAME, b"\x00")


def untagged(frame: bytes) -> tuple[bytes, int | None]:
    """The frame without its first 802.1Q tag, and that tag's TCI (None when untagged)."""
    if len(frame) >= 18 and struct.unpack_from(">H", frame, 12)[0] == ETHERTYPE_VLAN:
        return frame[:12] + frame[16:], struct.unpack_from(">H", frame, 14)[0]
    return frame, None


def avtp_payload(frame: bytes) -> bytes | None:
    """The AVTPDU of an untagged or tagged AVTP frame; None for any other EtherType."""
    plain, _ = untagged(frame)
    if len(plain) < 14 or struct.unpack_from(">H", plain, 12)[0] != ETHERTYPE_AVTP:
        return None
    return plain[14:]


def adp_discover(source: bytes, entity_id: int = 0, vlan: tuple[int, int] | None = None) -> bytes:
    """ENTITY_DISCOVER to the ADP multicast; entity_id 0 asks every entity to answer."""
    adpdu = struct.pack(">BBHQ", SUBTYPE_ADP, ADP_ENTITY_DISCOVER,
                        ADP_CONTROL_DATA_LENGTH, entity_id) + bytes(ADP_CONTROL_DATA_LENGTH)
    return ethernet(ADP_MULTICAST, source, ETHERTYPE_AVTP, adpdu, vlan)


def parse_adp(frame: bytes) -> Adpdu | None:
    """The ADPDU in a frame, or None when the frame is not a well-formed ADPDU."""
    pdu = avtp_payload(frame)
    if pdu is None or len(pdu) < COMMON_HEADER + ADP_CONTROL_DATA_LENGTH or pdu[0] != SUBTYPE_ADP:
        return None
    if pdu[1] & HEADER_SV_VERSION:
        return None
    if struct.unpack_from(">H", pdu, 2)[0] & CONTROL_DATA_LENGTH_MASK != ADP_CONTROL_DATA_LENGTH:
        return None
    entity_id, model_id, capabilities = struct.unpack_from(">QQI", pdu, 4)
    identify_index = struct.unpack_from(">H", pdu, ADP_IDENTIFY_CONTROL_INDEX)[0]
    return Adpdu(frame[:6], frame[6:12], pdu[1] & 0x0F, entity_id, model_id, capabilities,
                 identify_index)


def aem_command(destination: bytes, source: bytes, target_entity_id: int,
                controller_entity_id: int, sequence_id: int, command_type: int,
                payload: bytes = b"") -> bytes:
    """One AECP AEM_COMMAND frame (status 0) addressed to the entity's MAC."""
    length = AECP_HEADER_AFTER_TARGET + len(payload)
    aecpdu = struct.pack(">BBHQQHH", SUBTYPE_AECP, AECP_AEM_COMMAND, length, target_entity_id,
                         controller_entity_id, sequence_id, command_type) + payload
    return ethernet(destination, source, ETHERTYPE_AVTP, aecpdu)


def parse_aem_response(frame: bytes) -> AemResponse | None:
    """The AEM_RESPONSE in a frame, or None when the frame is anything else."""
    pdu = avtp_payload(frame)
    if (pdu is None or len(pdu) < AEM_PAYLOAD or pdu[0] != SUBTYPE_AECP
            or pdu[1] & 0x0F != AECP_AEM_RESPONSE):
        return None
    if pdu[1] & HEADER_SV_VERSION:
        return None
    status_length = struct.unpack_from(">H", pdu, 2)[0]
    length = status_length & CONTROL_DATA_LENGTH_MASK
    if length < AECP_HEADER_AFTER_TARGET or len(pdu) < COMMON_HEADER + length:
        return None
    target, controller, sequence, command = struct.unpack_from(">QQHH", pdu, 4)
    return AemResponse(frame[:6], frame[6:12], target, controller, sequence, command & ~UNSOLICITED,
                       bool(command & UNSOLICITED), status_length >> 11, pdu[AEM_PAYLOAD:COMMON_HEADER + length])


def read_descriptor(descriptor_type: int, descriptor_index: int, configuration: int = 0) -> bytes:
    """READ_DESCRIPTOR's command payload (clause 7.4.5.1).

    configuration is the CONFIGURATION that holds the descriptor; it is 0 for
    the ENTITY and for a CONFIGURATION itself, which descriptor_index selects.
    """
    return struct.pack(">HHHH", configuration, 0, descriptor_type, descriptor_index)


def descriptor_of(response_payload: bytes, descriptor_type: int, descriptor_index: int,
                  configuration: int = 0) -> bytes:
    """The descriptor in a READ_DESCRIPTOR response, which must be the one requested.

    The response repeats configuration_index, then carries the descriptor,
    whose first fields are its type and index (clause 7.4.5.2).
    """
    if len(response_payload) < 8:
        raise ValueError("READ_DESCRIPTOR response too short for a descriptor")
    got_configuration, _, got_type, got_index = struct.unpack_from(">HHHH", response_payload, 0)
    if (got_configuration, got_type, got_index) != (configuration, descriptor_type, descriptor_index):
        raise ValueError(f"READ_DESCRIPTOR for 0x{descriptor_type:04x}/{descriptor_index} in "
                         f"configuration {configuration} answered with 0x{got_type:04x}/{got_index} "
                         f"in configuration {got_configuration}")
    return response_payload[4:]


def _string(raw: bytes) -> str:
    """A 64-octet AVDECC string: UTF-8, NUL-padded."""
    return raw.split(b"\x00", 1)[0].decode("utf-8", errors="replace")


def parse_entity_descriptor(descriptor: bytes) -> dict:
    """The ENTITY descriptor fields the smoke report records (clause 7.2.1)."""
    if len(descriptor) < ENTITY_LENGTH or struct.unpack_from(">H", descriptor, 0)[0] != DESCRIPTOR_ENTITY:
        raise ValueError("not an ENTITY descriptor")
    entity_id, model_id = struct.unpack_from(">QQ", descriptor, 4)
    configurations, current = struct.unpack_from(">HH", descriptor, ENTITY_CONFIGURATIONS)
    if current >= configurations:
        raise ValueError(f"current_configuration {current} of {configurations} configurations")
    return {"entity_id": entity_id, "entity_model_id": model_id,
            "entity_name": _string(descriptor[ENTITY_NAME:ENTITY_NAME + STRING_LENGTH]),
            "firmware_version": _string(descriptor[ENTITY_FIRMWARE_VERSION:
                                                   ENTITY_FIRMWARE_VERSION + STRING_LENGTH]),
            "configurations_count": configurations, "current_configuration": current}


def descriptor_counts(descriptor: bytes) -> dict[int, int]:
    """A CONFIGURATION descriptor's descriptor_counts, as {descriptor_type: count} (clause 7.2.2)."""
    if (len(descriptor) < CONFIGURATION_FIXED
            or struct.unpack_from(">H", descriptor, 0)[0] != DESCRIPTOR_CONFIGURATION):
        raise ValueError("not a CONFIGURATION descriptor")
    count, offset = struct.unpack_from(">HH", descriptor, CONFIGURATION_COUNTS)
    if offset < CONFIGURATION_FIXED:
        raise ValueError(f"descriptor_counts_offset {offset} overlaps the fixed fields")
    if offset + 4 * count > len(descriptor):
        raise ValueError("descriptor_counts runs past the descriptor")
    return dict(struct.unpack_from(">HH", descriptor, offset + 4 * i) for i in range(count))


def control_type(descriptor: bytes) -> int:
    """A CONTROL descriptor's control_type (clause 7.2.22), once its fixed part and values_offset fit."""
    if len(descriptor) < CONTROL_FIXED or struct.unpack_from(">H", descriptor, 0)[0] != DESCRIPTOR_CONTROL:
        raise ValueError("not a CONTROL descriptor")
    values_offset = struct.unpack_from(">H", descriptor, CONTROL_VALUES_OFFSET)[0]
    if not CONTROL_FIXED <= values_offset <= len(descriptor):
        raise ValueError(f"CONTROL values_offset {values_offset} is outside the descriptor")
    return struct.unpack_from(">Q", descriptor, CONTROL_TYPE)[0]


def control_payload(descriptor_index: int, value: bytes | None = None) -> bytes:
    """GET_CONTROL's payload, or SET_CONTROL's when a value is given (clauses 7.4.25, 7.4.26)."""
    payload = struct.pack(">HH", DESCRIPTOR_CONTROL, descriptor_index)
    return payload if value is None else payload + value


def identify_value(payload: bytes, descriptor_index: int) -> int:
    """The IDENTIFY control's single value (0 or 255) from a GET/SET_CONTROL response."""
    if len(payload) != 5 or payload[:4] != control_payload(descriptor_index):
        raise ValueError("malformed IDENTIFY control response")
    return payload[4]
